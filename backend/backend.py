
import ee
import json
import os
from concurrent.futures import ThreadPoolExecutor

# Simple in-memory cache for get_all_regions_data results
_regions_cache = {}
# Simple in-memory cache for tile URLs
_tile_url_cache = {}


EE_PROJECT = "optical-genre-493118-h1"

try:
    ee.Initialize(project=EE_PROJECT)
except Exception:
    print("⚠️  Earth Engine not initialised – run `earthengine authenticate` first.")


regions_dataset = "WM/geoLab/geoBoundaries/600/ADM1"

# Cache variable for local regions
_morocco_regions_fc = None

def get_morocco_regions() -> ee.FeatureCollection:
    global _morocco_regions_fc
    if _morocco_regions_fc is not None:
        return _morocco_regions_fc
        
    base_dir = os.path.dirname(os.path.abspath(__file__))
    ma_json_path = os.path.normpath(os.path.join(base_dir, "..", "frontend", "src", "data", "ma_simplified.json"))
    
    with open(ma_json_path, 'r', encoding='utf-8') as f:
        geojson = json.load(f)
        
    ee_features = []
    for feature in geojson['features']:
        name = feature['properties']['name']
        region_id = feature['properties']['id']
        ee_geom = ee.Geometry(feature['geometry'])
        ee_feat = ee.Feature(ee_geom, {
            "shapeName": name,
            "shapeGroup": "MAR",
            "id": region_id
        })
        ee_features.append(ee_feat)
        
    _morocco_regions_fc = ee.FeatureCollection(ee_features)
    return _morocco_regions_fc
map_dataset = "USDOS/LSIB_SIMPLE/2017"
GRACE_DATASET = "NASA/GRACE/MASS_GRIDS_V04/MASCON"

# Land-surface model: FLDAS Noah, MONTHLY, 0.1° (12 images/year).
# Replaces GLDAS-2.1 Noah 3-hourly (2,920 images/year), which made every GWSA/Recharge
# request average thousands of images. Earth Engine has no monthly GLDAS-2.1 product.
LSM_DATASET = "NASA/FLDAS/NOAH01/C/GL/M/V001"

# MODIS products replace the Sentinel-2 yearly median (thousands of 10 m scenes per request).
MODIS_NDVI_DATASET = "MODIS/061/MOD13Q1"   # 16-day NDVI composite, 250 m, scale 0.0001
MODIS_SR_DATASET = "MODIS/061/MOD09A1"     # 8-day surface reflectance, 500 m (for NDWI)

# GRACE MASCON v04 uses 2004-2009 as the baseline period for anomalies
GRACE_BASELINE_START = 2004
GRACE_BASELINE_END = 2009

# FLDAS soil-moisture bands are volumetric (m³/m³): multiply by layer thickness (mm) to get mm of water
_LSM_SOIL_LAYERS = {
    "SoilMoi00_10cm_tavg": 100,
    "SoilMoi10_40cm_tavg": 300,
    "SoilMoi40_100cm_tavg": 600,
    "SoilMoi100_200cm_tavg": 1000,
}
_LSM_SWE_BAND = "SWE_inst"  # kg/m² = mm

# Cache for the land-model baseline mean (computed once, reused forever)
_lsm_baseline_image = None


def _lsm_surface_storage(start, end) -> ee.Image:
    """Mean land-model surface water storage (soil moisture 0-200 cm + snow) between start and end, in cm."""
    mean = (
        ee.ImageCollection(LSM_DATASET)
        .select(list(_LSM_SOIL_LAYERS) + [_LSM_SWE_BAND])
        .filterDate(start, end)
        .mean()
    )
    storage_mm = mean.select(_LSM_SWE_BAND)
    for band, thickness_mm in _LSM_SOIL_LAYERS.items():
        storage_mm = storage_mm.add(mean.select(band).multiply(thickness_mm))
    return storage_mm.divide(10).rename("surface_storage")


def _get_lsm_baseline() -> ee.Image:
    """Mean surface water storage over the GRACE baseline period (2004-2009), in cm."""
    global _lsm_baseline_image
    if _lsm_baseline_image is None:
        _lsm_baseline_image = _lsm_surface_storage(
            f"{GRACE_BASELINE_START}-01-01", f"{GRACE_BASELINE_END + 1}-01-01"
        )
    return _lsm_baseline_image


# Year N = farming season N-1/N: 1 September N-1 → 31 August N (rain falls October–April)
def season_span(year: int):
    return f"{year - 1}-09-01", f"{year}-09-01"


