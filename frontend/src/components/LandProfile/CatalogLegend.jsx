import { seasonLabel } from './LayerMenu.jsx';
import './LandProfile.css';

function formatTick(value) {
  if (value === null || value === undefined) return '';
  return Math.abs(value) >= 100 ? Math.round(value).toLocaleString('en-US') : `${value}`;
}

/**
 * Legend for a land-profile layer, generated from its catalog metadata.
 */
function CatalogLegend({ layer, tileState, shifted }) {
  if (!layer) return null;

  const yearNote = tileState?.yearUsed
    ? layer.window
      ? `${layer.window} seasons to ${seasonLabel(tileState.yearUsed)}`
      : `Season ${seasonLabel(tileState.yearUsed)}`
    : layer.period ? `Period: ${layer.period}` : 'Static layer';

  return (
    <div className={`map-legend-card catalog-legend ${shifted ? 'shifted' : ''}`} key={layer.id}>
      <h4 className="map-legend-title">
        {layer.categoryIcon} {layer.name}{layer.unit ? ` (${layer.unit})` : ''}
      </h4>

      {tileState?.loading && (
        <div className="catalog-legend-status">
          ⏳ Computing layer in Earth Engine{layer.slow ? ' — heavy layer, this can take a minute' : '…'}
        </div>
      )}
      {tileState?.error && <div className="catalog-legend-status error">⚠️ {tileState.error}</div>}

      {layer.type === 'categorical' ? (
        <div className="map-legend-items">
          {layer.classes.map((c) => (
            <div key={c.value} className="map-legend-row">
              <span className="map-legend-swatch" style={{ backgroundColor: c.color }} />
              <span className="map-legend-label">{c.label}</span>
            </div>
          ))}
        </div>
      ) : (
        <>
          <div
            className="catalog-legend-gradient"
            style={{ background: `linear-gradient(to right, ${layer.vis.palette.join(', ')})` }}
          />
          <div className="catalog-legend-ticks">
            <span>≤ {formatTick(layer.vis.min)}</span>
            <span>{formatTick((layer.vis.min + layer.vis.max) / 2)}</span>
            <span>≥ {formatTick(layer.vis.max)}</span>
          </div>
        </>
      )}

      {layer.rating?.length > 0 && layer.type !== 'categorical' && (
        <div className="catalog-legend-rating">
          {layer.rating.map((r, i) => {
            const from = i === 0 ? null : layer.rating[i - 1].below;
            const range = from === null ? `< ${r.below}` : r.below === null ? `≥ ${from}` : `${from} – ${r.below}`;
            return (
              <div key={i} className={`catalog-legend-rule ${r.level}`}>
                <span className="rule-range">{range}</span>
                <span className="rule-note">{r.note}</span>
              </div>
            );
          })}
        </div>
      )}

      <div className="catalog-legend-meta">
        {yearNote} · {layer.source}
      </div>
    </div>
  );
}

export default CatalogLegend;
