"""
Winter chill for fruit trees with the Dynamic Model (Fishman, Erez & Couvillon 1987),
in chill portions. Port of `Dynamic_Model()` from the R package chillR (Luedeling).

The model runs hour by hour and each hour depends on the previous one, so it is computed
in Python on an hourly temperature series rather than per pixel in Earth Engine.

  chill_portions(hourly_temps_c)          → chill portions accumulated over the series
  winter_chill(lat, lon, end_season, n)   → {"mean", "safe", "winters"} from ERA5-Land hourly
"""

import math
from concurrent.futures import ThreadPoolExecutor

import ee

ERA5_HOURLY = "ECMWF/ERA5_LAND/HOURLY"
SRTM = "USGS/SRTMGL1_003"
ERA5_CELL_DEG = 0.1          # ERA5-Land grid
LAPSE_RATE = -0.0065         # °C per metre (standard atmosphere)

# Dynamic Model constants (chillR)
E0, E1 = 4153.5, 12888.8
A0, A1 = 139500.0, 2.567e18
SLP, TETMLT = 1.6, 277.0
AA, EE_ = A0 / A1, E1 - E0


def chill_portions(temps_c) -> float:
    """Chill portions accumulated over a list of hourly temperatures (°C)."""
    portions = 0.0
    inter_e = 0.0          # intermediate product of the previous hour
    prev_xi = 0.0
    for t in temps_c:
        tk = t + 273.0
        ftmprt = SLP * TETMLT * (tk - TETMLT) / tk
        sr = math.exp(ftmprt)
        xi = sr / (1.0 + sr)
        xs = AA * math.exp(EE_ / tk)
        ak1 = A1 * math.exp(-E1 / tk)
        # once the intermediate product reaches 1, a share of it is fixed as a portion
        s = inter_e if inter_e < 1 else inter_e - inter_e * prev_xi
        inter_e = xs - (xs - s) * math.exp(-ak1)
        if inter_e >= 1:
            portions += inter_e * xi
        prev_xi = xi
    return portions


def _elevation_offset(lat: float, lon: float) -> float:
    """Point elevation minus the mean elevation of its ERA5-Land cell, in metres."""
    clat = round(lat / ERA5_CELL_DEG) * ERA5_CELL_DEG
    clon = round(lon / ERA5_CELL_DEG) * ERA5_CELL_DEG
    h = ERA5_CELL_DEG / 2
    cell = ee.Geometry.Rectangle([clon - h, clat - h, clon + h, clat + h])
    dem = ee.Image(SRTM).select("elevation")
    point_elev = dem.reduceRegion(ee.Reducer.mean(), ee.Geometry.Point([lon, lat]).buffer(100), 30)
    cell_elev = dem.reduceRegion(ee.Reducer.mean(), cell, 300, bestEffort=True)
    values = ee.Dictionary({"p": point_elev.get("elevation"), "c": cell_elev.get("elevation")}).getInfo()
    if values.get("p") is None or values.get("c") is None:
        return 0.0
    return values["p"] - values["c"]


def _winter_temps(lat: float, lon: float, season: int) -> list:
    """Hourly ERA5-Land 2 m temperature (°C), 1 Nov (season-1) → end of Feb (season)."""
    rows = (
        ee.ImageCollection(ERA5_HOURLY)
        .filterDate(f"{season - 1}-11-01", f"{season}-03-01")
        .select("temperature_2m")
        .getRegion(ee.Geometry.Point([lon, lat]), 11132)
        .getInfo()
    )
    header, data = rows[0], rows[1:]
    i_time, i_t = header.index("time"), header.index("temperature_2m")
    data.sort(key=lambda r: r[i_time])
    return [r[i_t] - 273.15 for r in data if r[i_t] is not None]


def winter_chill(lat: float, lon: float, end_season: int, n_winters: int = 10) -> dict:
    """Chill portions for each of the n winters ending in `end_season`, corrected for elevation.

    mean: average over the winters
    safe: chill reached in 9 winters out of 10 (10th percentile, "safe winter chill")
    """
    offset_c = _elevation_offset(lat, lon) * LAPSE_RATE
    seasons = list(range(end_season - n_winters + 1, end_season + 1))
    with ThreadPoolExecutor(max_workers=n_winters) as pool:
        series = list(pool.map(lambda s: _winter_temps(lat, lon, s), seasons))
    winters = {
        s: round(chill_portions([t + offset_c for t in temps]), 1)
        for s, temps in zip(seasons, series) if len(temps) > 2000
    }
    if not winters:
        return {"mean": None, "safe": None, "winters": {}}
    values = sorted(winters.values())
    mean = sum(values) / len(values)
    # 10th percentile with linear interpolation
    pos = 0.1 * (len(values) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(values) - 1)
    safe = values[lo] + (values[hi] - values[lo]) * (pos - lo)
    return {"mean": round(mean, 1), "safe": round(safe, 1), "winters": winters,
            "elevation_correction_c": round(offset_c, 2)}