GRACE_MIN_MONTHS = 6   # GRACE has no data from July 2017 to May 2018 and other single-month gaps


def _gwsa_between(start, end) -> ee.Image:
    """GWSA = GRACE_TWSA - (surface_storage_period - surface_storage_baseline), in cm.
    Masked when GRACE covers fewer than GRACE_MIN_MONTHS months of the period."""
    grace = ee.ImageCollection(GRACE_DATASET).select("lwe_thickness").filterDate(start, end)
    surface_anomaly = _lsm_surface_storage(start, end).subtract(_get_lsm_baseline())
    gwsa = grace.mean().subtract(surface_anomaly).rename("gwsa")
    return gwsa.updateMask(ee.Image.constant(grace.size()).gte(GRACE_MIN_MONTHS))


_grace_last_season = None


def grace_last_season() -> int:
    """Last farming season (Sep→Aug) covered by GRACE. The Earth Engine collection lags
    by a year or more (it ended in September 2024 when this was written)."""
    global _grace_last_season
    if _grace_last_season is None:
        try:
            last = ee.Date(ee.ImageCollection(GRACE_DATASET).aggregate_max("system:time_start"))
            year, month = last.get("year").getInfo(), last.get("month").getInfo()
            _grace_last_season = year if month >= 8 else year - 1
        except Exception as e:
            print(f"⚠️  Could not read the latest GRACE date: {e}")
            return 2024
    return _grace_last_season


def core_season(index: str, year: int) -> int:
    """Season actually used for a core index: GWSA falls back to the last GRACE season."""
    if index.lower() in ("gwsa", "grace"):
        return min(int(year), grace_last_season())
    return int(year)


def get_gwsa_image(year: int) -> ee.Image:
    """Groundwater Storage Anomaly (cm) for a farming season. Single band 'gwsa'."""
    return _gwsa_between(*season_span(year))


_boundary_geom = None


def get_boundary() -> ee.Geometry:
    # Merges all 12 custom local regions into a single unified country geometry for seamless satellite clipping
    global _boundary_geom
    if _boundary_geom is None:
        _boundary_geom = get_morocco_regions().union().geometry()
    return _boundary_geom


SECONDS_PER_YEAR = 31536000


def _recharge_between(start, end) -> ee.Image:
    """Recharge proxy (mm/year) = (Precipitation - Evapotranspiration) * 0.20, from the monthly land model.
    Rainf_f_tavg and Evap_tavg are kg/m²/s; × seconds-per-year gives mm/year."""
    lsm = ee.ImageCollection(LSM_DATASET).select(["Rainf_f_tavg", "Evap_tavg"]).filterDate(start, end).mean()
    proj = lsm.select("Rainf_f_tavg").projection()
    precip = lsm.select("Rainf_f_tavg").multiply(SECONDS_PER_YEAR)
    evap = lsm.select("Evap_tavg").multiply(SECONDS_PER_YEAR)
    return precip.subtract(evap).multiply(0.20).clamp(-10.0, 8.0).rename("recharge").setDefaultProjection(proj)


def get_recharge_image(year: int) -> ee.Image:
    """Groundwater recharge proxy in mm/year for a farming season."""
    return _recharge_between(*season_span(year))


def _ndvi_between(start, end) -> ee.Image:
    """Median MODIS NDVI (MOD13Q1, 250 m) between start and end. Single band 'ndvi'."""
    return (
        ee.ImageCollection(MODIS_NDVI_DATASET)
        .filterDate(start, end)
        .select("NDVI")
        .median()
        .multiply(0.0001)
        .rename("ndvi")
    )


def _ndwi_between(start, end) -> ee.Image:
    """McFeeters NDWI (Green - NIR) / (Green + NIR) from the median MODIS MOD09A1 reflectance.
    Same formula as the former Sentinel-2 (B3, B8) NDWI: band 4 = green, band 2 = NIR. Single band 'ndwi'."""
    return (
        ee.ImageCollection(MODIS_SR_DATASET)
        .filterDate(start, end)
        .select(["sur_refl_b04", "sur_refl_b02"])
        .median()
        .normalizedDifference(["sur_refl_b04", "sur_refl_b02"])
        .rename("ndwi")
    )


def get_ndvi_image(year: int) -> ee.Image:
    return _ndvi_between(*season_span(year))


def get_ndwi_image(year: int) -> ee.Image:
    return _ndwi_between(*season_span(year))


