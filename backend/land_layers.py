"""
Land-profile layer catalog (Google Earth Engine).

Every agronomic variable the platform knows about is declared ONCE here, with:
  - how to compute it in Earth Engine          (build), or in Python for a point (point_fn)
  - how to draw it on the map                   (vis / classes / display)
  - how to read it for an agricultural decision (rating thresholds + notes)

`land_profile.py` uses this catalog to extract values (point / region / CSV)
and to serve map tiles, and `/layers` sends the metadata to the frontend so
menus and legends are generated from the same source of truth.

Time conventions
  - Year N means the farming season N-1/N: 1 September N-1 → 31 August N
    (the Moroccan "campagne agricole"; rain falls October–April).
  - Layers with a `window` are long-term values over the `window` seasons ending
    at the selected one (means or frequencies): these are the ones a land
    investment should be judged on. Layers without a window describe one season
    (monitoring).

Thresholds are general agronomic rules of thumb for Moroccan conditions. They
describe a single factor, they are not an investment verdict on their own.
"""

import datetime
import math
from dataclasses import dataclass, field
from typing import Callable, Optional

import ee

import backend
import chill

# ── Dataset IDs ──────────────────────────────────────────────────────────────
CHIRPS = "UCSB-CHG/CHIRPS/PENTAD"            # v2 ends Dec 2026 → move to UCSB-CHC/CHIRPS/V3/PENTAD
TERRACLIMATE = "IDAHO_EPSCOR/TERRACLIMATE"
ERA5_MONTHLY = "ECMWF/ERA5_LAND/MONTHLY_AGGR"
ERA5_DAILY = "ECMWF/ERA5_LAND/DAILY_AGGR"
MODIS_NDVI = "MODIS/061/MOD13Q1"
ISDA = "ISDASOIL/Africa/v1/"
SRTM = "USGS/SRTMGL1_003"
GMTED = "USGS/GMTED2010_FULL"
MERIT_HYDRO = "MERIT/Hydro/v1_0_1"
JRC_WATER = "JRC/GSW1_4/GlobalSurfaceWater"
WORLDCOVER = "ESA/WorldCover/v200"
WORLDCEREAL = "ESA/WorldCereal/2021/MODELS/v100"
ACCESSIBILITY = "Oxford/MAP/accessibility_to_cities_2015_v1_0"   # deprecated but available
GHSL_BUILT = "JRC/GHSL/P2023A/GHS_BUILT_S"                        # built-up surface, 100 m, 5-year epochs
WDPA = "WCMC/WDPA/current/polygons"
CMIP6 = "NASA/GDDP-CMIP6"
GRACE = backend.GRACE_DATASET

# 10 models from 10 different modelling centres, from cooler (INM-CM5-0) to warmer (UKESM1-0-LL)
CMIP6_MODELS = ["ACCESS-CM2", "CNRM-ESM2-1", "EC-Earth3", "GFDL-ESM4", "INM-CM5-0",
                "IPSL-CM6A-LR", "MIROC6", "MPI-ESM1-2-HR", "MRI-ESM2-0", "UKESM1-0-LL"]
# Precomputed by scripts/precompute_future_climate.py (too slow to compute live)
FUTURE_CLIMATE_ASSET = f"projects/{backend.EE_PROJECT}/assets/ardi_invest/future_climate_ssp245_v1"
CLIMATOLOGY = (1991, 2020)   # WMO standard normal period, as seasons 1990/91 → 2019/20
LAPSE_RATE = -0.0065         # °C per metre, used to bring ERA5-Land temperatures to the real elevation
GRACE_TREND_START = 2003     # first full year of GRACE

# ── Palettes ─────────────────────────────────────────────────────────────────
P_RAIN = ["#8c510a", "#d8b365", "#f6e8c3", "#c7eae5", "#5ab4ac", "#01665e"]
P_DIVERGING = ["#b2182b", "#ef8a62", "#fddbc7", "#f7f7f7", "#d1e5f0", "#67a9cf", "#2166ac"]
P_HEAT = ["#ffffb2", "#fecc5c", "#fd8d3c", "#f03b20", "#bd0026"]
P_COLD = ["#f7fbff", "#c6dbef", "#6baed6", "#2171b5", "#08306b"]
P_VEG = ["#ffffff", "#ce7e45", "#f1b555", "#fcd163", "#99b718", "#66a000", "#3e8601", "#056201"]
P_SOIL = ["#fff7bc", "#fec44f", "#d95f0e", "#993404", "#4d1f05"]
P_TERRAIN = ["#1a9850", "#91cf60", "#d9ef8b", "#fee08b", "#fc8d59", "#d73027"]
P_ELEV = ["#006837", "#78c679", "#ffffbf", "#d9a066", "#8c510a", "#f5f5f5"]
P_SEQ = ["#f7fcf5", "#c7e9c0", "#74c476", "#238b45", "#00441b"]
P_PURPLE = ["#fcfbfd", "#dadaeb", "#9e9ac8", "#6a51a3", "#3f007d"]
P_RISK = ["#1a9850", "#d9ef8b", "#fee08b", "#fc8d59", "#d73027"]

INF = float("inf")


@dataclass
class Layer:
    id: str
    name: str
    category: str
    unit: str
    description: str
    source: str
    build: Optional[Callable[[int], ee.Image]]
    native_scale: float                       # metres; sampling scale
    vis: Optional[dict] = None                # {"min","max","palette"} for continuous layers
    classes: Optional[dict] = None            # {value: (label, color, level, note)} for categorical
    rating: list = field(default_factory=list)  # ascending [(upper_bound, level, note)]
    dataset: Optional[str] = None             # key in DATASET_YEARS → layer varies with the season
    window: int = 0                           # >0: long-term value over this many seasons
    reducer: str = "mean"                     # mean | sum
    sum_radius: int = 0                       # for reducer="sum" at a point (metres)
    display: Optional[Callable[[ee.Image], ee.Image]] = None  # map-only transform (e.g. selfMask)
    digits: int = 2
    period: str = ""                          # human-readable time span (static layers)
    slow: bool = False                        # heavy computation: tiles render slowly
    region_scale: Optional[float] = None      # metres; coarser grid for heavy regional means
    point_fn: Optional[Callable] = None       # (lat, lon, season) → {"value", "detail"}: Python, points only
    detail: Optional[Callable[[dict], str]] = None   # extra bands of the image → short text after the note

    @property
    def temporal(self) -> bool:
        return self.dataset is not None

    @property
    def mappable(self) -> bool:
        return self.build is not None

    def metadata(self) -> dict:
        meta = {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "unit": self.unit,
            "description": self.description,
            "source": self.source,
            "temporal": self.temporal,
            "window": self.window,
            "period": self.period,
            "slow": self.slow,
            "map": self.mappable,
            "type": "categorical" if self.classes else "continuous",
        }
        if self.classes:
            meta["classes"] = [
                {"value": v, "label": c[0], "color": c[1], "level": c[2]}
                for v, c in self.classes.items()
            ]
        else:
            meta["vis"] = self.vis
        meta["rating"] = [
            {"below": None if b == INF else b, "level": lvl, "note": note}
            for b, lvl, note in self.rating
        ]
        return meta


