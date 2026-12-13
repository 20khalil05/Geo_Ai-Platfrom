const API_BASE = "http://localhost:8000";

// In-memory caching dictionaries for platform data
const tileUrlCache = {};
const regionsDataCache = {};

export async function getRegions() {
    // returns an array of region objects
    const response = await fetch(`${API_BASE}/regions`);

    if (!response.ok) {
        throw new Error(`API error: ${response.status}`);
    }

    const data = await response.json();
    return data.regions;
}

export async function getAllRegionsData(index, year) {
    const cacheKey = `${index.toLowerCase()}_${year}`;
    if (regionsDataCache[cacheKey]) {
        return regionsDataCache[cacheKey];
    }

    const response = await fetch(`${API_BASE}/data/all-regions/${index}/${year}`);

    if (!response.ok) {
        throw new Error(`API error: ${response.status}`);
    }

    const data = await response.json();
    regionsDataCache[cacheKey] = data.regions;
    return data.regions;
}

// Returns { tile_url, year_used }: GWSA falls back to the last season GRACE covers
export async function getTileUrl(index, year) {
    const cacheKey = `${index}_${year}`;
    if (tileUrlCache[cacheKey]) {
        return tileUrlCache[cacheKey];
    }

    const response = await fetch(`${API_BASE}/tile/${index}/${year}`);

    if (!response.ok) {
        throw new Error(`API error: ${response.status}`);
    }

    const data = await response.json();
    const info = { tile_url: data.tile_url, year_used: data.year_used ?? year };
    tileUrlCache[cacheKey] = info;
    return info;
}

export async function getTimeSeries(region, index, startYear, endYear) {
    const params = new URLSearchParams({
        region: region,
        index: index,
        start_year: startYear,
        end_year: endYear,
    });

    const response = await fetch(`${API_BASE}/data/time-series?${params}`);

    if (!response.ok) {
        throw new Error(`API error: ${response.status}`);
    }

    const data = await response.json();
    return data.series;
}

export async function getAdmin2TileUrl() {
    const response = await fetch(`${API_BASE}/admin2`);

    if (!response.ok) {
        throw new Error(`API error: ${response.status}`);
    }

    const data = await response.json();
    return data.tile_url;
}

export async function getPointData(lat, lon, year) {
    const params = new URLSearchParams({
        lat: lat,
        lon: lon,
        year: year
    });

    const response = await fetch(`${API_BASE}/data/point?${params}`);

    if (!response.ok) {
        throw new Error(`API error: ${response.status}`);
    }

    return await response.json();
}

// Background preloader: warms the cache for ONE season (the one on screen), one request
// at a time, so it never competes with the layer the user actually clicks. (It used to
// fire 112 requests for every year at startup.)
export function preloadSeason(year) {
    const tileIndices = ['GWSA', 'Moisture', 'Land Use', 'Water Surplus'];
    const regionIndices = ['gwsa', 'ndmi', 'ndvi', 'surplus'];
    (async () => {
        for (const index of tileIndices) await getTileUrl(index, year).catch(() => null);
        for (const index of regionIndices) await getAllRegionsData(index, year).catch(() => null);
    })();
}

// ── Land profile: agronomic data layers ─────────────────────────────────────

let layerCatalogPromise = null;
const layerTileCache = {};
const landProfileCache = {};

export function getLayerCatalog() {
    // Fetched once: categories → layers with legend and rating metadata
    if (!layerCatalogPromise) {
        layerCatalogPromise = fetch(`${API_BASE}/layers`)
            .then((response) => {
                if (!response.ok) throw new Error(`API error: ${response.status}`);
                return response.json();
            })
            .catch((err) => {
                layerCatalogPromise = null;
                throw err;
            });
    }
    return layerCatalogPromise;
}

export async function getLayerTile(layerId, year) {
    // returns { tile_url, year_used }
    const cacheKey = `${layerId}_${year}`;
    if (layerTileCache[cacheKey]) return layerTileCache[cacheKey];

    const response = await fetch(`${API_BASE}/layers/${encodeURIComponent(layerId)}/tile?year=${year}`);
    if (!response.ok) {
        const detail = await response.json().catch(() => ({}));
        throw new Error(detail.detail || `API error: ${response.status}`);
    }
    const data = await response.json();
    layerTileCache[cacheKey] = data;
    return data;
}

function landProfileParams(target, year) {
    const params = new URLSearchParams({ year });
    if (target.kind === 'region') {
        params.set('region', target.region);
    } else {
        params.set('lat', target.lat);
        params.set('lon', target.lon);
    }
    return params;
}

export async function getLandProfile(target, year) {
    // target: { kind: 'point', lat, lon } or { kind: 'region', region }
    const params = landProfileParams(target, year);
    const cacheKey = params.toString();
    if (landProfileCache[cacheKey]) return landProfileCache[cacheKey];

    const response = await fetch(`${API_BASE}/land-profile?${params}`);
    if (!response.ok) {
        const detail = await response.json().catch(() => ({}));
        throw new Error(detail.detail || `API error: ${response.status}`);
    }
    const data = await response.json();
    landProfileCache[cacheKey] = data;
    return data;
}

export function landProfileExportUrl(target, year, format = 'csv') {
    const params = landProfileParams(target, year);
    params.set('format', format);
    return `${API_BASE}/land-profile/export?${params}`;
}
