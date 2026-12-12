"""
Land-profile layer catalog (Google Earth Engine).

Every agronomic variable the platform knows about is declared ONCE here, with:
  - how to compute it in Earth Engine          (build)
  - how to draw it on the map                   (vis / classes / display)
  - how to read it for an agricultural decision (rating thresholds + notes)

`land_profile.py` uses this catalog to extract values (point / region / CSV)
and to serve map tiles, and `/layers` sends the metadata to the frontend so
menus and legends are generated from the same source of truth.

Thresholds are general agronomic rules of thumb for Moroccan conditions. They
describe a single factor, they are not an investment verdict on their own.
"""

import datetime
from dataclasses import dataclass, field
from typing import Callable, Optional

import ee

# ── Dataset IDs ──────────────────────────────────────────────────────────────
CHIRPS = "UCSB-CHG/CHIRPS/PENTAD"            # v2 ends Dec 2026 → move to UCSB-CHC/CHIRPS/V3/PENTAD
TERRACLIMATE = "IDAHO_EPSCOR/TERRACLIMATE"
ERA5_MONTHLY = "ECMWF/ERA5_LAND/MONTHLY_AGGR"
ERA5_DAILY = "ECMWF/ERA5_LAND/DAILY_AGGR"
ERA5_HOURLY = "ECMWF/ERA5_LAND/HOURLY"
MODIS_NDVI = "MODIS/061/MOD13Q1"
ISDA = "ISDASOIL/Africa/v1/"
OLM_WATER_33KPA = "OpenLandMap/SOL/SOL_WATERCONTENT-33KPA_USDA-4B1C_M/v01"
SRTM = "USGS/SRTMGL1_003"
MERIT_HYDRO = "MERIT/Hydro/v1_0_1"
JRC_WATER = "JRC/GSW1_4/GlobalSurfaceWater"
WORLDCOVER = "ESA/WorldCover/v200"
WORLDCEREAL = "ESA/WorldCereal/2021/MODELS/v100"
ACCESSIBILITY = "Oxford/MAP/accessibility_to_cities_2015_v1_0"   # deprecated but available
WORLDPOP = "WorldPop/GP/100m/pop"                                # deprecated, data to 2020
WDPA = "WCMC/WDPA/current/polygons"
CMIP6 = "NASA/GDDP-CMIP6"

CMIP6_MODELS = ["ACCESS-CM2", "MPI-ESM1-2-HR", "MRI-ESM2-0"]
CLIMATOLOGY = (1991, 2020)   # WMO standard normal period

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

INF = float("inf")