def admin2() -> str:
    # 1. Load the regions from our custom local FeatureCollection (already includes all 12 regions)
    morocco_regions = get_morocco_regions().filter(
        ee.Filter.inList("shapeGroup", ["MAR", "ESH"])
    )
    
    # 2. Paint outlines onto a transparent image (so only borders are drawn, no solid fill)
    empty = ee.Image().byte()
    outlines = empty.paint(
        featureCollection=morocco_regions,
        color=1,
        width=2
    )
    
    # 3. Get GEE map ID for the outline image (using a clean dark-grey outline)
    map_id = outlines.getMapId({"palette": ["#334155"], "min": 1, "max": 1})
    
    return map_id["tile_fetcher"].url_format


def list_regions_morocco() -> list:
    # Fetches all 12 Moroccan admin regions from our custom local FeatureCollection, returns a sorted list of region names
    morocco = get_morocco_regions().filter(
        ee.Filter.eq("shapeGroup", "MAR")
    )
    regions = morocco.aggregate_array("shapeName").distinct().sort()
    return regions.getInfo()


def get_region(region_name: str) -> ee.Geometry:
    # Filters custom local regions for a single region by name, returns its geometry polygon
    morocco = get_morocco_regions().filter(
        ee.Filter.eq("shapeGroup", "MAR")
    )
    selected_region = morocco.filter(ee.Filter.eq("shapeName", region_name))
    return selected_region.geometry()


def gwsa_map(year: int):
    import geemap  # notebook-only dependency (requirements-notebook.txt)
    # Computes true Groundwater Storage Anomaly (GWSA) for the given year, clips to Morocco
    morocco_border = get_boundary()
    ground_water = get_gwsa_image(year).resample('bilinear').clip(morocco_border)

    gw_vis = {
        "min": -2,
        "max": 4,
        "palette": ["#d73027", "#fc8d59", "#fee090", "#e0f3f8", "#91bfdb", "#4575b4"],
    }

    Map = geemap.Map()
    Map.centerObject(morocco_border, 5)
    Map.addLayer(ground_water, gw_vis, f"Groundwater Storage Anomaly {year}")
    Map.add_colorbar(
        vis_params=gw_vis,
        label="Groundwater Storage Anomaly (cm)",
        layer_name="GW_Colorbar",
        orientation="horizontal",
        transparent_bg=True,
    )

    return Map


def get_annual_ndwi_map(year: int):
    import geemap  # notebook-only dependency (requirements-notebook.txt)
    # MODIS NDWI (green-NIR)/(green+NIR) yearly median, clipped to Morocco, displayed with legend
    morocco_border = get_boundary()

    ndwi_image = get_ndwi_image(year).clip(morocco_border)

    vis_params = {
        "min": -0.5,
        "max": 0.5,
        "palette": [
            "#8B4513", "#D2691E", "#F5DEB3", "#FFFACD",
            "#E0FFFF", "#87CEEB", "#4682B4", "#1E90FF", "#0000CD",
        ],
    }

    Map = geemap.Map()
    Map.centerObject(morocco_border, 6)
    Map.addLayer(ndwi_image, vis_params, f"NDWI {year}")

    legend_dict = {
        "Eau Permanente (0.5)": "#0000CD",
        "Plans d'eau (0.3)": "#1E90FF",
        "Eau peu profonde (0.1)": "#87CEEB",
        "Sol Humide (0.0)": "#FFFACD",
        "Terre Sèche (-0.2)": "#D2691E",
        "Zone Très Sèche (-0.5)": "#8B4513",
    }
    Map.add_legend(
        title=f"Indice NDWI ({year})",
        legend_dict=legend_dict,
        position="bottomright",
        draggable=True,
    )

    return Map


def get_annual_ndvi_map(year: int):
    import geemap  # notebook-only dependency (requirements-notebook.txt)
    # MODIS NDVI yearly median, clipped to Morocco, displayed with legend
    morocco_border = get_boundary()

    ndvi_image = get_ndvi_image(year).clip(morocco_border)

    vis_params = {
        "min": 0,
        "max": 0.8,
        "palette": [
            "#FFFFFF", "#CE7E45", "#DF923D", "#F1B555", "#FCD163",
            "#99B718", "#74A901", "#66A000", "#529400", "#3E8601",
            "#207401", "#056201",
        ],
    }

    Map = geemap.Map()
    Map.centerObject(morocco_border, 6)
    Map.addLayer(ndvi_image, vis_params, f"NDVI {year}")

    legend_dict = {
        "Forêt Dense (0.7+)": "#056201",
        "Végétation Moyenne (0.5)": "#74A901",
        "Végétation Éparse (0.3)": "#FCD163",
        "Agriculture (0.2)": "#99B718",
        "Sol Nu (0.1)": "#CE7E45",
        "Pas de Végétation (0.0)": "#FFFFFF",
    }
    Map.add_legend(
        title=f"Indice NDVI - Végétation ({year})",
        legend_dict=legend_dict,
        position="bottomright",
    )

    return Map


