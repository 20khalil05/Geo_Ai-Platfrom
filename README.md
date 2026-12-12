# Ardi Invest — GeoAI Morocco

Geospatial resource & investment advisor for Morocco. Satellite indices from
**Google Earth Engine** (groundwater storage anomaly `GWSA`, `NDWI`, `NDVI`, …)
are aggregated per region / point and shown on an interactive map, with an AI
chat advisor (Gemini, with a rule-based fallback) that turns the data into
investment guidance (agriculture, solar/wind, tourism…). Includes an admin
dashboard with chat statistics.

```
morocco-gws/
├── frontend/                 React app (Create React App, Leaflet, D3)
│   ├── public/               static assets & images
│   └── src/
│       ├── components/       LandingPage, RoleSelection, AdminDashboard, Map/MoroccoMap
│       ├── services/apii.js  API client (talks to http://localhost:8000)
│       └── data/             Morocco regions GeoJSON (also read by the backend)
└── backend/                  FastAPI service
    ├── api.py                HTTP routes (/regions, /tile, /data/*, /layers, /land-profile, /chat, /admin/*)
    ├── backend.py            Earth Engine analysis (indices, regions, time series)
    ├── land_layers.py        Land-profile catalog: 37 agronomic layers (compute, colours, thresholds)
    ├── land_profile.py       Land-profile extraction (point / region), map tiles, CSV export
    ├── chat_advisor.py       AI investment advisor (Gemini + fallback)
    ├── notebooks/            exploration notebook
    ├── scripts/              API test scripts + extract_land_profiles.py (bulk CSV datasets)
    ├── requirements.txt
    └── .env.example          GEMINI_API_KEY
```

## Run

**Backend** (port 8000)
```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # add your GEMINI_API_KEY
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

37 Earth Engine layers in 7 groups: **water** (rainfall, anomaly, variability, aridity,
water deficit, soil moisture, distance to water), **soil** (pH, organic carbon, N, P, K,
texture, water holding, depth), **climate** (temperature, frost, heat, growing degree
days, chill hours, solar, wind, drought), **terrain** (elevation, slope, height above
drainage), **land use & history** (land cover, cropland, irrigation, 10-year greenness,
trend, cropping history), **access** (travel time, population, protected areas) and
**future climate** (CMIP6 2041–2060).

Add or change a layer in `backend/land_layers.py` only: the API, map menu, legend,
profile panel and exports all follow the catalog.

| Endpoint | Returns |
|---|---|
| `GET /layers` | catalog: categories, layers, legends, rating thresholds |
| `GET /layers/{id}/tile?year=` | map tile URL + the year actually used |
| `GET /land-profile?lat=&lon=&year=` or `?region=&year=` | all variables, rated good / fair / poor |
| `GET /land-profile/export?...&format=csv\|json` | download |

Each yearly layer is clamped to its dataset's last complete year (e.g. TerraClimate
lags ~1 year); the response says which year was used.

Bulk datasets (one row per place × year, one column per variable):
```bash
cd backend
python scripts/extract_land_profiles.py --regions --years 2018 2024
python scripts/extract_land_profiles.py --points my_points.csv --years 2024   # columns: lat, lon, …
```
Output goes to `backend/data/exports/`.
