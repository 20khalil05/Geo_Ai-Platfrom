import { useState } from 'react';
import { landProfileExportUrl } from '../../services/apii';
import { seasonLabel } from './LayerMenu.jsx';
import './LandProfile.css';

const LEVELS = {
  good: { label: 'Favourable', color: '#34d399' },
  fair: { label: 'Moderate', color: '#fbbf24' },
  poor: { label: 'Limiting', color: '#f87171' },
  info: { label: 'Info', color: '#7BD4E9' },
  nodata: { label: 'No data', color: '#64748b' },
};

function formatValue(variable) {
  if (variable.value === null || variable.value === undefined) return '—';
  if (variable.label) return variable.label;
  const v = variable.value;
  const abs = Math.abs(v);
  const digits = abs >= 100 ? 0 : abs >= 10 ? 1 : abs >= 1 ? 2 : 3;
  const text = v.toLocaleString('en-US', { maximumFractionDigits: digits });
  return variable.unit ? `${text} ${variable.unit}` : text;
}

function SummaryBar({ counts }) {
  const order = ['good', 'fair', 'poor', 'nodata'];
  const total = order.reduce((s, k) => s + (counts[k] || 0), 0) || 1;
  return (
    <div className="lp-summary">
      <div className="lp-summary-bar">
        {order.map((k) =>
          counts[k] ? (
            <span
              key={k}
              style={{ width: `${(100 * counts[k]) / total}%`, background: LEVELS[k].color }}
              title={`${LEVELS[k].label}: ${counts[k]}`}
            />
          ) : null
        )}
      </div>
      <div className="lp-summary-legend">
        {order.map((k) => (
          <span key={k}>
            <i style={{ background: LEVELS[k].color }} /> {counts[k] || 0} {LEVELS[k].label.toLowerCase()}
          </span>
        ))}
      </div>
    </div>
  );
}

function Breakdown({ items }) {
  if (!items || items.length === 0) return null;
  return (
    <div className="lp-breakdown" title={items.map((i) => `${i.label}: ${i.share}%`).join('\n')}>
      {items.map((i) => (
        <span key={i.label} style={{ width: `${i.share}%`, background: i.color }} />
      ))}
    </div>
  );
}

function VariableRow({ variable, year, activeLayerId, onShowLayer }) {
  const level = LEVELS[variable.level] || LEVELS.nodata;
  const yearNote =
    variable.year_used && variable.year_used !== year
      ? `latest available: ${variable.period || seasonLabel(variable.year_used)}`
      : variable.period;

  return (
    <div className={`lp-row ${activeLayerId === variable.id ? 'on-map' : ''}`}>
      <span className="lp-dot" style={{ background: level.color }} title={level.label} />
      <div className="lp-row-main">
        <div className="lp-row-top">
          <span className="lp-name">{variable.name}</span>
          <span className="lp-value" style={{ color: level.color }}>{formatValue(variable)}</span>
        </div>
        <div className="lp-note">
          {variable.error ? '⚠️ Could not be computed' : variable.note}
          {yearNote && <span className="lp-year"> · {yearNote}</span>}
        </div>
        <Breakdown items={variable.breakdown} />
      </div>
      {variable.map !== false && (
        <button
          type="button"
          className="lp-map-btn"
          title="Show this layer on the map"
          onClick={() => onShowLayer(variable.id)}
        >
          🗺
        </button>
      )}
    </div>
  );
}

/**
 * Side panel with every agronomic variable for the inspected point / region.
 */
function LandProfilePanel({ state, year, activeLayerId, onShowLayer, onClose, onRetry }) {
  const [collapsed, setCollapsed] = useState({});
  if (!state) return null;

  const { target, profile, loading, error } = state;
  const toggle = (id) => setCollapsed((c) => ({ ...c, [id]: !c[id] }));

  return (
    <div className="lp-panel">
      <div className="lp-header">
        <div>
          <h4>🧭 Land Profile</h4>
          <div className="lp-subtitle">
            {target.kind === 'region'
              ? `${target.region} · regional mean`
              : `${Number(target.lat).toFixed(4)}, ${Number(target.lon).toFixed(4)} · 100 m radius`}
            {' · season '}{seasonLabel(year)}
          </div>
        </div>
        <button type="button" className="lp-close" onClick={onClose}>×</button>
      </div>

      <div className="lp-body">
        {loading && (
          <div className="lp-loading">
            <div className="spatial-inspector-spinner" />
            <span>Extracting soil, water, climate, terrain and land-use data from Earth Engine…</span>
            <small>The first query for a place can take 1–2 minutes; repeat queries are instant.</small>
          </div>
        )}

        {error && !loading && (
          <div className="lp-error">
            {error}
            <button type="button" onClick={onRetry}>Retry</button>
          </div>
        )}

        {profile && !loading && (
          <>
            <SummaryBar counts={profile.summary.counts} />

            {profile.summary.limiting_factors.length > 0 && (
              <div className="lp-limiting">
                <div className="lp-section-title">Limiting factors</div>
                <ul>
                  {profile.summary.limiting_factors.map((f) => (
                    <li key={f.id}>
                      <strong>{f.name}</strong> — {f.note}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {profile.categories.map((category) => (
              <div key={category.id} className="lp-category">
                <button type="button" className="lp-category-header" onClick={() => toggle(category.id)}>
                  <span>{category.icon} {category.name}</span>
                  <span className="lp-category-dots">
                    {category.variables.map((v) => (
                      <i key={v.id} style={{ background: (LEVELS[v.level] || LEVELS.nodata).color }} />
                    ))}
                    <span className={`lp-chevron ${collapsed[category.id] ? '' : 'open'}`}>▾</span>
                  </span>
                </button>
                {!collapsed[category.id] &&
                  category.variables.map((v) => (
                    <VariableRow
                      key={v.id}
                      variable={v}
                      year={year}
                      activeLayerId={activeLayerId}
                      onShowLayer={onShowLayer}
                    />
                  ))}
              </div>
            ))}

            <p className="lp-disclaimer">
              Satellite and model data only. Groundwater depth and quality, water rights,
              land status and soil salinity must be verified on site.
            </p>
          </>
        )}
      </div>

      {profile && !loading && (
        <div className="lp-footer">
          <a href={landProfileExportUrl(target, year, 'csv')} className="lp-export">⬇ CSV</a>
          <a href={landProfileExportUrl(target, year, 'json')} className="lp-export">⬇ JSON</a>
        </div>
      )}
    </div>
  );
}

export default LandProfilePanel;
