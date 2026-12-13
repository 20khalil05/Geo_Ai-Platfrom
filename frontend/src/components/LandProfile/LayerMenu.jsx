import { useEffect, useRef, useState } from 'react';
import './LandProfile.css';

export const LAYER_PREFIX = 'layer:';

export function layerIdFromFilter(filter) {
  return filter && filter.startsWith(LAYER_PREFIX) ? filter.slice(LAYER_PREFIX.length) : null;
}

/** Year N is the farming season N-1/N (September → August). */
export function seasonLabel(year) {
  if (year === null || year === undefined) return '';
  const y = Number(year);
  return `${y - 1}/${String(y).slice(-2)}`;
}

export function findLayer(catalog, layerId) {
  if (!catalog || !layerId) return null;
  for (const category of catalog.categories) {
    const layer = category.layers.find((l) => l.id === layerId);
    if (layer) return { ...layer, categoryIcon: category.icon };
  }
  return null;
}

// The platform's original indices (served by /tile/{index}/{year}).
const CORE_GROUPS = [
  {
    id: 'groundwater',
    name: 'Groundwater',
    icon: '💧',
    items: [
      { filter: 'GWSA', name: 'Storage anomaly (GWSA)' },
      { filter: 'Water Surplus', name: 'Water surplus (rain − ET)' },
    ],
  },
  {
    id: 'surface',
    name: 'Moisture',
    icon: '🌊',
    items: [
      { filter: 'Moisture', name: 'Vegetation moisture (NDMI)' },
    ],
  },
  {
    id: 'land',
    name: 'Land info',
    icon: '🌍',
    items: [
      { filter: 'Land Use', name: 'Vegetation cover (NDVI)' },
    ],
  },
];

/** All menu groups: the core indices, then the land-profile catalog categories. */
function buildGroups(catalog) {
  const profileGroups = (catalog?.categories || []).map((category) => ({
    id: category.id,
    name: category.name,
    icon: category.icon,
    // point-only layers (e.g. winter chill) have no map: they appear in the land profile only
    items: category.layers.filter((layer) => layer.map !== false).map((layer) => ({
      filter: `${LAYER_PREFIX}${layer.id}`,
      name: layer.name,
      hint: `${layer.description}\nSource: ${layer.source}`,
      slow: layer.slow,
    })),
  }));
  return { core: CORE_GROUPS, profile: profileGroups };
}

/** Label of the currently selected index, for the button. */
export function describeFilter(catalog, filter) {
  const { core, profile } = buildGroups(catalog);
  for (const group of [...core, ...profile]) {
    const item = group.items.find((i) => i.filter === filter);
    if (item) return { icon: group.icon, group: group.name, name: item.name };
  }
  return null;
}

function matches(item, group, query) {
  if (!query) return true;
  const q = query.toLowerCase();
  return item.name.toLowerCase().includes(q) || group.name.toLowerCase().includes(q)
    || (item.hint || '').toLowerCase().includes(q);
}

function MenuSection({ title, groups, query, activeFilter, onPick }) {
  const visible = groups
    .map((g) => ({ ...g, items: g.items.filter((i) => matches(i, g, query)) }))
    .filter((g) => g.items.length > 0);
  if (visible.length === 0) return null;

  return (
    <div className="layer-menu-section">
      <div className="layer-menu-section-title">{title}</div>
      <div className="layer-menu-grid">
        {visible.map((group) => (
          <div key={group.id} className="layer-menu-group">
            <div className="layer-menu-group-title">{group.icon} {group.name}</div>
            {group.items.map((item) => (
              <button
                key={item.filter}
                type="button"
                title={item.hint}
                className={`dropdown-item ${activeFilter === item.filter ? 'selected' : ''}`}
                onClick={() => onPick(item.filter)}
              >
                {item.name}
                {item.slow && <span className="layer-menu-slow" title="Heavy computation: the map takes longer to render">⏳</span>}
              </button>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

/**
 * Single toolbar button that opens every map index, grouped:
 * the core indices first, then the land-profile layers from the backend catalog.
 */
function LayerMenu({ catalog, catalogError, activeFilter, onSelect }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const containerRef = useRef(null);
  const searchRef = useRef(null);
  const { core, profile } = buildGroups(catalog);
  const current = describeFilter(catalog, activeFilter);

  // Close when clicking outside or pressing Escape
  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e) => {
      if (containerRef.current && !containerRef.current.contains(e.target)) setOpen(false);
    };
    const onKey = (e) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    searchRef.current?.focus();
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const pick = (filter) => {
    onSelect(filter);
    setOpen(false);
    setQuery('');
  };

  return (
    <div className="dropdown-container index-menu" ref={containerRef}>
      <button
        type="button"
        className={`dropdown-trigger ${open ? 'active' : ''}`}
        onClick={() => setOpen(!open)}
      >
        <span className="index-menu-label">Map layer</span>
        <span className="index-menu-current">
          {current ? `${current.icon} ${current.group} · ${current.name}` : 'Choose an index'}
        </span>
        <span className="dropdown-chevron">▾</span>
      </button>

      {open && (
        <div className="dropdown-menu layer-mega-menu">
          <input
            ref={searchRef}
            className="layer-menu-search"
            type="text"
            placeholder="Search indices (e.g. rain, soil, slope…)"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />

          <MenuSection title="Core indices" groups={core} query={query} activeFilter={activeFilter} onPick={pick} />

          {catalog ? (
            <MenuSection title="Land profile" groups={profile} query={query} activeFilter={activeFilter} onPick={pick} />
          ) : (
            <div className="layer-menu-status">
              {catalogError ? '⚠️ Land-profile layers unavailable — is the API running?' : 'Loading land-profile layers…'}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default LayerMenu;
