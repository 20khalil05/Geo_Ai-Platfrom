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
    tileUrlCache[cacheKey] = data.tile_url;
    return data.tile_url;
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

export async function postChatQuery(message, history = [], context = {}) {
    const response = await fetch(`${API_BASE}/chat`, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({
            message: message,
            history: history,
            current_year: context.year ? parseInt(context.year) : 2024,
            current_index: context.index,
            current_region: context.region,
            current_location: context.location
        })
    });

    if (!response.ok) {
        throw new Error(`API error: ${response.status}`);
    }

    const data = await response.json();
    return data.response;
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

// Background preloader routine to cache all platform GEE data (years 2017 to 2024)
export function preloadAllPlatformData(onProgress) {
    const years = [2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024];
    const tileIndices = ['GWSA', 'GWD', 'Surface Water', 'Land Use', 'Recharge', 'Water Quantity', 'Suitability'];
    const regionIndices = ['gwsa', 'gwd', 'ndwi', 'ndvi', 'recharge', 'water_quantity', 'suitability'];
    
    let completedTasks = 0;
    const totalTasks = years.length * (tileIndices.length + regionIndices.length);

    async function startPreload() {
        console.log("🚀 Preloading Morocco GEE indices and regional data in the background...");
        
        // Sequentially preload by year to avoid hammering the local FastAPI backend with concurrent requests
        for (const year of years) {
            try {
                await Promise.all([
                    ...tileIndices.map(index => getTileUrl(index, year).catch(() => null)),
                    ...regionIndices.map(index => getAllRegionsData(index, year).catch(() => null))
                ]);
                completedTasks += tileIndices.length + regionIndices.length;
                const progress = Math.round((completedTasks / totalTasks) * 100);
                if (onProgress) {
                    onProgress(progress);
                }
            } catch (err) {
                console.error(`⚠️ Failed to preload GEE data for year ${year}:`, err);
            }
        }
        console.log("⚡ Morocco GEE background preloading completed! Local cache is fully warmed.");
    }

    startPreload();
}

// ── Admin Dashboard API ─────────────────────────────────────────────────────

export async function getAdminStats() {
    const response = await fetch(`${API_BASE}/admin/stats`);
    if (!response.ok) {
        throw new Error(`API error: ${response.status}`);
    }
    return await response.json();
}

export async function getAdminChatHistory(limit = 50, offset = 0) {
    const response = await fetch(`${API_BASE}/admin/history?limit=${limit}&offset=${offset}`);
    if (!response.ok) {
        throw new Error(`API error: ${response.status}`);
    }
    return await response.json();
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