# ── Season availability ──────────────────────────────────────────────────────
# Datasets publish with different delays (TerraClimate ≈ 1–2 years, ERA5 ≈ days).
# For each one we ask Earth Engine once for its last complete farming season.
DATASET_YEARS = {
    # key: (collection id, first full season)
    "chirps": (CHIRPS, 1982),
    "terraclimate": (TERRACLIMATE, 1959),
    "era5_monthly": (ERA5_MONTHLY, 1951),
    "era5_daily": (ERA5_DAILY, 1951),
    "modis": (MODIS_NDVI, 2001),
    "water_balance": (CHIRPS, 1982),          # CHIRPS rainfall − ERA5-Land reference ET
    "grace": (GRACE, GRACE_TREND_START + 5),   # a trend needs at least 5 years
}
_last_year_cache: dict = {}


def season_label(year: int) -> str:
    return f"{year - 1}/{str(year)[-2:]}"


def last_full_year(key: str) -> int:
    """Last season (N = September N-1 → August N) fully covered by the dataset."""
    if key in _last_year_cache:
        return _last_year_cache[key]
    collection_id, _ = DATASET_YEARS[key]
    this_year = datetime.date.today().year
    try:
        last_ms = (
            ee.ImageCollection(collection_id)
            .filterDate(f"{this_year - 4}-01-01", f"{this_year + 1}-01-01")
            .aggregate_max("system:time_start")
            .getInfo()
        )
        last = datetime.datetime.fromtimestamp(last_ms / 1000, datetime.timezone.utc)
        # a season is complete once the dataset reaches August
        year = last.year if last.month >= 8 else last.year - 1
        if not (DATASET_YEARS[key][1] <= year <= this_year):
            raise ValueError(f"implausible last season {year}")
    except Exception as e:
        print(f"⚠️  Could not read latest date of {collection_id}: {e}")
        year = this_year - 2
    _last_year_cache[key] = year
    return year


def clamp_year(layer: Layer, year: int) -> Optional[int]:
    """Returns the season actually used for this layer (None for static layers)."""
    if not layer.temporal:
        return None
    first = DATASET_YEARS[layer.dataset][1]
    return max(first, min(int(year), last_full_year(layer.dataset)))


def window_seasons(layer: Layer, year: int) -> list:
    """Seasons averaged by a long-term layer, ending at `year` (already clamped)."""
    first = DATASET_YEARS[layer.dataset][1]
    return list(range(max(first, year - layer.window + 1), year + 1))


def period_text(layer: Layer, year_used: Optional[int]) -> str:
    if year_used is None:
        return layer.period
    if layer.window:
        seasons = window_seasons(layer, year_used)
        return f"{len(seasons)} seasons, {season_label(seasons[0])}–{season_label(seasons[-1])}"
    return f"season {season_label(year_used)}"


def _season(year: int):
    """Farming season `year`: 1 Sep (year-1) → 31 Aug (year)."""
    return f"{year - 1}-09-01", f"{year}-09-01"


def _seasons(year: int, n: int, first: int):
    return list(range(max(first, year - n + 1), year + 1))


def _mean_of(images) -> ee.Image:
    return ee.ImageCollection.fromImages(images).mean()


# ── Water ────────────────────────────────────────────────────────────────────

def _chirps_season(year) -> ee.Image:
    return ee.ImageCollection(CHIRPS).filterDate(*_season(year)).select("precipitation").sum()


def _chirps_climatology():
    start, end = CLIMATOLOGY
    stack = ee.ImageCollection.fromImages([_chirps_season(y) for y in range(start, end + 1)])
    return stack.mean(), stack.reduce(ee.Reducer.stdDev())


def build_rain_mean(year):
    seasons = _seasons(year, 20, DATASET_YEARS["chirps"][1])
    return _mean_of([_chirps_season(y) for y in seasons]).rename("rain_mean")


def build_rain_dry_freq(year):
    seasons = _seasons(year, 20, DATASET_YEARS["chirps"][1])
    return _mean_of([_chirps_season(y).lt(300) for y in seasons]).multiply(100).rename("rain_dry_freq")


def build_rain_season(year):
    return _chirps_season(year).rename("rain_season")


def build_rain_anomaly(year):
    mean, std = _chirps_climatology()
    return _chirps_season(year).subtract(mean).divide(std).rename("rain_anomaly")


def build_rain_cv(_year):
    mean, std = _chirps_climatology()
    return std.divide(mean).multiply(100).rename("rain_cv")


def build_aridity(_year=None):
    start, end = CLIMATOLOGY
    col = ee.ImageCollection(TERRACLIMATE).filterDate(f"{start - 1}-09-01", f"{end}-09-01")
    pr = col.select("pr").sum()
    pet = col.select("pet").sum().multiply(0.1)
    return pr.divide(pet).rename("aridity_index")


def build_water_deficit(year):
    seasons = _seasons(year, 10, DATASET_YEARS["terraclimate"][1])
    start = _season(seasons[0])[0]
    end = _season(seasons[-1])[1]
    total = ee.ImageCollection(TERRACLIMATE).filterDate(start, end).select("def").sum().multiply(0.1)
    return total.divide(len(seasons)).rename("water_deficit")


def build_dist_water(_year):
    # Water present ≥ 50 % of the time since 1984, read on a fixed 1 km grid so the
    # value does not change with map zoom (lakes, reservoirs and large rivers;
    # streams narrower than ~1 km mostly disappear at this resolution).
    proj = ee.Projection("EPSG:3857").atScale(1000)
    water = ee.Image(JRC_WATER).select("occurrence").unmask(0).gte(50)
    dist_px = water.fastDistanceTransform(150, "pixels", "squared_euclidean").sqrt()
    return dist_px.reproject(proj).rename("dist_water")   # 1 px = 1 km


def _monthly_gwsa(img):
    """GRACE monthly TWSA minus the FLDAS surface-storage anomaly of the same month (cm)."""
    date = ee.Date(img.get("system:time_start"))
    month = ee.Date.fromYMD(date.get("year"), date.get("month"), 1)
    surface = backend._lsm_surface_storage(month, month.advance(1, "month")).subtract(
        backend._get_lsm_baseline())
    t = date.difference(ee.Date(f"{GRACE_TREND_START}-01-01"), "year")
    angle = t.multiply(2 * math.pi)
    return (
        ee.Image.constant(1).toFloat().rename("const")
        .addBands(ee.Image.constant(t).toFloat().rename("t"))
        .addBands(ee.Image.constant(angle.cos()).toFloat().rename("cos"))
        .addBands(ee.Image.constant(angle.sin()).toFloat().rename("sin"))
        .addBands(img.select("lwe_thickness").subtract(surface).toFloat().rename("gwsa"))
    )


def build_gw_trend(year):
    # Linear trend of monthly groundwater storage since 2003, with an annual cycle
    # (cos/sin terms) so the seasonal swing and the 2017–18 GRACE gap do not bias it.
    months = (
        ee.ImageCollection(GRACE)
        .filterDate(f"{GRACE_TREND_START}-01-01", _season(year)[1])
        .map(_monthly_gwsa)
    )
    fit = months.reduce(ee.Reducer.linearRegression(numX=4, numY=1))
    return fit.select("coefficients").arrayGet([1, 0]).rename("gw_trend")   # cm / year


# ── Soil (iSDAsoil 30 m) ─────────────────────────────────────────────────────

def _isda(name, band="mean_0_20"):
    return ee.Image(ISDA + name).select(band)


def _log_isda(name, band="mean_0_20"):
    return _isda(name, band).divide(10).exp().subtract(1)


def build_soil_ph(_y):
    return _isda("ph").divide(10).rename("soil_ph")


def build_soil_oc(_y):
    return _log_isda("carbon_organic").rename("soil_oc")