def gwsa_data(year: int, region: ee.Geometry) -> dict:
    # Computes true GWSA for the year, returns spatial mean (cm) inside the given region as dict
    gwsa = get_gwsa_image(year)

    data = gwsa.reduceRegion(
        reducer=ee.Reducer.mean(),
        geometry=region,
        scale=55000,
        maxPixels=1e9,
    )
    return data.getInfo()


def ndwi_data(year: int, region: ee.Geometry) -> dict:
    # MODIS NDWI yearly median, returns the spatial mean inside the region as dict
    ndwi_image = get_ndwi_image(year)

    data = ndwi_image.reduceRegion(
        reducer=ee.Reducer.mean(),
        geometry=region,
        scale=1000,
        maxPixels=1e9,
        bestEffort=True,
    )
    return data.getInfo()


def ndvi_data(year: int, region: ee.Geometry) -> dict:
    # MODIS NDVI yearly median, returns the spatial mean inside the region as dict
    ndvi_image = get_ndvi_image(year)

    data = ndvi_image.reduceRegion(
        reducer=ee.Reducer.mean(),
        geometry=region,
        scale=1000,
        maxPixels=1e9,
        bestEffort=True,
    )
    return data.getInfo()


def get_all_regions_data(year: int, index: str) -> dict:
    # Computes spatial mean index values for all 12 Moroccan regions at once using reduceRegions to minimize GEE calls
    # Check cache first
    index_lower = index.lower()
    if index_lower in ["recharge", "groundwater recharge"]:
        index_lower = "recharge"

    cache_key = f"{index_lower}_{year}"
    if cache_key in _regions_cache:
        return _regions_cache[cache_key]

    regions = get_morocco_regions().filter(ee.Filter.eq("shapeGroup", "MAR"))
    if index_lower == "gwsa":
        image, band_name, scale = get_gwsa_image(year), "gwsa", 55000
    elif index_lower == "ndwi":
        image, band_name, scale = get_ndwi_image(year), "ndwi", 5000
    elif index_lower == "ndvi":
        image, band_name, scale = get_ndvi_image(year), "ndvi", 5000
    elif index_lower == "recharge":
        image, band_name, scale = get_recharge_image(year), "recharge", 11000
    else:
        raise ValueError(f"Invalid index '{index}'. Use 'gwsa', 'ndwi', 'ndvi' or 'recharge'.")

    try:
        reduced = image.reduceRegions(
            collection=regions,
            reducer=ee.Reducer.mean(),
            scale=scale,
            tileScale=4,
        )

        features = reduced.getInfo().get("features", [])
        result = {}
        for f in features:
            props = f.get("properties", {})
            name = props.get("shapeName")
            val = props.get("mean")
            if val is None:
                val = props.get(band_name)
            result[name] = val
    except Exception as e:
        print(f"Error computing all regions data for {index} in {year}: {e}")
        return {}  # don't cache failures

    # Save to cache
    _regions_cache[cache_key] = result
    return result


def get_time_series(region_name: str, index: str, start_year: int, end_year: int) -> dict:
    # Computes a yearly time series server-side in one batched GEE call instead of looping year by year
    region_geom = get_region(region_name)
    index_lower = index.lower()
    years = list(range(start_year, end_year + 1))
    ee_years = ee.List(years)

    # Each builder takes (start, end) ee.Dates and returns (image, band_name, scale)
    if index_lower in ["gwsa", "grace"]:
        builder = lambda s, e: (_gwsa_between(s, e), "gwsa", 55000)
    elif index_lower == "ndwi":
        builder = lambda s, e: (_ndwi_between(s, e), "ndwi", 1000)
    elif index_lower == "ndvi":
        builder = lambda s, e: (_ndvi_between(s, e), "ndvi", 1000)
    elif index_lower in ["recharge", "groundwater recharge"]:
        builder = lambda s, e: (_recharge_between(s, e), "recharge", 11000)
    else:
        raise ValueError(f"Invalid index '{index}'. Use 'gwsa', 'ndwi', 'ndvi' or 'recharge'.")

    def compute_year(y):
        y = ee.Number(y)
        start = ee.Date.fromYMD(y.subtract(1), 9, 1)   # farming season y-1/y
        end = start.advance(1, "year")
        image, band, scale = builder(start, end)
        val = image.reduceRegion(
            reducer=ee.Reducer.mean(),
            geometry=region_geom,
            scale=scale,
            maxPixels=1e9,
            bestEffort=True,
        ).get(band)
        return ee.Feature(None, {"year": y, "value": val})

    results = ee.FeatureCollection(ee_years.map(compute_year))
    features = results.getInfo().get("features", [])
    return {
        int(f["properties"]["year"]): f["properties"].get("value")
        for f in features
    }


