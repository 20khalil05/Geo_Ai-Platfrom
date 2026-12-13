# Ardi Invest — GeoAI Morocco

Geospatial resource & investment advisor for Morocco. Satellite indices from
**Google Earth Engine** (groundwater storage anomaly `GWSA`, water surplus, `NDMI`, `NDVI`, …)
are aggregated per region / point and shown on an interactive map, with a
land profile of 43 agronomic layers for any point or region. An AI advisor
is being rebuilt from scratch.

```
morocco-gws/
├── frontend/                 React app (Create React App, Leaflet, D3)
│   ├── public/               static assets & images
│   └── src/
│       ├── components/       LandingPage, Map/MoroccoMap, LandProfile/
│       ├── services/apii.js  API client (talks to http://localhost:8000)
│       └── data/             Morocco regions GeoJSON (also read by the backend)
└── backend/                  FastAPI service
    ├── api.py                HTTP routes (/regions, /tile, /data/*, /layers, /land-profile)
    ├── backend.py            Earth Engine analysis (indices, regions, time series)
    ├── land_layers.py        Land-profile catalog: 43 agronomic layers (compute, colours, thresholds)
    ├── chill.py              Winter chill, Dynamic Model (hourly ERA5-Land, points only)
    ├── land_profile.py       Land-profile extraction (point / region), map tiles, CSV export
    ├── notebooks/            exploration notebook
    ├── scripts/              API test scripts + extract_land_profiles.py (bulk CSV datasets)
    └── requirements.txt
```

## Run

**Backend** (port 8000)
```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
earthengine authenticate        # once
uvicorn api:app --reload --port 8000
```

**Frontend** (port 3000)
```bash
cd frontend
npm install
npm start
```

## Land profile (agronomic data layers)

**Time convention.** Year N is the farming season N-1/N: 1 September → 31 August (the
Moroccan *campagne agricole*). Decision layers are long-term values over the 10 or 20
seasons ending at the selected one (means and frequencies); "this season" layers are for
monitoring. The core indices (GWSA, water surplus = FLDAS rain − ET, NDMI vegetation moisture, NDVI)
follow the same seasons. The app preloads only the season on screen, one request at a time.

Seasons run up to **2025/26**. CHIRPS, ERA5-Land, MODIS and FLDAS cover it; GRACE (GWSA,
groundwater trend) and TerraClimate (water deficit) end in 2024 in Earth Engine, so those
layers fall back to season 2023/24 and say so. TerraClimate was kept on purpose: an ERA5
replacement was compared and rejected (see `backend/scripts/source_comparison/results.txt`).

43 Earth Engine layers in 7 groups:

- **Water:** mean seasonal rainfall and share of dry seasons (< 300 mm) over 20 seasons,
  rainfall and anomaly this season, rainfall variability, aridity, water deficit
  (10 seasons), groundwater trend since 2003 (GRACE − FLDAS, annual cycle removed),
  distance to surface water.
- **Soil:** texture, available water in the root zone (Saxton & Rawls, depth and stones),
  depth to bedrock, stoniness, pH, organic carbon, N, P, K.
- **Climate:** late-frost risk (15 Feb–15 Apr), frost days, winter chill (Dynamic Model,
  chill reached in 9 winters out of 10, points only), extreme heat days, growing degree
  days, mean temperature (all corrected from the ERA5-Land cell to the real elevation),
  drought seasons and drought index this season (SPEI-type: CHIRPS rainfall − ERA5-Land FAO-56
  reference ET, standardised on 1991–2020; validated in `backend/scripts/source_comparison`),
  solar radiation, wind.
- **Terrain:** slope, elevation, height above drainage.
- **Land use & history:** land cover, summer irrigation (share of the last 10 summers
  green in July–August) and its recent change, peak greenness, cropping history,
  greenness trend, annual cropland.
- **Access & constraints:** protected areas (biosphere reserves excluded), travel time to a
  city, urban pressure (GHSL share of built-up land within 5 km).
- **Future climate:** warming and rainfall change by 2041–2060, mean of 10 CMIP6 models with
  their range and model agreement. Precomputed once into an Earth Engine asset by
  `backend/scripts/precompute_future_climate.py` (too slow to compute live).

Add or change a layer in `backend/land_layers.py` only: the API, map menu, legend,
profile panel and exports all follow the catalog.

| Endpoint | Returns |
|---|---|
| `GET /layers` | catalog: categories, layers, legends, rating thresholds |
| `GET /layers/{id}/tile?year=` | map tile URL + the year actually used |
| `GET /land-profile?lat=&lon=&year=` or `?region=&year=` | all variables, rated good / fair / poor |
| `GET /land-profile/export?...&format=csv\|json` | download |

Each seasonal layer is clamped to its dataset's last complete season (e.g. TerraClimate
lags ~1 year); the response says which seasons were used. Winter chill has no map tile
(`/layers/chill_portions/tile` returns 400): it runs hour by hour in Python for a point.

Bulk datasets (one row per place × year, one column per variable):
```bash
cd backend
python scripts/extract_land_profiles.py --regions --years 2018 2024
python scripts/extract_land_profiles.py --points my_points.csv --years 2024   # columns: lat, lon, …
```
Output goes to `backend/data/exports/`.
