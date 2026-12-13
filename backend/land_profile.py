"""
Land-profile extraction and map tiles, built on the catalog in `land_layers.py`.

  get_layer_tile(layer_id, year)        → Earth Engine tile URL for the map
  point_profile(lat, lon, year)         → every variable at a location, rated
  region_profile(region_name, year)     → every variable averaged over a region
  profile_to_csv(profile)               → flat CSV for download / ML datasets
"""

import csv
import io
from concurrent.futures import ThreadPoolExecutor

import ee

import backend
from land_layers import CATEGORIES, LAYERS, LAYERS_BY_ID, Layer, clamp_year, period_text, rate

POINT_BUFFER_M = 100          # fine layers are averaged over a 100 m radius
COARSE_SCALE_M = 500          # above this native scale, read the pixel under the point
REGION_SCALE_M = 1000         # regional means are computed on a 1 km grid
MAX_WORKERS = 12

_tile_cache: dict = {}
_profile_cache: dict = {}


class UnknownLayer(ValueError):
    pass


class NotMappable(ValueError):
    pass


def get_layer(layer_id: str) -> Layer:
    try:
        return LAYERS_BY_ID[layer_id]
    except KeyError:
        raise UnknownLayer(f"Unknown layer '{layer_id}'. See /layers for the list.")


def _build(layer: Layer, year: int):
    year_used = clamp_year(layer, year)
    return layer.build(year_used if year_used is not None else year), year_used


# ── Map tiles ────────────────────────────────────────────────────────────────

def get_layer_tile(layer_id: str, year: int) -> dict:
    layer = get_layer(layer_id)
    if not layer.mappable:
        raise NotMappable(f"'{layer_id}' is computed for points only and has no map.")
    year_used = clamp_year(layer, year)
    key = (layer_id, year_used)
    if key in _tile_cache:
        return _tile_cache[key]

    image, _ = _build(layer, year)
    image = image.select(layer.id).clip(backend.get_boundary())
    if layer.display:
        image = layer.display(image)

    if layer.classes:
        values = list(layer.classes.keys())
        image = image.remap(values, list(range(len(values))))
        vis = {"min": 0, "max": len(values) - 1, "palette": [c[1] for c in layer.classes.values()]}
    else:
        vis = layer.vis

    map_id = image.getMapId(vis)
    result = {"layer": layer_id, "tile_url": map_id["tile_fetcher"].url_format, "year_used": year_used}
    _tile_cache[key] = result
    return result


# ── Extraction ───────────────────────────────────────────────────────────────

def _reduce_point(layer: Layer, image: ee.Image, point: ee.Geometry):
    if layer.reducer == "sum":
        stats = image.reduceRegion(ee.Reducer.sum(), point.buffer(layer.sum_radius),
                                   scale=layer.native_scale, maxPixels=1e9)
    elif layer.native_scale >= COARSE_SCALE_M:
        stats = image.reduceRegion(ee.Reducer.first(), point, scale=layer.native_scale)
    else:
        reducer = ee.Reducer.mode() if layer.classes else ee.Reducer.mean()
        stats = image.reduceRegion(reducer, point.buffer(POINT_BUFFER_M),
                                   scale=layer.native_scale, bestEffort=True, maxPixels=1e9)
    return _value_and_detail(layer, stats)


def _value_and_detail(layer: Layer, stats):
    """Main value; for layers with extra bands, (value, {"detail": text})."""
    if not layer.detail:
        return stats.get(layer.id).getInfo(), None
    values = stats.getInfo()
    return values.get(layer.id), {"detail": layer.detail(values)}


def _reduce_region(layer: Layer, image: ee.Image, geometry: ee.Geometry):
    """Returns (value, breakdown). Categorical layers also return class shares in %."""
    if layer.reducer == "sum":
        # population counts must be summed at native resolution, never resampled
        stats = image.reduceRegion(ee.Reducer.sum(), geometry, scale=layer.native_scale,
                                   maxPixels=1e11, tileScale=4)
        return stats.get(layer.id).getInfo(), None

    scale = max(layer.native_scale, layer.region_scale or REGION_SCALE_M)
    if layer.classes:
        hist = image.reduceRegion(ee.Reducer.frequencyHistogram(), geometry, scale=scale,
                                  bestEffort=True, maxPixels=1e10, tileScale=4).get(layer.id).getInfo()
        if not hist:
            return None, None
        total = sum(hist.values())
        breakdown = []
        for value, count in sorted(hist.items(), key=lambda kv: -kv[1]):
            cls = layer.classes.get(int(float(value)))
            if cls:
                breakdown.append({"label": cls[0], "color": cls[1], "share": round(100 * count / total, 1)})
        dominant = max(hist.items(), key=lambda kv: kv[1])[0]
        return float(dominant), breakdown

    stats = image.reduceRegion(ee.Reducer.mean(), geometry, scale=scale,
                               bestEffort=True, maxPixels=1e10, tileScale=4)
    return _value_and_detail(layer, stats)