def get_tile_url(year: int, index: str) -> str:
    # Generates a map tile URL for the specified index and year, allowing the frontend to overlay the satellite layer on a map
    index_lower = index.lower()
    cache_key = f"{index_lower}_{year}"
    if cache_key in _tile_url_cache:
        return _tile_url_cache[cache_key]

    morocco_border = get_boundary()
    
    if index_lower in ["gwsa"]:
        image = get_gwsa_image(year).resample('bilinear').clip(morocco_border)
        vis_params = {
            "min": -2,
            "max": 4,
            "palette": ["#d73027", "#fc8d59", "#fee090", "#e0f3f8", "#91bfdb", "#4575b4"],
        }
    elif index_lower in ["surface water", "ndwi"]:
        image = get_ndwi_image(year).clip(morocco_border)
        vis_params = {
            "min": -0.5,
            "max": 0.5,
            "palette": [
                "#8B4513", "#D2691E", "#F5DEB3", "#FFFACD",
                "#E0FFFF", "#87CEEB", "#4682B4", "#1E90FF", "#0000CD",
            ],
        }
    elif index_lower in ["land use", "ndvi"]:
        image = get_ndvi_image(year).clip(morocco_border)
        vis_params = {
            "min": 0,
            "max": 0.8,
            "palette": [
                "#FFFFFF", "#CE7E45", "#DF923D", "#F1B555", "#FCD163",
                "#99B718", "#74A901", "#66A000", "#529400", "#3E8601",
                "#207401", "#056201",
            ],
        }
    elif index_lower in ["recharge", "groundwater recharge"]:
        image = get_recharge_image(year).resample('bilinear').clip(morocco_border)
        vis_params = {
            "min": -10,
            "max": 8,
            "palette": ["#d73027", "#fc8d59", "#fee090", "#e0f3f8", "#91bfdb", "#4575b4"],
        }
    else:
        raise ValueError(f"Invalid index '{index}'. Use 'gwsa', 'surface water' (ndwi), 'land use' (ndvi) or 'recharge'.")
        
    map_id = image.getMapId(vis_params)
    tile_url = map_id["tile_fetcher"].url_format
    _tile_url_cache[cache_key] = tile_url
    return tile_url

def get_point_data(lat: float, lon: float, year: int) -> dict:
    """
    Queries Earth Engine at a single coordinate using appropriate buffers in parallel.
    - Groundwater (GRACE) and recharge: 25km buffer due to low satellite resolution.
    - NDWI and NDVI (MODIS): 250m buffer, the MODIS pixel size.
    """
    point = ee.Geometry.Point([lon, lat])

    def reduce_at(image, band, radius, scale, label):
        try:
            return image.reduceRegion(
                reducer=ee.Reducer.mean(),
                geometry=point.buffer(radius),
                scale=scale,
                bestEffort=True,
            ).get(band).getInfo()
        except Exception as e:
            print(f"EE Point {label} error: {e}")
            return None

    with ThreadPoolExecutor(max_workers=4) as executor:
        gwsa_year = core_season("gwsa", year)
        f_gwsa = executor.submit(reduce_at, get_gwsa_image(gwsa_year), "gwsa", 25000, 25000, "GW")
        f_ndwi = executor.submit(reduce_at, get_ndwi_image(year), "ndwi", 250, 250, "NDWI")
        f_ndvi = executor.submit(reduce_at, get_ndvi_image(year), "ndvi", 250, 250, "NDVI")
        f_recharge = executor.submit(reduce_at, get_recharge_image(year), "recharge", 25000, 11000, "recharge")

        gw_val = f_gwsa.result()
        ndwi_val = f_ndwi.result()
        ndvi_val = f_ndvi.result()
        recharge_val = f_recharge.result()

    return {
        "lat": lat,
        "lon": lon,
        "year": year,
        "gwsa": gw_val,
        "gwsa_year": gwsa_year,
        "ndwi": ndwi_val,
        "ndvi": ndvi_val,
        "recharge": recharge_val,
    }
