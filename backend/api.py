from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware
from typing import Optional
import backend
import land_layers
import land_profile

app = FastAPI(
    title="Geo AI Morocco",
    description="API for geospatial analysis of Morocco using Google Earth Engine",
    version="1.0.0",
)

# ── CORS ─────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Seasons ──────────────────────────────────────────────────────────────────
# Year N = farming season N-1/N (1 Sep N-1 → 31 Aug N).
LAST_SEASON = 2026   # 2025/26: CHIRPS, ERA5-Land, MODIS and FLDAS cover it; slower datasets fall back

def _check_season(index_lower: str, index: str, year: int):
    # GWSA beyond the last GRACE season is served for that last season (see backend.core_season)
    if index_lower in ["gwsa", "grace", "water surplus", "surplus"] and (year < 2003 or year > LAST_SEASON):
        raise HTTPException(status_code=400, detail=f"Groundwater data ({index}) is only available for seasons 2003 to {LAST_SEASON}. Received year={year}.")
    if index_lower in ["moisture", "ndmi", "land use", "ndvi"] and (year < 2001 or year > LAST_SEASON):
        raise HTTPException(status_code=400, detail=f"MODIS data ({index}) is only available for seasons 2001 to {LAST_SEASON}. Received year={year}.")


# ── Regions ──────────────────────────────────────────────────────────────────

@app.get("/regions")
def get_regions():
    """Returns all 12 Moroccan admin regions."""
    try:
        regions = backend.list_regions_morocco()
        return {"regions": regions}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Tile URLs (for map overlays) ─────────────────────────────────────────────

@app.get("/tile/{index}/{year}")
def get_tile(index: str, year: int):
    """
    Returns a tile URL for a given index and year.
    
    - **index**: 'gwsa', 'ndmi', 'ndvi' or 'surplus'
    - **year**: e.g. 2020
    """
    index_lower = index.lower()
    _check_season(index_lower, index, year)
    try:
        year_used = backend.core_season(index_lower, year)
        tile_url = backend.get_tile_url(year_used, index)
        return {"index": index, "year": year, "year_used": year_used, "tile_url": tile_url}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Single region data ───────────────────────────────────────────────────────

@app.get("/data/gwsa/{year}")
def get_gwsa_data(year: int, region: str = Query(..., description="Region name")):
    """Returns mean Groundwater Storage Anomaly (cm) for a region and year."""
    try:
        region_geom = backend.get_region(region)
        data = backend.gwsa_data(year, region_geom)
        return {"region": region, "year": year, "data": data}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/data/ndmi/{year}")
def get_ndmi_data(year: int, region: str = Query(..., description="Region name")):
    """Returns mean NDMI (vegetation moisture) for a region and season."""
    try:
        region_geom = backend.get_region(region)
        data = backend.ndmi_data(year, region_geom)
        return {"region": region, "year": year, "data": data}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/data/ndvi/{year}")
def get_ndvi_data(year: int, region: str = Query(..., description="Region name")):
    """Returns mean NDVI value for a region and year."""
    try:
        region_geom = backend.get_region(region)
        data = backend.ndvi_data(year, region_geom)
        return {"region": region, "year": year, "data": data}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── All regions at once ──────────────────────────────────────────────────────

@app.get("/data/all-regions/{index}/{year}")
def get_all_regions(index: str, year: int):
    """
    Returns mean index value for all 12 Moroccan regions in one call.
    
    - **index**: 'gwsa', 'ndmi', 'ndvi' or 'surplus'
    - **year**: e.g. 2020
    """
    index_lower = index.lower()
    _check_season(index_lower, index, year)
    try:
        year_used = backend.core_season(index_lower, year)
        data = backend.get_all_regions_data(year_used, index)
        return {"index": index, "year": year, "year_used": year_used, "regions": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Time series ──────────────────────────────────────────────────────────────

@app.get("/data/time-series")
def get_time_series(
    region: str = Query(..., description="Region name"),
    index: str = Query(..., description="'gwsa', 'ndmi', 'ndvi' or 'surplus'"),
    start_year: int = Query(..., description="Start year"),
    end_year: int = Query(..., description="End year"),
):
    """
    Returns yearly index values for a region over a range of years.
    Useful for building charts and trend analysis.
    """
    if start_year > end_year:
        raise HTTPException(status_code=400, detail="start_year must be <= end_year")
    try:
        data = backend.get_time_series(region, index, start_year, end_year)
        return {
            "region": region,
            "index": index,
            "start_year": start_year,
            "end_year": end_year,
            "series": data,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/admin2")
def get_admin2():
    """Returns the GEE tile URL for the administrative regions of Morocco."""
    try:
        tile_url = backend.admin2()
        return {"tile_url": tile_url}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/data/point")
def get_point_data(lat: float = Query(..., description="Latitude"), lon: float = Query(..., description="Longitude"), year: int = Query(..., description="Year")):
    """Returns groundwater storage anomaly, water surplus, NDMI and NDVI at a point for a farming season."""
    if year < 2003 or year > LAST_SEASON:
        raise HTTPException(status_code=400, detail=f"Data is only available for seasons 2003 to {LAST_SEASON}. Received year={year}.")
    try:
        data = backend.get_point_data(lat, lon, year)
        return data
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Land profile: agronomic data layers ──────────────────────────────────────

@app.get("/layers")
def get_layer_catalog():
    """All land-profile layers grouped by category, with legend and rating metadata."""
    return land_layers.catalog()


@app.get("/layers/{layer_id}/tile")
def get_layer_tile(layer_id: str, year: int = Query(2026, description="Season (clamped to data availability)")):
    """Earth Engine tile URL for a land-profile layer."""
    try:
        return land_profile.get_layer_tile(layer_id, year)
    except land_profile.UnknownLayer as e:
        raise HTTPException(status_code=404, detail=str(e))
    except land_profile.NotMappable as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _profile_or_error(lat, lon, region, year):
    if region:
        return land_profile.region_profile(region, year)
    if lat is None or lon is None:
        raise HTTPException(status_code=400, detail="Give lat and lon, or region.")
    if not (20.5 <= lat <= 36.1 and -17.5 <= lon <= -0.9):
        raise HTTPException(status_code=400, detail="Location is outside Morocco.")
    return land_profile.point_profile(lat, lon, year)


@app.get("/land-profile")
def get_land_profile(
    lat: Optional[float] = Query(None, description="Latitude"),
    lon: Optional[float] = Query(None, description="Longitude"),
    region: Optional[str] = Query(None, description="Region name (instead of lat/lon)"),
    year: int = Query(2026, description="Season (each layer is clamped to its data availability)"),
):
    """Every agronomic variable for a point (100 m around it) or a region, rated good/fair/poor."""
    try:
        return _profile_or_error(lat, lon, region, year)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/land-profile/export")
def export_land_profile(
    lat: Optional[float] = Query(None),
    lon: Optional[float] = Query(None),
    region: Optional[str] = Query(None),
    year: int = Query(2026),
    format: str = Query("csv", pattern="^(csv|json)$"),
):
    """Downloads the land profile as CSV (one row per variable) or JSON."""
    try:
        profile = _profile_or_error(lat, lon, region, year)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    place = region.replace(" ", "_") if region else f"{lat:.4f}_{lon:.4f}"
    filename = f"land_profile_{place}_{year}.{format}"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if format == "json":
        import json
        return Response(json.dumps(profile, ensure_ascii=False, indent=2),
                        media_type="application/json", headers=headers)
    return Response(land_profile.profile_to_csv(profile), media_type="text/csv", headers=headers)