@dataclass
class Layer:
    id: str
    name: str
    category: str
    unit: str
    description: str
    source: str
    build: Callable[[int], ee.Image]
    native_scale: float                       # metres; sampling scale
    vis: Optional[dict] = None                # {"min","max","palette"} for continuous layers
    classes: Optional[dict] = None            # {value: (label, color, level, note)} for categorical
    rating: list = field(default_factory=list)  # ascending [(upper_bound, level, note)]
    dataset: Optional[str] = None             # key in DATASET_YEARS → layer varies with the year
    reducer: str = "mean"                     # mean | sum
    sum_radius: int = 0                       # for reducer="sum" at a point (metres)
    display: Optional[Callable[[ee.Image], ee.Image]] = None  # map-only transform (e.g. selfMask)
    digits: int = 2
    period: str = ""                          # human-readable time span of the value
    slow: bool = False                        # heavy computation: tiles render slowly

    @property
    def temporal(self) -> bool:
        return self.dataset is not None

    def metadata(self) -> dict:
        meta = {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "unit": self.unit,
            "description": self.description,
            "source": self.source,
            "temporal": self.temporal,
            "period": self.period,
            "slow": self.slow,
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


# ── Year availability ────────────────────────────────────────────────────────
# Datasets publish with different delays (TerraClimate ≈ 1–2 years, ERA5 ≈ weeks).
# For each one we ask Earth Engine once for its last complete calendar year.
DATASET_YEARS = {
    # key: (collection id, first full year)
    "chirps": (CHIRPS, 1981),
    "terraclimate": (TERRACLIMATE, 1958),
    "era5_monthly": (ERA5_MONTHLY, 1951),
    "era5_daily": (ERA5_DAILY, 1951),
    "modis": (MODIS_NDVI, 2001),
}
_last_year_cache: dict = {}


def last_full_year(key: str) -> int:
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
        # a year is complete only if the last image is in December
        year = last.year if last.month == 12 else last.year - 1
        if not (DATASET_YEARS[key][1] <= year <= this_year):
            raise ValueError(f"implausible last year {year}")
    except Exception as e:
        print(f"⚠️  Could not read latest date of {collection_id}: {e}")
        year = this_year - 2
    _last_year_cache[key] = year
    return year


def clamp_year(layer: Layer, year: int) -> Optional[int]:
    """Returns the year actually used for this layer (None for static layers)."""
    if not layer.temporal:
        return None
    first = DATASET_YEARS[layer.dataset][1]
    if layer.id == "chill_hours":
        first += 1   # winter season needs the previous November
    return max(first, min(int(year), last_full_year(layer.dataset)))


def _span(year: int):
    return f"{year}-01-01", f"{year + 1}-01-01"


# ── Water ────────────────────────────────────────────────────────────────────

def _chirps_annual(year) -> ee.Image:
    return (
        ee.ImageCollection(CHIRPS)
        .filter(ee.Filter.eq("year", year))
        .select("precipitation")
        .sum()
    )


def _chirps_climatology():
    start, end = CLIMATOLOGY
    years = ee.List.sequence(start, end)
    stack = ee.ImageCollection.fromImages(years.map(lambda y: _chirps_annual(y)))
    mean = stack.mean()
    std = stack.reduce(ee.Reducer.stdDev())
    return mean, std


def build_rain_annual(year):
    return _chirps_annual(year).rename("rain_annual")


def build_rain_anomaly(year):
    mean, std = _chirps_climatology()
    return _chirps_annual(year).subtract(mean).divide(std).rename("rain_anomaly")


def build_rain_cv(_year):
    mean, std = _chirps_climatology()
    return std.divide(mean).multiply(100).rename("rain_cv")


def build_aridity(_year):
    start, end = CLIMATOLOGY
    col = ee.ImageCollection(TERRACLIMATE).filterDate(f"{start}-01-01", f"{end + 1}-01-01")
    pr = col.select("pr").sum()
    pet = col.select("pet").sum().multiply(0.1)
    return pr.divide(pet).rename("aridity_index")


def build_water_deficit(year):
    return (
        ee.ImageCollection(TERRACLIMATE).filterDate(*_span(year))
        .select("def").sum().multiply(0.1).rename("water_deficit")
    )


def build_soil_moisture(year):
    return (
        ee.ImageCollection(ERA5_MONTHLY).filterDate(*_span(year))
        .select("volumetric_soil_water_layer_2").mean().rename("soil_moisture")
    )


def build_dist_water(_year):
    # Water present ≥ 50 % of the time since 1984, read on a fixed 1 km grid so the
    # value does not change with map zoom (lakes, reservoirs and large rivers;
    # streams narrower than ~1 km mostly disappear at this resolution).
    proj = ee.Projection("EPSG:3857").atScale(1000)
    water = ee.Image(JRC_WATER).select("occurrence").unmask(0).gte(50)
    dist_px = water.fastDistanceTransform(150, "pixels", "squared_euclidean").sqrt()
    return dist_px.reproject(proj).rename("dist_water")   # 1 px = 1 km


# ── Soil (iSDAsoil 30 m, top 0–20 cm) ────────────────────────────────────────

def _isda(name, band="mean_0_20"):
    return ee.Image(ISDA + name).select(band)


def build_soil_ph(_y):
    return _isda("ph").divide(10).rename("soil_ph")


def build_soil_oc(_y):
    return _isda("carbon_organic").divide(10).exp().subtract(1).rename("soil_oc")


def build_soil_n(_y):
    return _isda("nitrogen_total").divide(100).exp().subtract(1).rename("soil_n")


def build_soil_p(_y):
    return _isda("phosphorus_extractable").divide(10).exp().subtract(1).rename("soil_p")


def build_soil_k(_y):
    return _isda("potassium_extractable").divide(10).exp().subtract(1).rename("soil_k")


def build_soil_texture(_y):
    return _isda("texture_class", "texture_0_20").rename("soil_texture")


def build_soil_depth(_y):
    return _isda("bedrock_depth", "mean_0_200").rename("soil_depth")


def build_soil_water(_y):
    # volumetric water content at field capacity (33 kPa), mean of 0–30 cm
    return (
        ee.Image(OLM_WATER_33KPA).select(["b0", "b10", "b30"])
        .reduce(ee.Reducer.mean()).rename("soil_water")
    )


# ── Climate ──────────────────────────────────────────────────────────────────

def _era5_daily(year):
    return ee.ImageCollection(ERA5_DAILY).filterDate(*_span(year))


def build_temp_mean(year):
    return (
        ee.ImageCollection(ERA5_MONTHLY).filterDate(*_span(year))
        .select("temperature_2m").mean().subtract(273.15).rename("temp_mean")
    )


def build_frost_days(year):
    return (
        _era5_daily(year).select("temperature_2m_min")
        .map(lambda img: img.lt(273.15)).sum().rename("frost_days")
    )


def build_heat_days(year):
    return (
        _era5_daily(year).select("temperature_2m_max")
        .map(lambda img: img.gt(313.15)).sum().rename("heat_days")
    )


def build_gdd(year):
    def daily_gdd(img):
        tmean = img.select("temperature_2m_max").add(img.select("temperature_2m_min")).divide(2)
        return tmean.subtract(283.15).max(0)          # base 10 °C
    return _era5_daily(year).map(daily_gdd).sum().rename("gdd")


def build_chill_hours(year):
    # Hours between 0 and 7.2 °C over the winter ending in `year` (1 Nov → 28/29 Feb)
    return (
        ee.ImageCollection(ERA5_HOURLY)
        .filterDate(f"{year - 1}-11-01", f"{year}-03-01")
        .select("temperature_2m")
        .map(lambda img: img.gt(273.15).And(img.lt(280.35)))
        .sum().rename("chill_hours")
    )


def build_solar(year):
    return (
        ee.ImageCollection(ERA5_MONTHLY).filterDate(*_span(year))
        .select("surface_solar_radiation_downwards_sum").sum()
        .divide(3.6e6).rename("solar_radiation")       # J/m² → kWh/m²
    )


def build_wind(year):
    def speed(img):
        return img.expression("sqrt(u*u + v*v)", {
            "u": img.select("u_component_of_wind_10m"),
            "v": img.select("v_component_of_wind_10m"),
        })
    return ee.ImageCollection(ERA5_MONTHLY).filterDate(*_span(year)).map(speed).mean().rename("wind_speed")


def build_pdsi(year):
    return (
        ee.ImageCollection(TERRACLIMATE).filterDate(*_span(year))
        .select("pdsi").mean().multiply(0.01).rename("pdsi")
    )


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


def build_irrigated(_y):
    return _worldcereal("irrigation").rename("irrigated")


def _modis_year(year):
    return ee.ImageCollection(MODIS_NDVI).filterDate(*_span(year)).select("NDVI")


def build_ndvi_peak(year):
    imgs = [_modis_year(y).max().multiply(0.0001) for y in range(year - 9, year + 1)]
    return ee.ImageCollection(imgs).mean().rename("ndvi_peak")


def build_ndvi_trend(year):
    imgs = [
        ee.Image.constant(y).toFloat().rename("t")
        .addBands(_modis_year(y).max().multiply(0.0001).rename("ndvi"))
        for y in range(max(2001, year - 14), year + 1)
    ]
    slope = ee.ImageCollection(imgs).reduce(ee.Reducer.sensSlope()).select("slope")
    return slope.multiply(10).rename("ndvi_trend")                # per decade


def build_crop_persistence(year):
    def cropped(y):
        p = _modis_year(y).reduce(ee.Reducer.percentile([5, 95]))
        p5, p95 = p.select("NDVI_p5"), p.select("NDVI_p95")
        # a clear green-up / harvest cycle: seasonal amplitude > 0.2 and peak > 0.35
        return p95.subtract(p5).gt(2000).And(p95.gt(3500))
    imgs = [cropped(y) for y in range(year - 9, year + 1)]
    return ee.ImageCollection(imgs).mean().multiply(100).rename("crop_persistence")


# ── Access & constraints ─────────────────────────────────────────────────────

def build_access(_y):
    return ee.Image(ACCESSIBILITY).select("accessibility").rename("access_city")


def _morocco_bounds():
    return ee.Geometry.Rectangle([-17.5, 20.5, -0.9, 36.1])


def build_population(year):
    y = max(2000, min(int(year), 2020))
    return (
        ee.ImageCollection(WORLDPOP)
        .filterBounds(_morocco_bounds())
        .filter(ee.Filter.eq("year", y))
        .select("population").mosaic().rename("population")
    )


def build_protected(_y):
    fc = ee.FeatureCollection(WDPA).filterBounds(_morocco_bounds())
    return ee.Image(0).byte().paint(fc, 1).rename("protected")


# ── Future climate (CMIP6, SSP2-4.5, 3-model ensemble) ───────────────────────

def _cmip_mean(var, scenario, start, end):
    return (
        ee.ImageCollection(CMIP6)
        .filter(ee.Filter.inList("model", CMIP6_MODELS))
        .filter(ee.Filter.eq("scenario", scenario))
        .filterDate(f"{start}-01-01", f"{end + 1}-01-01")
        .select(var).mean()
    )


def build_future_temp(_y):
    hist = _cmip_mean("tas", "historical", 1995, 2014)
    fut = _cmip_mean("tas", "ssp245", 2041, 2060)
    return fut.subtract(hist).rename("future_temp")


def build_future_rain(_y):
    hist = _cmip_mean("pr", "historical", 1995, 2014)
    fut = _cmip_mean("pr", "ssp245", 2041, 2060)
    return fut.subtract(hist).divide(hist).multiply(100).rename("future_rain")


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

LAYERS = [
    # ── Water ──
    Layer("rain_annual", "Annual rainfall", "water", "mm/yr",
          "Total precipitation of the selected year.", "CHIRPS v2 (5 km)",
          build_rain_annual, 5566, dataset="chirps", digits=0,
          vis={"min": 0, "max": 800, "palette": P_RAIN},
          rating=[(200, "poor", "Below rain-fed threshold — full irrigation needed"),
                  (350, "fair", "Rain-fed cereals risky — supplemental irrigation advised"),
                  (INF, "good", "Sufficient for rain-fed cereals and olives")]),
    Layer("rain_anomaly", "Rainfall anomaly", "water", "σ",
          "Standardised anomaly of the year's rainfall vs the 1991–2020 normal (SPI-like).",
          "CHIRPS v2", build_rain_anomaly, 5566, dataset="chirps", slow=True,
          vis={"min": -2, "max": 2, "palette": P_DIVERGING},
          rating=[(-1.5, "poor", "Severe drought year"), (-0.5, "fair", "Dry year"),
                  (INF, "good", "Normal or wet year")]),
    Layer("rain_cv", "Rainfall variability", "water", "%",
          "Year-to-year coefficient of variation of rainfall (1991–2020). High = unreliable rain.",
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
    Layer("water_deficit", "Climatic water deficit", "water", "mm/yr",
          "Evaporative demand not met by rain (PET − AET): proxy for irrigation requirement.",
          "TerraClimate", build_water_deficit, 4638, dataset="terraclimate", digits=0,
          vis={"min": 200, "max": 1600, "palette": P_HEAT},
          rating=[(500, "good", "Low irrigation requirement"),
                  (1000, "fair", "Moderate irrigation requirement"),
                  (INF, "poor", "Very high irrigation requirement")]),
    Layer("soil_moisture", "Root-zone soil moisture", "water", "m³/m³",
          "Mean volumetric soil water, 7–28 cm, for the year.", "ERA5-Land (9 km)",
          build_soil_moisture, 11132, dataset="era5_monthly", digits=3,
          vis={"min": 0.05, "max": 0.35, "palette": P_RAIN},
          rating=[(0.10, "poor", "Very dry soils"), (0.20, "fair", "Moderately moist"),
                  (INF, "good", "Moist soils")]),
    Layer("dist_water", "Distance to surface water", "water", "km",
          "Distance to permanent water (lakes, reservoirs, large rivers) since 1984, on a 1 km grid.",
          "JRC Global Surface Water", build_dist_water, 1000, digits=1, period="1984–2021",
          vis={"min": 0, "max": 50, "palette": ["#08519c", "#6baed6", "#eff3ff", "#fdae6b", "#a63603"]},
          rating=[(5, "good", "Surface water nearby"), (20, "fair", "Moderate distance to surface water"),
                  (INF, "poor", "Far from surface water — groundwater dependent")]),

    # ── Soil ──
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
    Layer("soil_n", "Total nitrogen", "soil", "g/kg", "Topsoil (0–20 cm) total nitrogen.",
          "iSDAsoil (30 m)", build_soil_n, 30, digits=2,
          vis={"min": 0, "max": 2, "palette": P_SEQ},
          rating=[(0.5, "poor", "Low — high N fertiliser need"), (1.0, "fair", "Medium"),
                  (INF, "good", "High")]),
    Layer("soil_p", "Extractable phosphorus", "soil", "ppm", "Topsoil (0–20 cm) extractable P.",
          "iSDAsoil (30 m)", build_soil_p, 30, digits=1,
          vis={"min": 0, "max": 50, "palette": P_PURPLE},
          rating=[(10, "poor", "Low — P fertiliser needed"), (25, "fair", "Medium"),
                  (INF, "good", "High")]),
    Layer("soil_k", "Extractable potassium", "soil", "ppm", "Topsoil (0–20 cm) extractable K.",
          "iSDAsoil (30 m)", build_soil_k, 30, digits=0,
          vis={"min": 50, "max": 400, "palette": P_PURPLE},
          rating=[(100, "poor", "Low — K fertiliser needed"), (200, "fair", "Medium"),
                  (INF, "good", "High")]),
    Layer("soil_texture", "Soil texture", "soil", "", "USDA texture class of the topsoil (0–20 cm).",
          "iSDAsoil (30 m)", build_soil_texture, 30,
          classes={
              1: ("Clay", "#a6611a", "fair", "Heavy soil — drainage and tillage issues"),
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
    Layer("soil_water", "Water holding (field capacity)", "soil", "vol %",
          "Volumetric water content at field capacity (33 kPa), 0–30 cm.",
          "OpenLandMap (250 m)", build_soil_water, 250, digits=1,
          vis={"min": 5, "max": 45, "palette": P_RAIN},
          rating=[(15, "poor", "Low retention — frequent irrigation"), (25, "fair", "Medium retention"),
                  (INF, "good", "High retention")]),
    Layer("soil_depth", "Depth to bedrock", "soil", "cm", "Depth to bedrock (200 = 200 cm or deeper).",
          "iSDAsoil (30 m)", build_soil_depth, 30, digits=0,
          vis={"min": 0, "max": 200, "palette": P_SOIL[::-1]},
          rating=[(50, "poor", "Shallow — unsuitable for tree crops"),
                  (100, "fair", "Moderately deep — annual crops fine, trees limited"),
                  (INF, "good", "Deep soil — suits orchards")]),

    # ── Climate ──
    Layer("temp_mean", "Mean temperature", "climate", "°C", "Mean 2 m air temperature of the year.",
          "ERA5-Land (9 km)", build_temp_mean, 11132, dataset="era5_monthly", digits=1,
          vis={"min": 5, "max": 30, "palette": P_HEAT},
          rating=[(10, "fair", "Cool — short growing season"), (24, "good", "Temperate to warm"),
                  (INF, "fair", "Hot — high crop water demand")]),
    Layer("frost_days", "Frost days", "climate", "days/yr", "Days with minimum temperature below 0 °C.",
          "ERA5-Land daily", build_frost_days, 11132, dataset="era5_daily", digits=0,
          vis={"min": 0, "max": 60, "palette": P_COLD},
          rating=[(5, "good", "Frost-free — suits citrus, avocado, early vegetables"),
                  (20, "fair", "Occasional frost — risk for sensitive crops"),
                  (INF, "poor", "Frequent frost — hardy crops only")]),
    Layer("heat_days", "Extreme heat days", "climate", "days/yr", "Days with maximum temperature above 40 °C.",
          "ERA5-Land daily", build_heat_days, 11132, dataset="era5_daily", digits=0,
          vis={"min": 0, "max": 60, "palette": P_HEAT},
          rating=[(5, "good", "Rare heat stress"), (20, "fair", "Regular heat stress — shading/irrigation"),
                  (INF, "poor", "Severe heat stress")]),
    Layer("gdd", "Growing degree days", "climate", "°C·days", "Heat accumulation above 10 °C over the year.",
          "ERA5-Land daily", build_gdd, 11132, dataset="era5_daily", digits=0,
          vis={"min": 500, "max": 5000, "palette": P_HEAT},
          rating=[(1200, "poor", "Too cool for most warm-season crops"),
                  (2000, "fair", "Cool season — cereals, fodder"),
                  (INF, "good", "Long warm season")]),
    Layer("chill_hours", "Winter chill hours", "climate", "hours",
          "Hours between 0 and 7.2 °C from 1 Nov to end of Feb (winter ending in the selected year).",
          "ERA5-Land hourly", build_chill_hours, 11132, dataset="era5_daily", digits=0, slow=True,
          vis={"min": 0, "max": 1500, "palette": P_COLD},
          rating=[(300, "fair", "Low chill — citrus, olive, date palm; not apples/cherries"),
                  (800, "good", "Medium chill — almond, low-chill peach, plum"),
                  (INF, "good", "High chill — apple, cherry, pear")]),
    Layer("solar_radiation", "Solar radiation", "climate", "kWh/m²/yr",
          "Annual global horizontal irradiation (useful for solar pumping).",
          "ERA5-Land", build_solar, 11132, dataset="era5_monthly", digits=0,
          vis={"min": 1500, "max": 2400, "palette": P_HEAT},
          rating=[(1700, "fair", "Moderate solar resource"),
                  (INF, "good", "Strong solar resource — solar pumping viable")]),
    Layer("wind_speed", "Mean wind speed", "climate", "m/s",
          "Mean 10 m wind speed (from monthly mean components, slightly underestimates).",
          "ERA5-Land", build_wind, 11132, dataset="era5_monthly", digits=1,
          vis={"min": 0, "max": 6, "palette": P_PURPLE},
          rating=[(4, "good", "Calm"), (6, "fair", "Windy — windbreaks advised"),
                  (INF, "poor", "Very windy — crop damage and evaporation")]),
    Layer("pdsi", "Drought index (PDSI)", "climate", "",
          "Palmer Drought Severity Index, mean of the year.", "TerraClimate",
          build_pdsi, 4638, dataset="terraclimate", digits=1,
          vis={"min": -5, "max": 5, "palette": P_DIVERGING},
          rating=[(-3, "poor", "Severe drought"), (-1, "fair", "Mild to moderate drought"),
                  (INF, "good", "Normal or wet")]),

    # ── Terrain ──
    Layer("elevation", "Elevation", "terrain", "m", "Height above sea level.",
          "SRTM (30 m)", build_elevation, 30, digits=0,
          vis={"min": 0, "max": 3000, "palette": P_ELEV},
          rating=[(1500, "good", "Lowland to mid-altitude"),
                  (2200, "fair", "High altitude — short season, frost"),
                  (INF, "poor", "Mountain — very limited agriculture")]),
    Layer("slope", "Slope", "terrain", "°", "Terrain slope.",
          "SRTM (30 m)", build_slope, 30, digits=1,
          vis={"min": 0, "max": 30, "palette": P_TERRAIN},
          rating=[(5, "good", "Flat — mechanisation easy"),
                  (15, "fair", "Moderate — contour farming, erosion control"),
                  (INF, "poor", "Steep — terraces needed")]),
    Layer("hand", "Height above drainage", "terrain", "m",
          "Height above the nearest stream (HAND). Low values = flood and waterlogging exposure.",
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
    Layer("cropland", "Annual cropland", "landuse", "%",
          "Share of area under temporary crops in 2021 (cereals, vegetables…).",
          "ESA WorldCereal (10 m)", build_cropland, 10, digits=0, period="2021",
          display=_self_mask, vis={"min": 0, "max": 100, "palette": ["#f096ff", "#8e44ad"]},
          rating=[(10, "fair", "Little annual cropping"), (50, "good", "Partly cropped"),
                  (INF, "good", "Intensively cropped")]),
    Layer("irrigated", "Irrigated cropland", "landuse", "%",
          "Share of area actively irrigated in 2021 (not mapped in every agro-ecological zone).",
          "ESA WorldCereal (10 m)", build_irrigated, 10, digits=0, period="2021",
          display=_self_mask, vis={"min": 0, "max": 100, "palette": ["#41b6c4", "#081d58"]},
          rating=[(10, "fair", "No irrigation detected"), (INF, "good", "Irrigation in use — water access proven")]),
    Layer("ndvi_peak", "Peak greenness (10 yrs)", "landuse", "NDVI",
          "Average yearly maximum NDVI over the 10 years up to the selected year.",
          "MODIS MOD13Q1 (250 m)", build_ndvi_peak, 250, dataset="modis", digits=2,
          vis={"min": 0, "max": 0.8, "palette": P_VEG},
          rating=[(0.2, "poor", "Never significantly vegetated"), (0.4, "fair", "Sparse or seasonal vegetation"),
                  (INF, "good", "Consistently productive")]),
    Layer("ndvi_trend", "Greenness trend", "landuse", "NDVI/decade",
          "Sen's slope of yearly maximum NDVI over the 15 years up to the selected year.",
          "MODIS MOD13Q1", build_ndvi_trend, 250, dataset="modis", digits=3, slow=True,
          vis={"min": -0.1, "max": 0.1, "palette": ["#8c510a", "#d8b365", "#f5f5f5", "#5ab4ac", "#01665e"]},
          rating=[(-0.05, "poor", "Degrading — desertification or abandonment"),
                  (-0.01, "fair", "Slight decline"),
                  (INF, "good", "Stable or greening")]),
    Layer("crop_persistence", "Cropping history", "landuse", "% of years",
          "Share of the last 10 years showing a clear annual crop cycle (seasonal NDVI amplitude). Orchards stay green all year and score low.",
          "MODIS MOD13Q1", build_crop_persistence, 250, dataset="modis", digits=0, slow=True,
          vis={"min": 0, "max": 100, "palette": P_VEG},
          rating=[(20, "fair", "No annual crop cycle — bare, rangeland or perennial orchard"),
                  (60, "fair", "Intermittent cropping (rain-fed / fallow)"),
                  (INF, "good", "Cropped most years — proven farmland")]),

    # ── Access & constraints ──
    Layer("access_city", "Travel time to city", "access", "min",
          "Travel time to the nearest city of 50,000+ people (2015).",
          "Oxford MAP (1 km)", build_access, 928, digits=0, period="2015",
          vis={"min": 0, "max": 360, "palette": ["#1a9850", "#d9ef8b", "#fee08b", "#d73027", "#67001f"]},
          rating=[(60, "good", "Close to markets and services"), (180, "fair", "Moderately remote"),
                  (INF, "poor", "Remote — high transport costs")]),
    Layer("population", "Population (10 km radius)", "access", "people",
          "People living within 10 km (map: people per 100 m cell). Proxy for labour availability.",
          "WorldPop (100 m)", build_population, 100, dataset=None, digits=0, period="2020",
          reducer="sum", sum_radius=10000,
          vis={"min": 0, "max": 20, "palette": ["#fff5eb", "#fdae6b", "#e6550d", "#7f2704"]},
          display=lambda img: img.updateMask(img.gt(0.5)),
          rating=[(2000, "poor", "Labour scarce"), (20000, "fair", "Rural labour pool"),
                  (INF, "good", "Good labour availability")]),
    Layer("protected", "Protected area", "access", "", "Inside a protected area (WDPA).",
          "WDPA", build_protected, 100, display=_self_mask,
          classes={
              0: ("Not protected", "#cccccc", "good", "No protected-area restriction"),
              1: ("Protected area", "#2ca25f", "poor", "Agricultural development restricted"),
          }),

    # ── Future climate ──
    Layer("future_temp", "Warming by 2050", "future", "°C",
          "Change in mean temperature, 2041–2060 vs 1995–2014, SSP2-4.5, 3-model mean.",
          "NASA GDDP-CMIP6 (25 km)", build_future_temp, 27830, digits=1, period="2041–2060", slow=True,
          vis={"min": 1, "max": 3, "palette": P_HEAT},
          rating=[(1.5, "good", "Limited warming"), (2.2, "fair", "Significant warming"),
                  (INF, "poor", "Strong warming — higher water demand")]),
    Layer("future_rain", "Rainfall change by 2050", "future", "%",
          "Change in precipitation, 2041–2060 vs 1995–2014, SSP2-4.5, 3-model mean.",
          "NASA GDDP-CMIP6 (25 km)", build_future_rain, 27830, digits=0, period="2041–2060", slow=True,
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