def build_soil_n(_y):
    return _isda("nitrogen_total").divide(100).exp().subtract(1).rename("soil_n")


def build_soil_p(_y):
    return _log_isda("phosphorus_extractable").rename("soil_p")


def build_soil_k(_y):
    return _log_isda("potassium_extractable").rename("soil_k")


def build_soil_texture(_y):
    return _isda("texture_class", "texture_0_20").rename("soil_texture")


def build_soil_depth(_y):
    return _isda("bedrock_depth", "mean_0_200").rename("soil_depth")


def build_stoniness(_y):
    # coarse fragments, mean of 0–20 and 20–50 cm (iSDA stores log values: exp(x/10) − 1)
    return (
        _log_isda("stone_content", "mean_0_20").add(_log_isda("stone_content", "mean_20_50"))
        .divide(2).rename("stoniness")
    )


def _available_water(depth_band):
    """Saxton & Rawls (2006): plant-available water (m³/m³) = θ(33 kPa) − θ(1500 kPa),
    from sand, clay (fractions) and organic matter (%)."""
    s = _isda("sand_content", depth_band).divide(100)
    c = _isda("clay_content", depth_band).divide(100)
    om = _log_isda("carbon_organic", depth_band).divide(10).multiply(1.724).min(8)   # g/kg C → % OM
    v = {"S": s, "C": c, "OM": om}
    t1500t = ee.Image().expression(
        "-0.024*S + 0.487*C + 0.006*OM + 0.005*S*OM - 0.013*C*OM + 0.068*S*C + 0.031", v)
    t1500 = t1500t.add(t1500t.multiply(0.14).subtract(0.02))
    t33t = ee.Image().expression(
        "-0.251*S + 0.195*C + 0.011*OM + 0.006*S*OM - 0.027*C*OM + 0.452*S*C + 0.299", v)
    t33 = t33t.add(t33t.pow(2).multiply(1.283).subtract(t33t.multiply(0.374)).subtract(0.015))
    return t33.subtract(t1500).max(0)


def build_taw(_y):
    # Total available water in the root zone (mm) = AWC × rooting depth × (1 − stones).
    # Rooting depth = depth to bedrock, capped at 1 m (tree crops; ~0.6 m for cereals).
    awc = _available_water("mean_0_20").add(_available_water("mean_20_50")).divide(2)
    root_mm = build_soil_depth(None).min(100).multiply(10)
    stones = build_stoniness(None).divide(100).min(0.9)
    return awc.multiply(root_mm).multiply(ee.Image(1).subtract(stones)).rename("taw")


# ── Climate ──────────────────────────────────────────────────────────────────

_elev_delta_image = None


def _elev_delta() -> ee.Image:
    """Real elevation (SRTM 30 m) minus the mean elevation of the ERA5-Land 0.1° cell (m)."""
    global _elev_delta_image
    if _elev_delta_image is None:
        era5_proj = ee.ImageCollection(ERA5_DAILY).first().projection()
        cell_mean = (
            ee.Image(GMTED).select("mea")
            .reduceResolution(ee.Reducer.mean(), maxPixels=4096)
            .reproject(era5_proj)
        )
        _elev_delta_image = ee.Image(SRTM).select("elevation").subtract(cell_mean)
    return _elev_delta_image


def _corrected(img: ee.Image, band: str) -> ee.Image:
    """ERA5-Land temperature (K) brought to the real elevation with a standard lapse rate."""
    return img.select(band).add(_elev_delta().multiply(LAPSE_RATE))


def _daily_window(year, n=10):
    seasons = _seasons(year, n, DATASET_YEARS["era5_daily"][1])
    col = ee.ImageCollection(ERA5_DAILY).filterDate(_season(seasons[0])[0], _season(seasons[-1])[1])
    return col, len(seasons)


def build_temp_mean(year):
    seasons = _seasons(year, 10, DATASET_YEARS["era5_monthly"][1])
    col = ee.ImageCollection(ERA5_MONTHLY).filterDate(_season(seasons[0])[0], _season(seasons[-1])[1])
    return _corrected(col.select("temperature_2m").mean(), "temperature_2m").subtract(273.15).rename("temp_mean")


def build_frost_days(year):
    col, n = _daily_window(year)
    days = col.map(lambda img: _corrected(img, "temperature_2m_min").lt(273.15)).sum()
    return days.divide(n).rename("frost_days")


def build_late_frost(year):
    # % of springs with at least one night below −1 °C between 15 Feb and 15 Apr,
    # when almond and stone-fruit blossom is killed.
    seasons = _seasons(year, 10, DATASET_YEARS["era5_daily"][1])
    springs = [
        ee.ImageCollection(ERA5_DAILY).filterDate(f"{y}-02-15", f"{y}-04-16")
        .map(lambda img: _corrected(img, "temperature_2m_min").lt(272.15)).max()
        for y in seasons
    ]
    return _mean_of(springs).multiply(100).rename("late_frost")


def build_heat_days(year):
    col, n = _daily_window(year)
    days = col.map(lambda img: _corrected(img, "temperature_2m_max").gt(313.15)).sum()
    return days.divide(n).rename("heat_days")


def build_gdd(year):
    col, n = _daily_window(year)

    def daily_gdd(img):
        tmean = _corrected(img, "temperature_2m_max").add(_corrected(img, "temperature_2m_min")).divide(2)
        return tmean.subtract(283.15).max(0)          # base 10 °C

    return col.map(daily_gdd).sum().divide(n).rename("gdd")


def point_chill(lat, lon, year):
    result = chill.winter_chill(lat, lon, year, n_winters=10)
    if result["safe"] is None:
        return {"value": None, "detail": ""}
    return {
        "value": result["safe"],
        "detail": f"mean {result['mean']} CP over {len(result['winters'])} winters",
    }


def build_solar(year):
    seasons = _seasons(year, 10, DATASET_YEARS["era5_monthly"][1])
    col = ee.ImageCollection(ERA5_MONTHLY).filterDate(_season(seasons[0])[0], _season(seasons[-1])[1])
    total = col.select("surface_solar_radiation_downwards_sum").sum().divide(3.6e6)   # J/m² → kWh/m²
    return total.divide(len(seasons)).rename("solar_radiation")


def build_wind(year):
    col, _ = _daily_window(year)

    def speed(img):
        return img.expression("sqrt(u*u + v*v)", {
            "u": img.select("u_component_of_wind_10m"),
            "v": img.select("v_component_of_wind_10m"),
        })

    return col.map(speed).mean().rename("wind_speed")


def _svp(t_c):
    """Saturation vapour pressure (kPa) at t_c (°C)."""
    return t_c.multiply(17.27).divide(t_c.add(237.3)).exp().multiply(0.6108)


def _et0_daily(img):
    """FAO-56 Penman-Monteith reference evapotranspiration (mm/day) from ERA5-Land daily data.
    Net radiation = 0.77 × incoming shortwave (grass albedo 0.23) + ERA5 net longwave. This is
    biased low in Morocco (hot bare ground loses more longwave than grass), so it is only used
    inside a standardised index, where a constant bias cancels out."""
    tmax = img.select("temperature_2m_max").subtract(273.15)
    tmin = img.select("temperature_2m_min").subtract(273.15)
    t = tmax.add(tmin).divide(2)
    es = _svp(tmax).add(_svp(tmin)).divide(2)
    ea = _svp(img.select("dewpoint_temperature_2m").subtract(273.15))
    delta = _svp(t).multiply(4098).divide(t.add(237.3).pow(2))
    gamma = img.select("surface_pressure").divide(1000).multiply(0.000665)
    u2 = img.expression("sqrt(u*u + v*v)", {"u": img.select("u_component_of_wind_10m"),
                                            "v": img.select("v_component_of_wind_10m")}).multiply(0.748)
    rn = (img.select("surface_solar_radiation_downwards_sum").multiply(0.77)
          .add(img.select("surface_net_thermal_radiation_sum")).divide(1e6))       # MJ/m²/day
    num = delta.multiply(rn).multiply(0.408).add(
        gamma.multiply(900).divide(t.add(273)).multiply(u2).multiply(es.subtract(ea)))
    den = delta.add(gamma.multiply(u2.multiply(0.34).add(1)))
    return num.divide(den).max(0)


