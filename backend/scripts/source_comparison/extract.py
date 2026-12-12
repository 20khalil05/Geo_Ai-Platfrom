"""Season series (Sep→Aug) at 11 Moroccan farm zones: TerraClimate/SPEIbase vs ERA5-Land candidates.

Usage: python extract.py FIRST_SEASON LAST_SEASON data/rows_FIRST.json
(run 1991–1999, 2000–2008, 2009–2016, 2017–2024 one after another: Earth Engine limits
concurrent aggregations)."""
import ee, json, sys
ee.Initialize(project="optical-genre-493118-h1")

POINTS = {
    "Souss (Taroudant)": (30.38, -9.00), "Haouz (Marrakech)": (31.50, -8.10),
    "Tadla (Beni Mellal)": (32.40, -6.60), "Doukkala": (32.70, -8.60),
    "Chaouia (Settat)": (32.95, -7.50), "Saiss (Meknes)": (33.90, -5.40),
    "Gharb": (34.60, -6.20), "Oriental (Berkane)": (34.85, -2.40),
    "Midelt": (32.68, -4.74), "Draa (Zagora)": (30.33, -5.84), "Tafilalet (Errachidia)": (31.93, -4.42),
}
fc = ee.FeatureCollection([ee.Feature(ee.Geometry.Point([lon, lat]), {"name": n}) for n, (lat, lon) in POINTS.items()])

def svp(t):  # kPa, t in °C (image)
    return t.multiply(17.27).divide(t.add(237.3)).exp().multiply(0.6108)

def et0_daily(img):
    """FAO-56 Penman-Monteith reference ET (mm/day) from ERA5-Land daily aggregates."""
    tmax = img.select("temperature_2m_max").subtract(273.15)
    tmin = img.select("temperature_2m_min").subtract(273.15)
    t = tmax.add(tmin).divide(2)
    es = svp(tmax).add(svp(tmin)).divide(2)
    ea = svp(img.select("dewpoint_temperature_2m").subtract(273.15))
    delta = svp(t).multiply(4098).divide(t.add(237.3).pow(2))
    gamma = img.select("surface_pressure").divide(1000).multiply(0.000665)
    u2 = img.expression("sqrt(u*u+v*v)", {"u": img.select("u_component_of_wind_10m"),
                                          "v": img.select("v_component_of_wind_10m")}).multiply(0.748)
    # net radiation: reference-grass albedo 0.23 on incoming shortwave + ERA5 net longwave (MJ/m²/day)
    rn = img.select("surface_solar_radiation_downwards_sum").multiply(0.77) \
            .add(img.select("surface_net_thermal_radiation_sum")).divide(1e6)
    num = delta.multiply(rn).multiply(0.408).add(
        gamma.multiply(900).divide(t.add(273)).multiply(u2).multiply(es.subtract(ea)))
    den = delta.add(gamma.multiply(u2.multiply(0.34).add(1)))
    return num.divide(den).max(0).rename("pm")

def season(y):
    s, e = f"{y-1}-09-01", f"{y}-09-01"
    tc = ee.ImageCollection("IDAHO_EPSCOR/TERRACLIMATE").filterDate(s, e)
    e5d = ee.ImageCollection("ECMWF/ERA5_LAND/DAILY_AGGR").filterDate(s, e)
    img = (tc.select("pet").sum().multiply(0.1).rename("tc_pet")
        .addBands(tc.select("aet").sum().multiply(0.1).rename("tc_aet"))
        .addBands(tc.select("def").sum().multiply(0.1).rename("tc_def"))
        .addBands(tc.select("pr").sum().rename("tc_pr"))
        .addBands(e5d.select("potential_evaporation_sum").sum().multiply(-1000).rename("e5_pev"))
        .addBands(e5d.select("total_evaporation_sum").sum().multiply(-1000).rename("e5_aet"))
        .addBands(e5d.map(et0_daily).sum().rename("e5_pm"))
        .addBands(ee.ImageCollection("UCSB-CHG/CHIRPS/PENTAD").filterDate(s, e).select("precipitation").sum().rename("chirps"))
        .addBands(ee.ImageCollection("CSIC/SPEI/2_11").filterDate(f"{y}-08-01", f"{y}-09-01").select("SPEI_12_month").first().rename("speibase")))
    return img.reduceRegions(fc, ee.Reducer.first(), scale=1000).map(lambda f: f.set("season", y))

years = list(range(int(sys.argv[1]), int(sys.argv[2]) + 1))
out = ee.FeatureCollection([season(y) for y in years]).flatten().getInfo()
rows = [f["properties"] for f in out["features"]]
json.dump(rows, open(sys.argv[3], "w"))
print(len(rows), "rows")
