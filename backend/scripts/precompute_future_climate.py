"""
Precomputes the 2050 climate-change layers (CMIP6, SSP2-4.5) once and saves them as an
Earth Engine asset, because averaging 10 models × 2 periods × 20 years of DAILY data
(~146,000 images per pixel) is far too slow to do live for every map tile.

Bands (0.25° grid over Morocco):
  temp_mean, temp_min, temp_max    warming 2041–2060 vs 1995–2014 (°C): ensemble mean, lowest, highest model
  rain_mean, rain_min, rain_max    rainfall change (%)
  rain_drying                      number of models projecting less rainfall

Usage (from backend/):   python scripts/precompute_future_climate.py
The export runs on Earth Engine's servers (about 10–30 minutes); follow it at
https://code.earthengine.google.com/tasks or with `earthengine task list`.
"""

import os
import sys

import ee

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import backend      # noqa: E402  (initialises Earth Engine with the project)
import land_layers  # noqa: E402

MODELS = land_layers.CMIP6_MODELS
REGION = ee.Geometry.Rectangle([-17.5, 20.5, -0.9, 36.1])


def period_mean(model, var, scenario, start, end):
    return (
        ee.ImageCollection(land_layers.CMIP6)
        .filter(ee.Filter.eq("model", model))
        .filter(ee.Filter.eq("scenario", scenario))
        .filterDate(f"{start}-01-01", f"{end + 1}-01-01")
        .select(var).mean()
    )


def model_changes(model):
    t_hist = period_mean(model, "tas", "historical", 1995, 2014)
    t_fut = period_mean(model, "tas", "ssp245", 2041, 2060)
    p_hist = period_mean(model, "pr", "historical", 1995, 2014)
    p_fut = period_mean(model, "pr", "ssp245", 2041, 2060)
    return (
        t_fut.subtract(t_hist).rename("temp")
        .addBands(p_fut.subtract(p_hist).divide(p_hist).multiply(100).rename("rain"))
        .toFloat()
    )


def main():
    changes = ee.ImageCollection([model_changes(m) for m in MODELS])
    temp, rain = changes.select("temp"), changes.select("rain")
    image = ee.Image.cat([
        temp.mean().rename("temp_mean"), temp.min().rename("temp_min"), temp.max().rename("temp_max"),
        rain.mean().rename("rain_mean"), rain.min().rename("rain_min"), rain.max().rename("rain_max"),
        rain.map(lambda i: i.lt(0)).sum().rename("rain_drying").toFloat(),
    ]).set({"models": ",".join(MODELS), "scenario": "ssp245",
            "periods": "2041-2060 vs 1995-2014", "source": land_layers.CMIP6})

    asset_id = land_layers.FUTURE_CLIMATE_ASSET
    folder = asset_id.rsplit("/", 1)[0]
    try:
        ee.data.getAsset(folder)
    except ee.EEException:
        ee.data.createAsset({"type": "FOLDER"}, folder)
        print(f"Created folder {folder}")

    task = ee.batch.Export.image.toAsset(
        image=image, description="future_climate_ssp245", assetId=asset_id,
        region=REGION, scale=27830, crs="EPSG:4326", maxPixels=1e9,
    )
    task.start()
    print(f"Export started: {asset_id} (task {task.id}). {len(MODELS)} models: {', '.join(MODELS)}")


if __name__ == "__main__":
    main()