def _water_balance(year) -> ee.Image:
    """Season rainfall (CHIRPS) minus season reference ET (ERA5-Land, FAO-56), mm."""
    et0 = ee.ImageCollection(ERA5_DAILY).filterDate(*_season(year)).map(_et0_daily).sum()
    return _chirps_season(year).subtract(et0)


def _drought_index(years) -> dict:
    """SPEI-type index per season: the season's water balance standardised against the
    1991–2020 seasons (z-score), like SPEI-12 read at the end of August.
    Validated against SPEIbase at 11 farm zones: median r = 0.86 (see scripts/source_comparison)."""
    start, end = CLIMATOLOGY
    balances = {y: _water_balance(y) for y in set(years) | set(range(start, end + 1))}
    ref = ee.ImageCollection.fromImages([balances[y] for y in range(start, end + 1)])
    mean, std = ref.mean(), ref.reduce(ee.Reducer.stdDev())
    return {y: balances[y].subtract(mean).divide(std) for y in years}


def build_spei_season(year):
    return _drought_index([year])[year].rename("spei_season")


def build_drought_freq(year):
    seasons = _seasons(year, 20, DATASET_YEARS["water_balance"][1])
    index = _drought_index(seasons)
    return ee.ImageCollection.fromImages([index[y].lt(-1) for y in seasons]).sum().rename("drought_freq")


# ── Terrain ──────────────────────────────────────────────────────────────────

def build_elevation(_y):
    return ee.Image(SRTM).select("elevation").rename("elevation")


def build_slope(_y):
    return ee.Terrain.slope(ee.Image(SRTM).select("elevation")).rename("slope")


def build_hand(_y):
    return ee.Image(MERIT_HYDRO).select("hnd").rename("hand")


# ── Land use & history ───────────────────────────────────────────────────────

def build_land_cover(_y):
    return ee.ImageCollection(WORLDCOVER).first().select("Map").rename("land_cover")


def _worldcereal(product):
    return (
        ee.ImageCollection(WORLDCEREAL)
        .filter(ee.Filter.eq("product", product))
        .select("classification").mosaic()
    )


def build_cropland(_y):
    return _worldcereal("temporarycrops").rename("cropland")       # 0/100 → % when averaged


def _modis_season(year):
    return ee.ImageCollection(MODIS_NDVI).filterDate(*_season(year)).select("NDVI")


def _ndvi_p90(year):
    # 90th percentile of the season's 16-day NDVI: the season's peak without cloud spikes
    return _modis_season(year).reduce(ee.Reducer.percentile([90])).multiply(0.0001)


def build_ndvi_peak(year):
    seasons = _seasons(year, 10, DATASET_YEARS["modis"][1])
    return _mean_of([_ndvi_p90(y) for y in seasons]).rename("ndvi_peak")


def build_ndvi_trend(year):
    imgs = [
        ee.Image.constant(y).toFloat().rename("t").addBands(_ndvi_p90(y).toFloat().rename("ndvi"))
        for y in _seasons(year, 15, DATASET_YEARS["modis"][1])
    ]
    slope = ee.ImageCollection(imgs).reduce(ee.Reducer.sensSlope()).select("slope")
    return slope.multiply(10).rename("ndvi_trend")                # per decade


def build_crop_persistence(year):
    def cropped(y):
        p = _modis_season(y).reduce(ee.Reducer.percentile([5, 95]))
        p5, p95 = p.select("NDVI_p5"), p.select("NDVI_p95")
        # a clear green-up / harvest cycle: seasonal amplitude > 0.2 and peak > 0.35
        return p95.subtract(p5).gt(2000).And(p95.gt(3500))
    imgs = [cropped(y) for y in _seasons(year, 10, DATASET_YEARS["modis"][1])]
    return ee.ImageCollection(imgs).mean().multiply(100).rename("crop_persistence")


SUMMER_NDVI_IRRIGATED = 0.3   # calibrated: Tadla perimeter 40 % of pixels ≥ 70 % of summers, Chaouia rain-fed 1 %


def _summer_green(year):
    """1 where NDVI stays green through the dry summer (July–August) of the season."""
    summer = ee.ImageCollection(MODIS_NDVI).filterDate(f"{year}-07-01", f"{year}-09-01").select("NDVI")
    return summer.median().multiply(0.0001).gt(SUMMER_NDVI_IRRIGATED)


def _irrigation_mask():
    # Built-up, open water and wetlands are excluded. Tree cover is excluded in the
    # dry sub-humid zone and wetter (aridity ≥ 0.5), where natural forests (cedar,
    # cork oak) stay green in summer without irrigation. In arid and semi-arid zones,
    # trees that stay green all summer are irrigated orchards (citrus, olive, palm).
    lc = build_land_cover(None)
    natural_forest = lc.eq(10).And(build_aridity().gte(0.5))
    return lc.neq(50).And(lc.neq(80)).And(lc.neq(90)).And(natural_forest.Not())


def build_irrigation_freq(year):
    seasons = _seasons(year, 10, DATASET_YEARS["modis"][1])
    freq = _mean_of([_summer_green(y) for y in seasons]).multiply(100)
    return freq.updateMask(_irrigation_mask()).rename("irrigation_freq")


def build_irrigation_change(year):
    # Share of irrigated summers in the last 3 seasons minus the 7 before (points of %).
    # A strong drop flags abandonment: dried wells, aquifer decline, restrictions.
    seasons = _seasons(year, 10, DATASET_YEARS["modis"][1])
    recent = _mean_of([_summer_green(y) for y in seasons[-3:]])
    before = _mean_of([_summer_green(y) for y in seasons[:-3]])
    change = recent.subtract(before).multiply(100)
    return change.updateMask(_irrigation_mask()).rename("irrigation_change")


# ── Access & constraints ─────────────────────────────────────────────────────

def build_access(_y):
    return ee.Image(ACCESSIBILITY).select("accessibility").rename("access_city")


def _morocco_bounds():
    return ee.Geometry.Rectangle([-17.5, 20.5, -0.9, 36.1])


def build_urban_pressure(_y):
    # Share of built-up land within ~5 km (2020): high values mean land is likely to be
    # urbanised, expensive and contested. Built surface (m² per 100 m cell) → fraction on a
    # 1 km grid, then a 5 km circular mean.
    built = (
        ee.ImageCollection(GHSL_BUILT).filter(ee.Filter.eq("system:index", "2020"))
        .first().select("built_surface").divide(10000)
    )
    grid = ee.Projection("EPSG:3857").atScale(1000)
    km = built.reduceResolution(ee.Reducer.mean(), maxPixels=256).reproject(grid)
    return (
        km.focalMean(5000, "circle", "meters").reproject(grid)
        .multiply(100).rename("urban_pressure")
    )