def _extract(layer: Layer, year: int, reducer_fn, geometry, mode: str) -> dict:
    entry = {
        "id": layer.id,
        "name": layer.name,
        "category": layer.category,
        "unit": layer.unit,
        "source": layer.source,
        "period": layer.period,
        "map": layer.mappable,
        "year_used": None,
        "value": None,
        "label": None,
        "breakdown": None,
        "level": "nodata",
        "note": "",
        "error": None,
    }
    try:
        detail = ""
        if layer.point_fn:
            year_used = clamp_year(layer, year)
            entry["year_used"] = year_used
            entry["period"] = period_text(layer, year_used)
            if mode != "point":
                entry["level"], entry["note"] = "info", "Computed for points only — click a location"
                return entry
            lon, lat = geometry.coordinates().getInfo()
            result = layer.point_fn(lat, lon, year_used)
            value, breakdown, detail = result["value"], None, result.get("detail", "")
        else:
            image, year_used = _build(layer, year)
            value, breakdown = reducer_fn(layer, image, geometry)
            if isinstance(breakdown, dict):          # extra-band detail, not a class breakdown
                detail, breakdown = breakdown["detail"], None
        entry["year_used"] = year_used
        entry["period"] = period_text(layer, year_used)
        if value is not None:
            if layer.classes:
                cls = layer.classes.get(int(round(value)))
                entry["label"] = cls[0] if cls else str(value)
                entry["value"] = int(round(value))
            else:
                entry["value"] = round(float(value), layer.digits + 1)
        entry["breakdown"] = breakdown
        if mode == "region" and layer.reducer == "sum":
            entry["level"], entry["note"] = "info", "Total for the region"
        else:
            entry["level"], entry["note"] = rate(layer, entry["value"])
        if detail:
            entry["note"] = f"{entry['note']} ({detail})"
    except Exception as e:  # one failing dataset must not break the whole profile
        print(f"⚠️  Layer {layer.id} failed: {e}")
        entry["error"] = str(e)[:300]
    return entry


def _run(year: int, reducer_fn, geometry, mode: str) -> list:
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = [pool.submit(_extract, layer, year, reducer_fn, geometry, mode) for layer in LAYERS]
        return [f.result() for f in futures]


def _summarise(entries: list) -> dict:
    counts = {"good": 0, "fair": 0, "poor": 0, "nodata": 0}
    for e in entries:
        if e["level"] in counts:
            counts[e["level"]] += 1
    limiting = [
        {"id": e["id"], "name": e["name"], "note": e["note"]}
        for e in entries if e["level"] == "poor"
    ]
    return {"counts": counts, "limiting_factors": limiting}


def _group(entries: list) -> list:
    return [
        {**cat, "variables": [e for e in entries if e["category"] == cat["id"]]}
        for cat in CATEGORIES
    ]


def point_profile(lat: float, lon: float, year: int) -> dict:
    key = ("point", round(lat, 4), round(lon, 4), int(year))
    if key in _profile_cache:
        return _profile_cache[key]
    entries = _run(year, _reduce_point, ee.Geometry.Point([lon, lat]), "point")
    profile = {
        "kind": "point",
        "lat": lat,
        "lon": lon,
        "year": year,
        "summary": _summarise(entries),
        "categories": _group(entries),
    }
    if any(e["error"] is None for e in entries):
        _profile_cache[key] = profile
    return profile


def region_profile(region_name: str, year: int) -> dict:
    key = ("region", region_name, int(year))
    if key in _profile_cache:
        return _profile_cache[key]
    geometry = backend.get_region(region_name)
    entries = _run(year, _reduce_region, geometry, "region")
    profile = {
        "kind": "region",
        "region": region_name,
        "year": year,
        "summary": _summarise(entries),
        "categories": _group(entries),
    }
    if any(e["error"] is None for e in entries):
        _profile_cache[key] = profile
    return profile


# ── Export ───────────────────────────────────────────────────────────────────

CSV_COLUMNS = ["kind", "region", "lat", "lon", "year", "category", "id", "name",
               "value", "label", "unit", "level", "note", "year_used", "period", "source"]


def profile_rows(profile: dict) -> list:
    rows = []
    for cat in profile["categories"]:
        for v in cat["variables"]:
            rows.append({
                "kind": profile["kind"],
                "region": profile.get("region", ""),
                "lat": profile.get("lat", ""),
                "lon": profile.get("lon", ""),
                "year": profile["year"],
                "category": cat["name"],
                **{k: v.get(k) for k in ("id", "name", "value", "label", "unit", "level",
                                          "note", "year_used", "period", "source")},
            })
    return rows


def profile_to_csv(profile: dict) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    writer.writerows(profile_rows(profile))
    return buf.getvalue()


def profile_to_wide_row(profile: dict) -> dict:
    """One row per location: one column per variable (the shape an ML model needs)."""
    row = {"kind": profile["kind"], "region": profile.get("region", ""),
           "lat": profile.get("lat", ""), "lon": profile.get("lon", ""), "year": profile["year"]}
    for cat in profile["categories"]:
        for v in cat["variables"]:
            row[v["id"]] = v["value"]
    return row
