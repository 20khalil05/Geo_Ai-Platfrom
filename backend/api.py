from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime
from collections import Counter
import backend
import chat_advisor
import land_layers
import land_profile

class ChatMessage(BaseModel):
    role: str  # 'user' or 'assistant'
    content: str

class ChatRequest(BaseModel):
    message: str
    history: List[ChatMessage] = []
    current_year: Optional[int] = 2024
    current_index: Optional[str] = None
    current_region: Optional[str] = None
    current_location: Optional[dict] = None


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

# ── In-memory chat history log for admin dashboard ───────────────────────────
chat_history: list = []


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
    
    - **index**: 'gwsa', 'ndwi', or 'ndvi'
    - **year**: e.g. 2020
    """
    index_lower = index.lower()
    if index_lower in ["gwsa", "gwd", "grace", "recharge", "groundwater recharge"] and (year < 2002 or year > 2024):
        raise HTTPException(status_code=400, detail=f"Groundwater data ({index}) is only available from 2002 to 2024. Received year={year}.")
    if index_lower in ["surface water", "ndwi", "land use", "ndvi", "water quantity", "water_quantity", "surface water quantity", "suitability", "land suitability"] and (year < 2017 or year > 2024):
        raise HTTPException(status_code=400, detail=f"Sentinel-2 based data ({index}) is only available from 2017 to 2024. Received year={year}.")
    try:
        tile_url = backend.get_tile_url(year, index)
        return {"index": index, "year": year, "tile_url": tile_url}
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


@app.get("/data/gwd/{year}")
def get_gwd_data(year: int, region: str = Query(..., description="Region name")):
    """Returns mean Groundwater Depth Change (m) for a region and year."""
    try:
        region_geom = backend.get_region(region)
        data = backend.gwd_data(year, region_geom)
        return {"region": region, "year": year, "data": data}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/data/ndwi/{year}")
def get_ndwi_data(year: int, region: str = Query(..., description="Region name")):
    """Returns mean NDWI value for a region and year."""
    try:
        region_geom = backend.get_region(region)
        data = backend.ndwi_data(year, region_geom)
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
    
    - **index**: 'gwsa', 'ndwi', or 'ndvi'
    - **year**: e.g. 2020
    """
    index_lower = index.lower()
    if index_lower in ["gwsa", "gwd", "grace", "recharge", "groundwater recharge"] and (year < 2002 or year > 2024):
        raise HTTPException(status_code=400, detail=f"Groundwater data ({index}) is only available from 2002 to 2024. Received year={year}.")
    if index_lower in ["ndwi", "ndvi", "water quantity", "water_quantity", "surface water quantity", "suitability", "land suitability"] and (year < 2017 or year > 2024):
        raise HTTPException(status_code=400, detail=f"Sentinel-2 based data ({index}) is only available from 2017 to 2024. Received year={year}.")
    try:
        data = backend.get_all_regions_data(year, index)
        return {"index": index, "year": year, "regions": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Time series ──────────────────────────────────────────────────────────────

@app.get("/data/time-series")
def get_time_series(
    region: str = Query(..., description="Region name"),
    index: str = Query(..., description="'groundwater', 'ndwi', or 'ndvi'"),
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

@app.post("/chat")
def chat_query(request: ChatRequest):
    """
    Processes user query about Moroccan indices and investment,
    integrates map context, and returns data-driven analysis.
    """
    try:
        response_text = chat_advisor.generate_chat_response(
            message=request.message,
            history=[{"role": m.role, "content": m.content} for m in request.history],
            year=request.current_year or 2024,
            current_index=request.current_index,
            current_region=request.current_region,
            current_location=request.current_location
        )

        # Log this interaction for admin dashboard
        location_title = None
        if request.current_location and isinstance(request.current_location, dict):
            location_title = request.current_location.get("title", None)

        chat_history.append({
            "timestamp": datetime.now().isoformat(),
            "user_message": request.message,
            "ai_response": response_text[:300] if response_text else "",
            "index": request.current_index,
            "region": request.current_region or location_title,
            "year": request.current_year or 2024,
        })

        return {"response": response_text}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/data/point")
def get_point_data(lat: float = Query(..., description="Latitude"), lon: float = Query(..., description="Longitude"), year: int = Query(..., description="Year")):
    """Returns Groundwater, NDWI, and NDVI values for a specific coordinate point and year."""
    if year < 2002 or year > 2024:
        raise HTTPException(status_code=400, detail=f"Data is only available from 2002 to 2024. Received year={year}.")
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
def get_layer_tile(layer_id: str, year: int = Query(2024, description="Year (clamped to data availability)")):
    """Earth Engine tile URL for a land-profile layer."""
    try:
        return land_profile.get_layer_tile(layer_id, year)
    except land_profile.UnknownLayer as e:
        raise HTTPException(status_code=404, detail=str(e))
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
    year: int = Query(2024, description="Year (each layer is clamped to its data availability)"),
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
    year: int = Query(2024),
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


# ── Admin Endpoints ──────────────────────────────────────────────────────────

@app.get("/admin/history")
def get_admin_history(
    limit: int = Query(50, description="Max number of records to return"),
    offset: int = Query(0, description="Offset for pagination"),
):
    """Returns the chat interaction history log (most recent first)."""
    sorted_history = list(reversed(chat_history))
    page = sorted_history[offset : offset + limit]
    return {
        "total": len(chat_history),
        "limit": limit,
        "offset": offset,
        "history": page,
    }


@app.get("/admin/stats")
def get_admin_stats():
    """Returns aggregated usage statistics for the admin dashboard."""
    total_queries = len(chat_history)

    # Most queried regions
    region_counter = Counter(
        entry["region"] for entry in chat_history if entry.get("region")
    )
    top_regions = region_counter.most_common(5)

    # Most used indices
    index_counter = Counter(
        entry["index"] for entry in chat_history if entry.get("index")
    )
    top_indices = index_counter.most_common(5)

    # Queries per day
    day_counter = Counter(
        entry["timestamp"][:10] for entry in chat_history if entry.get("timestamp")
    )
    queries_per_day = [
        {"date": date, "count": count}
        for date, count in sorted(day_counter.items())
    ]

    return {
        "total_queries": total_queries,
        "top_regions": [{"name": r, "count": c} for r, c in top_regions],
        "top_indices": [{"name": i, "count": c} for i, c in top_indices],
        "queries_per_day": queries_per_day,
    }