def build_protected(_y):
    # UNESCO-MAB biosphere reserves are left out: their transition zones are farmed
    # (e.g. the Arganeraie reserve covers the whole Souss plain).
    fc = (
        ee.FeatureCollection(WDPA).filterBounds(_morocco_bounds())
        .filter(ee.Filter.neq("DESIG_ENG", "UNESCO-MAB Biosphere Reserve"))
    )
    return ee.Image(0).byte().paint(fc, 1).rename("protected")


# ── Future climate (CMIP6, SSP2-4.5, 10-model ensemble, precomputed) ─────────

def _future(band_prefix, name):
    img = ee.Image(FUTURE_CLIMATE_ASSET)
    bands = [f"{band_prefix}_mean", f"{band_prefix}_min", f"{band_prefix}_max"]
    out = img.select(bands, [name, f"{name}_min", f"{name}_max"])
    if band_prefix == "rain":
        out = out.addBands(img.select(["rain_drying"], [f"{name}_drying"]))
    return out


def build_future_temp(_y):
    return _future("temp", "future_temp")


def build_future_rain(_y):
    return _future("rain", "future_rain")


def _detail_future_temp(v):
    lo, hi = v.get("future_temp_min"), v.get("future_temp_max")
    return f"{len(CMIP6_MODELS)} models: {lo:.1f} to {hi:.1f} °C" if lo is not None else ""


def _detail_future_rain(v):
    lo, hi, dry = v.get("future_rain_min"), v.get("future_rain_max"), v.get("future_rain_drying")
    if lo is None:
        return ""
    return f"{int(round(dry))} of {len(CMIP6_MODELS)} models project drying; range {lo:+.0f} to {hi:+.0f} %"


# ── Catalog ──────────────────────────────────────────────────────────────────

CATEGORIES = [
    {"id": "water", "name": "Water", "icon": "💧"},
    {"id": "soil", "name": "Soil", "icon": "🟫"},
    {"id": "climate", "name": "Climate", "icon": "🌡️"},
    {"id": "terrain", "name": "Terrain", "icon": "⛰️"},
    {"id": "landuse", "name": "Land use & history", "icon": "🌾"},
    {"id": "access", "name": "Access & constraints", "icon": "🛣️"},
    {"id": "future", "name": "Future climate", "icon": "🔮"},
]

_self_mask = lambda img: img.selfMask()   # noqa: E731
ERA5_CORR = "ERA5-Land, corrected to the real elevation (lapse rate 6.5 °C/km)"

LAYERS = [
    # ── Water ──
    Layer("rain_mean", "Mean seasonal rainfall", "water", "mm/season",
          "Average rainfall per farming season (Sep–Aug) over the last 20 seasons.",
          "CHIRPS v2 (5 km)", build_rain_mean, 5566, dataset="chirps", window=20, digits=0, slow=True,
          vis={"min": 0, "max": 800, "palette": P_RAIN},
          rating=[(250, "poor", "Too dry for reliable rain-fed crops — irrigation needed"),
                  (400, "fair", "Intermediate rain-fed zone — drought-tolerant crops, supplemental irrigation"),
                  (INF, "good", "Favourable rain-fed zone (bour favorable)")]),
    Layer("rain_dry_freq", "Dry seasons (< 300 mm)", "water", "% of seasons",
          "Share of the last 20 seasons with less than 300 mm, the usual limit for viable rain-fed cereals.",
          "CHIRPS v2", build_rain_dry_freq, 5566, dataset="chirps", window=20, digits=0, slow=True,
          vis={"min": 0, "max": 100, "palette": P_RISK},
          rating=[(20, "good", "Dry seasons are rare"),
                  (50, "fair", "A dry season every 2–5 years — plan for supplemental irrigation"),
                  (INF, "poor", "Most seasons too dry for rain-fed cereals")]),
    Layer("rain_season", "Rainfall this season", "water", "mm",
          "Total rainfall of the selected farming season (Sep–Aug). Monitoring, not a long-term value.",
          "CHIRPS v2", build_rain_season, 5566, dataset="chirps", digits=0,
          vis={"min": 0, "max": 800, "palette": P_RAIN},
          rating=[(250, "poor", "Very dry season"), (400, "fair", "Below favourable rain-fed level"),
                  (INF, "good", "Wet enough for rain-fed crops")]),
    Layer("rain_anomaly", "Rainfall anomaly this season", "water", "σ",
          "Standardised anomaly of the season's rainfall vs the 1991–2020 seasons.",
          "CHIRPS v2", build_rain_anomaly, 5566, dataset="chirps", slow=True,
          vis={"min": -2, "max": 2, "palette": P_DIVERGING},
          rating=[(-1.5, "poor", "Severe drought season"), (-0.5, "fair", "Dry season"),
                  (INF, "good", "Normal or wet season")]),
    Layer("rain_cv", "Rainfall variability", "water", "%",
          "Season-to-season coefficient of variation of rainfall (1991–2020). High = unreliable rain.",
          "CHIRPS v2", build_rain_cv, 5566, period="1991–2020", digits=0, slow=True,
          vis={"min": 15, "max": 60, "palette": P_HEAT},
          rating=[(25, "good", "Reliable rainfall"), (40, "fair", "Variable — plan for dry years"),
                  (INF, "poor", "Erratic — rain-fed farming very risky")]),
    Layer("aridity_index", "Aridity index (P/PET)", "water", "",
          "Rainfall divided by potential evapotranspiration, 1991–2020 (UNEP classes).",
          "TerraClimate (4 km)", build_aridity, 4638, period="1991–2020",
          vis={"min": 0, "max": 0.8, "palette": P_RAIN},
          rating=[(0.05, "poor", "Hyper-arid — farming only with secure irrigation"),
                  (0.2, "poor", "Arid — irrigation essential"),
                  (0.5, "fair", "Semi-arid — drought-tolerant crops / irrigation"),
                  (INF, "good", "Dry sub-humid or wetter")]),
    Layer("water_deficit", "Climatic water deficit", "water", "mm/season",
          "Evaporative demand not met by rain (PET − AET), mean of the last 10 seasons: proxy for irrigation need.",
          "TerraClimate", build_water_deficit, 4638, dataset="terraclimate", window=10, digits=0,
          vis={"min": 200, "max": 1600, "palette": P_HEAT},
          rating=[(500, "good", "Low irrigation requirement"),
                  (1000, "fair", "Moderate irrigation requirement"),
                  (INF, "poor", "Very high irrigation requirement")]),
    Layer("gw_trend", "Groundwater trend", "water", "cm/yr",
          "Trend of groundwater storage since 2003 (GRACE minus FLDAS soil water and snow, annual cycle removed). "
          "One value per ~300 km basin: it describes the aquifer system, not the well on a plot.",
          "GRACE / GRACE-FO mascons + FLDAS", build_gw_trend, 55660, dataset="grace", digits=2, slow=True,
          vis={"min": -2, "max": 1, "palette": ["#b2182b", "#ef8a62", "#fddbc7", "#d1e5f0", "#2166ac"]},
          rating=[(-0.4, "poor", "Groundwater falling fast — aquifer over-exploited, new wells risky"),
                  (-0.1, "fair", "Groundwater declining — check local restrictions"),
                  (INF, "good", "Stable or rising groundwater storage")]),
    Layer("dist_water", "Distance to surface water", "water", "km",
          "Distance to permanent water (lakes, reservoirs, large rivers) since 1984, on a 1 km grid. "
          "Being close does not give a right to use it (law 36-15).",
          "JRC Global Surface Water", build_dist_water, 1000, digits=1, period="1984–2021",
          vis={"min": 0, "max": 50, "palette": ["#08519c", "#6baed6", "#eff3ff", "#fdae6b", "#a63603"]},
          rating=[(5, "good", "Surface water nearby"), (20, "fair", "Moderate distance to surface water"),
                  (INF, "poor", "Far from surface water — groundwater dependent")]),

    # ── Soil ──
    Layer("soil_texture", "Soil texture", "soil", "", "USDA texture class of the topsoil (0–20 cm).",
          "iSDAsoil (30 m)", build_soil_texture, 30,
          classes={
              1: ("Clay", "#a6611a", "fair", "Heavy soil (tirs) — very fertile for cereals, drainage and tillage issues"),
              2: ("Silty clay", "#b8763a", "fair", "Heavy soil — drainage issues"),
              3: ("Sandy clay", "#c98b4f", "fair", "Heavy soil"),
              4: ("Clay loam", "#7b9e3e", "good", "Fertile, good water holding"),
              5: ("Silty clay loam", "#8fae52", "good", "Fertile, good water holding"),
              6: ("Sandy clay loam", "#a3be66", "good", "Balanced"),
              7: ("Loam", "#4d9221", "good", "Ideal agricultural soil"),
              8: ("Silt loam", "#6aa84f", "good", "Fertile, erosion-prone"),
              9: ("Sandy loam", "#c2d97a", "good", "Easy to work, needs regular irrigation"),
              10: ("Silt", "#d9e8a5", "fair", "Crusting and erosion-prone"),
              11: ("Loamy sand", "#f1e3a3", "fair", "Low water and nutrient retention"),
              12: ("Sand", "#fdf0c2", "poor", "Very low retention — drip irrigation & amendments"),
          }),
    Layer("taw", "Available water (root zone)", "soil", "mm",
          "Water plants can use: (field capacity − wilting point) × rooting depth × (1 − stones). "
          "Saxton & Rawls (2006) from sand, clay and organic matter, 0–50 cm; depth = bedrock, capped at 1 m.",
          "iSDAsoil (30 m)", build_taw, 30, digits=0,
          vis={"min": 20, "max": 200, "palette": P_RAIN},
          rating=[(75, "poor", "Low reserve — frequent irrigation, crops suffer quickly between rains"),
                  (150, "fair", "Medium reserve"),
                  (INF, "good", "High reserve — buffers dry spells")]),
    Layer("soil_depth", "Depth to bedrock", "soil", "cm", "Depth to bedrock (200 = 200 cm or deeper).",
          "iSDAsoil (30 m)", build_soil_depth, 30, digits=0,
          vis={"min": 0, "max": 200, "palette": P_SOIL[::-1]},
          rating=[(50, "poor", "Shallow — unsuitable for tree crops"),
                  (100, "fair", "Moderately deep — annual crops fine, trees limited"),
                  (INF, "good", "Deep soil — suits orchards")]),
    Layer("stoniness", "Stoniness", "soil", "%",
          "Coarse fragments in the top 50 cm. Stones hinder tillage, wear machinery and reduce water holding.",
          "iSDAsoil (30 m)", build_stoniness, 30, digits=0,
          vis={"min": 0, "max": 50, "palette": ["#f7f7f7", "#d9d9d9", "#969696", "#525252", "#252525"]},
          rating=[(15, "good", "Few stones"),
                  (40, "fair", "Stony — stone removal (épierrage) needed before planting"),
                  (INF, "poor", "Very stony — high preparation cost, limited mechanisation")]),
    Layer("soil_ph", "Soil pH", "soil", "pH", "Topsoil (0–20 cm) pH in water.",
          "iSDAsoil (30 m)", build_soil_ph, 30, digits=1,
          vis={"min": 5, "max": 9, "palette": ["#d7191c", "#fdae61", "#ffffbf", "#abdda4", "#2b83ba"]},
          rating=[(5.5, "poor", "Strongly acidic"), (6.0, "fair", "Acidic — liming may be needed"),
                  (7.5, "good", "Optimal for most crops"),
                  (8.3, "fair", "Calcareous — watch iron/zinc availability"),
                  (INF, "poor", "Strongly alkaline — sodicity risk")]),
    Layer("soil_oc", "Soil organic carbon", "soil", "g/kg", "Topsoil (0–20 cm) organic carbon.",
          "iSDAsoil (30 m)", build_soil_oc, 30, digits=1,
          vis={"min": 0, "max": 25, "palette": P_SOIL},
          rating=[(5, "poor", "Very low organic matter — poor fertility & structure"),
                  (10, "fair", "Low organic matter — add compost/manure"),
                  (INF, "good", "Good organic matter")]),
    Layer("soil_n", "Total nitrogen", "soil", "g/kg", "Topsoil (0–20 cm) total nitrogen. Supplied by fertiliser every year.",
          "iSDAsoil (30 m)", build_soil_n, 30, digits=2,
          vis={"min": 0, "max": 2, "palette": P_SEQ},
          rating=[(0.5, "poor", "Low — high N fertiliser need"), (1.0, "fair", "Medium"),
                  (INF, "good", "High")]),
    Layer("soil_p", "Extractable phosphorus", "soil", "ppm",
          "Topsoil (0–20 cm) extractable P (Mehlich-3; Moroccan labs use Olsen, values are not comparable).",
          "iSDAsoil (30 m)", build_soil_p, 30, digits=1,
          vis={"min": 0, "max": 50, "palette": P_PURPLE},
          rating=[(10, "poor", "Low — P fertiliser needed"), (25, "fair", "Medium"),
                  (INF, "good", "High")]),
    Layer("soil_k", "Extractable potassium", "soil", "ppm", "Topsoil (0–20 cm) extractable K.",
          "iSDAsoil (30 m)", build_soil_k, 30, digits=0,
          vis={"min": 50, "max": 400, "palette": P_PURPLE},
          rating=[(100, "poor", "Low — K fertiliser needed"), (200, "fair", "Medium"),
                  (INF, "good", "High")]),

    # ── Climate ──
    Layer("late_frost", "Late frost risk", "climate", "% of springs",
          "Share of the last 10 springs with a night below −1 °C between 15 Feb and 15 Apr (kills almond "
          "and stone-fruit blossom). Cold-air pooling in valley floors is not captured.",
          ERA5_CORR, build_late_frost, 90, dataset="era5_daily", window=10, digits=0, slow=True,
          region_scale=5000,
          vis={"min": 0, "max": 100, "palette": P_RISK},
          rating=[(10, "good", "Spring frost rare"),
                  (30, "fair", "Spring frost some years — late-flowering varieties, frost protection"),
                  (INF, "poor", "Frequent spring frost — avoid early-flowering fruit trees")]),
    Layer("frost_days", "Frost days", "climate", "days/season",
          "Days with minimum temperature below 0 °C, mean of the last 10 seasons.",
          ERA5_CORR, build_frost_days, 90, dataset="era5_daily", window=10, digits=0, slow=True,
          region_scale=5000,
          vis={"min": 0, "max": 60, "palette": P_COLD},
          rating=[(5, "good", "Frost-free — suits citrus, avocado, early vegetables"),
                  (20, "fair", "Occasional frost — risk for sensitive crops"),
                  (INF, "poor", "Frequent frost — hardy crops only")]),
    Layer("chill_portions", "Winter chill (safe)", "climate", "CP",
          "Chill portions (Dynamic Model) from 1 Nov to end of Feb, reached in 9 winters out of 10 over the "
          "last 10 winters, from hourly temperatures corrected to the real elevation. Points only.",
          "ERA5-Land hourly + Dynamic Model", None, 11132, dataset="era5_daily", window=10, digits=0,
          point_fn=point_chill,
          rating=[(20, "fair", "Low chill — citrus, olive, date palm, fig; only very low-chill stone fruit"),
                  (45, "good", "Medium chill — almond, apricot, many peach and plum varieties"),
                  (INF, "good", "High chill — also suits apple, cherry and pear")]),
    Layer("heat_days", "Extreme heat days", "climate", "days/season",
          "Days with maximum temperature above 40 °C, mean of the last 10 seasons.",
          ERA5_CORR, build_heat_days, 90, dataset="era5_daily", window=10, digits=0, slow=True,
          region_scale=5000,
          vis={"min": 0, "max": 60, "palette": P_HEAT},
          rating=[(5, "good", "Rare heat stress"), (20, "fair", "Regular heat stress — shading/irrigation"),
                  (INF, "poor", "Severe heat stress")]),
    Layer("gdd", "Growing degree days", "climate", "°C·days",
          "Heat accumulation above 10 °C per season, mean of the last 10 seasons.",
          ERA5_CORR, build_gdd, 90, dataset="era5_daily", window=10, digits=0, slow=True,
          region_scale=5000,
          vis={"min": 500, "max": 5000, "palette": P_HEAT},
          rating=[(1200, "poor", "Too cool for most warm-season crops"),
                  (2000, "fair", "Cool season — cereals, fodder"),
                  (INF, "good", "Long warm season")]),
    Layer("temp_mean", "Mean temperature", "climate", "°C", "Mean 2 m air temperature, last 10 seasons.",
          ERA5_CORR, build_temp_mean, 90, dataset="era5_monthly", window=10, digits=1, region_scale=5000,
          vis={"min": 5, "max": 30, "palette": P_HEAT},
          rating=[(10, "fair", "Cool — short growing season"), (24, "good", "Temperate to warm"),
                  (INF, "fair", "Hot — high crop water demand")]),
    Layer("drought_freq", "Drought seasons", "climate", "seasons / 20",
          "Number of the last 20 seasons whose water balance (rainfall − reference evapotranspiration) "
          "was more than one standard deviation below the 1991–2020 seasons. About 3 in 20 are expected "
          "in a stable climate; more means the area is drying.",
          "CHIRPS + ERA5-Land (FAO-56 Penman-Monteith)", build_drought_freq, 5566, dataset="water_balance",
          window=20, digits=0, slow=True,
          vis={"min": 0, "max": 10, "palette": P_RISK},
          rating=[(4, "good", "Drought frequency normal"),
                  (7, "fair", "More frequent droughts than normal"),
                  (INF, "poor", "Droughts very frequent — water security at risk")]),
    Layer("spei_season", "Drought index this season", "climate", "SPEI",
          "SPEI-type index: the season's rainfall minus reference evapotranspiration, standardised "
          "against the 1991–2020 seasons (z-score).",
          "CHIRPS + ERA5-Land (FAO-56 Penman-Monteith)", build_spei_season, 5566, dataset="water_balance",
          digits=1, slow=True,
          vis={"min": -2.5, "max": 2.5, "palette": P_DIVERGING},
          rating=[(-1.5, "poor", "Severe drought season"), (-1.0, "fair", "Moderate drought season"),
                  (INF, "good", "Normal or wet season")]),
    Layer("solar_radiation", "Solar radiation", "climate", "kWh/m²/yr",
          "Annual global horizontal irradiation, mean of the last 10 seasons (useful for solar pumping).",
          "ERA5-Land", build_solar, 11132, dataset="era5_monthly", window=10, digits=0,
          vis={"min": 1500, "max": 2400, "palette": P_HEAT},
          rating=[(1700, "fair", "Moderate solar resource"),
                  (INF, "good", "Strong solar resource — solar pumping viable")]),
    Layer("wind_speed", "Mean wind speed", "climate", "m/s",
          "Mean 10 m wind speed over the last 10 seasons, from daily mean wind components.",
          "ERA5-Land daily", build_wind, 11132, dataset="era5_daily", window=10, digits=1, slow=True,
          vis={"min": 0, "max": 6, "palette": P_PURPLE},
          rating=[(4, "good", "Calm"), (6, "fair", "Windy — windbreaks advised"),
                  (INF, "poor", "Very windy — crop damage and evaporation")]),

    # ── Terrain ──
    Layer("slope", "Slope", "terrain", "°", "Terrain slope.",
          "SRTM (30 m)", build_slope, 30, digits=1,
          vis={"min": 0, "max": 30, "palette": P_TERRAIN},
          rating=[(5, "good", "Flat — mechanisation easy"),
                  (15, "fair", "Moderate — contour farming, erosion control"),
                  (INF, "poor", "Steep — terraces needed")]),
    Layer("elevation", "Elevation", "terrain", "m", "Height above sea level.",
          "SRTM (30 m)", build_elevation, 30, digits=0,
          vis={"min": 0, "max": 3000, "palette": P_ELEV},
          rating=[(1500, "good", "Lowland to mid-altitude"),
                  (2200, "fair", "High altitude — short season, frost"),
                  (INF, "poor", "Mountain — very limited agriculture")]),
    Layer("hand", "Height above drainage", "terrain", "m",
          "Height above the nearest stream (HAND). Low values = flood and waterlogging exposure, "
          "but also the alluvial plains with the best soils.",
          "MERIT Hydro (90 m)", build_hand, 90, digits=1,
          vis={"min": 0, "max": 50, "palette": ["#08306b", "#4292c6", "#c6dbef", "#fee6ce", "#a63603"]},
          rating=[(2, "poor", "At drainage level — flood/waterlogging risk"),
                  (5, "fair", "Low-lying — check flood history"),
                  (INF, "good", "Well above drainage")]),

    # ── Land use & history ──
    Layer("land_cover", "Land cover", "landuse", "", "ESA WorldCover land cover class (2021).",
          "ESA WorldCover (10 m)", build_land_cover, 10, period="2021",
          classes={
              10: ("Tree cover", "#006400", "fair", "Forest or orchard (olive, citrus…) — check which; forest clearing is restricted"),
              20: ("Shrubland", "#ffbb22", "fair", "Needs clearing and preparation"),
              30: ("Grassland", "#ffff4c", "good", "Convertible rangeland"),
              40: ("Cropland", "#f096ff", "good", "Already farmed"),
              50: ("Built-up", "#fa0000", "poor", "Urbanised"),
              60: ("Bare / sparse", "#b4b4b4", "poor", "Needs water and soil investment"),
              70: ("Snow / ice", "#f0f0f0", "poor", "Not farmable"),
              80: ("Water", "#0064c8", "poor", "Open water"),
              90: ("Wetland", "#0096a0", "poor", "Protected / waterlogged"),
              95: ("Mangroves", "#00cf75", "poor", "Protected ecosystem"),
              100: ("Moss / lichen", "#fae6a0", "fair", "Marginal land"),
          }),
    Layer("irrigation_freq", "Summer irrigation", "landuse", "% of summers",
          f"Share of the last 10 summers where the land stayed green (July–August NDVI > {SUMMER_NDVI_IRRIGATED}). "
          "Summers are dry, so this is evidence of irrigation. Natural forests in sub-humid zones are masked; "
          "evergreen plantations (eucalyptus, cork oak) in drier zones can still show up — check land cover. "
          "Greenhouses are not detected.",
          "MODIS MOD13Q1 (250 m)", build_irrigation_freq, 250, dataset="modis", window=10, digits=0,
          vis={"min": 0, "max": 100, "palette": ["#f7fbff", "#9ecae1", "#4292c6", "#08519c", "#08306b"]},
          rating=[(30, "fair", "No regular summer irrigation — rain-fed or uncultivated"),
                  (70, "fair", "Irrigated some summers — water supply may be unreliable"),
                  (INF, "good", "Irrigated almost every summer — water access proven")]),
    Layer("irrigation_change", "Change in summer irrigation", "landuse", "pts",
          "Share of irrigated summers in the last 3 seasons minus the 7 before (percentage points). "
          "A strong drop often means wells dried up or water was restricted.",
          "MODIS MOD13Q1 (250 m)", build_irrigation_change, 250, dataset="modis", window=10, digits=0,
          vis={"min": -100, "max": 100, "palette": P_DIVERGING},
          rating=[(-50, "poor", "Irrigation largely abandoned recently — check wells and water rights"),
                  (-20, "fair", "Irrigation declining"),
                  (INF, "good", "No loss of irrigation")]),
    Layer("ndvi_peak", "Peak greenness (10 seasons)", "landuse", "NDVI",
          "Seasonal peak NDVI (90th percentile, robust to clouds), mean of the last 10 seasons.",
          "MODIS MOD13Q1 (250 m)", build_ndvi_peak, 250, dataset="modis", window=10, digits=2,
          vis={"min": 0, "max": 0.8, "palette": P_VEG},
          rating=[(0.2, "poor", "Never significantly vegetated"), (0.4, "fair", "Sparse or seasonal vegetation"),
                  (INF, "good", "Consistently productive")]),
    Layer("crop_persistence", "Cropping history", "landuse", "% of seasons",
          "Share of the last 10 seasons showing a clear annual crop cycle (seasonal NDVI amplitude). "
          "Orchards stay green all year and score low; a 250 m pixel mixes several small farms.",
          "MODIS MOD13Q1", build_crop_persistence, 250, dataset="modis", window=10, digits=0, slow=True,
          vis={"min": 0, "max": 100, "palette": P_VEG},
          rating=[(20, "fair", "No annual crop cycle — bare, rangeland or perennial orchard"),
                  (60, "fair", "Intermittent cropping (rain-fed / fallow)"),
                  (INF, "good", "Cropped most seasons — proven farmland")]),
    Layer("ndvi_trend", "Greenness trend", "landuse", "NDVI/decade",
          "Sen's slope of the seasonal peak NDVI over the last 15 seasons.",
          "MODIS MOD13Q1", build_ndvi_trend, 250, dataset="modis", window=15, digits=3, slow=True,
          vis={"min": -0.1, "max": 0.1, "palette": ["#8c510a", "#d8b365", "#f5f5f5", "#5ab4ac", "#01665e"]},
          rating=[(-0.05, "poor", "Degrading — desertification or abandonment"),
                  (-0.01, "fair", "Slight decline"),
                  (INF, "good", "Stable or greening")]),
    Layer("cropland", "Annual cropland", "landuse", "%",
          "Share of area under temporary crops in 2021 (cereals, vegetables…).",
          "ESA WorldCereal (10 m)", build_cropland, 10, digits=0, period="2021",
          display=_self_mask, vis={"min": 0, "max": 100, "palette": ["#f096ff", "#8e44ad"]},
          rating=[(10, "fair", "Little annual cropping"), (50, "good", "Partly cropped"),
                  (INF, "good", "Intensively cropped")]),

    # ── Access & constraints ──
    Layer("protected", "Protected area", "access", "", "Inside a protected area (WDPA): national and natural parks, reserves, Ramsar sites, SIBE. "
          "Biosphere reserves are not counted (farming is allowed in their transition zones); "
          "the state forest estate is not included.",
          "WDPA", build_protected, 100, display=_self_mask,
          classes={
              0: ("Not protected", "#cccccc", "good", "No protected-area restriction"),
              1: ("Protected area", "#2ca25f", "poor", "Agricultural development restricted"),
          }),
    Layer("access_city", "Travel time to city", "access", "min",
          "Travel time to the nearest city of 50,000+ people (2015).",
          "Oxford MAP (1 km)", build_access, 928, digits=0, period="2015",
          vis={"min": 0, "max": 360, "palette": ["#1a9850", "#d9ef8b", "#fee08b", "#d73027", "#67001f"]},
          rating=[(60, "good", "Close to markets and services"), (180, "fair", "Moderately remote"),
                  (INF, "poor", "Remote — high transport costs")]),
    Layer("urban_pressure", "Urban pressure", "access", "% built",
          "Share of land covered by buildings within ~5 km (2020). High values: land likely to be urbanised, "
          "expensive and contested for water.",
          "JRC GHSL built-up surface (100 m)", build_urban_pressure, 1000, digits=1, period="2020",
          vis={"min": 0, "max": 20, "palette": ["#fff5eb", "#fdae6b", "#e6550d", "#7f2704"]},
          # calibrated: farm plains 0–2 %, Berrechid / Bouskoura ≈ 5 %, Aït Melloul 14 %, Casablanca 25 %
          # (GHSL counts roof area only, so even city centres stay well below 100 %)
          rating=[(3, "good", "Rural — little urban pressure"),
                  (8, "fair", "Peri-urban — rising land prices, conversion pressure"),
                  (INF, "poor", "Urban fringe — farmland likely to be converted")]),

    # ── Future climate ──
    Layer("future_temp", "Warming by 2050", "future", "°C",
          "Change in mean temperature, 2041–2060 vs 1995–2014, SSP2-4.5, mean of 10 CMIP6 models "
          "(the note gives the range between models).",
          "NASA GDDP-CMIP6 (25 km)", build_future_temp, 27830, digits=1, period="2041–2060",
          detail=_detail_future_temp,
          vis={"min": 1, "max": 3, "palette": P_HEAT},
          rating=[(1.5, "good", "Limited warming"), (2.2, "fair", "Significant warming"),
                  (INF, "poor", "Strong warming — higher water demand")]),
    Layer("future_rain", "Rainfall change by 2050", "future", "%",
          "Change in precipitation, 2041–2060 vs 1995–2014, SSP2-4.5, mean of 10 CMIP6 models "
          "(the note says how many models agree on drying).",
          "NASA GDDP-CMIP6 (25 km)", build_future_rain, 27830, digits=0, period="2041–2060",
          detail=_detail_future_rain,
          vis={"min": -30, "max": 10, "palette": ["#8c510a", "#d8b365", "#f6e8c3", "#c7eae5", "#01665e"]},
          rating=[(-20, "poor", "Strong drying projected"), (-5, "fair", "Moderate drying projected"),
                  (INF, "good", "Stable rainfall projected")]),
]

LAYERS_BY_ID = {layer.id: layer for layer in LAYERS}


def catalog() -> dict:
    return {
        "categories": [
            {**cat, "layers": [l.metadata() for l in LAYERS if l.category == cat["id"]]}
            for cat in CATEGORIES
        ]
    }


def rate(layer: Layer, value) -> tuple:
    """Returns (level, note) for a value: good | fair | poor | nodata."""
    if value is None:
        return "nodata", "No data at this location"
    if layer.classes:
        cls = layer.classes.get(int(round(value)))
        return (cls[2], cls[3]) if cls else ("nodata", "Unknown class")
    for upper, level, note in layer.rating:
        if value < upper:
            return level, note
    return "nodata", ""
