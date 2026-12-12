import { useState, useEffect } from 'react';
import MoroccoMap from './components/Map/MoroccoMap.jsx';
import { preloadAllPlatformData, getLayerCatalog } from './services/apii.js';
import LayerMenu, { seasonLabel } from './components/LandProfile/LayerMenu.jsx';
import LandingPage from './components/LandingPage.jsx';
import './App.css';

function App() {
  const [view, setView] = useState('landing');
  const [selectedLocation, setSelectedLocation] = useState(null);

  const [activeFilter, setActiveFilter] = useState('GWSA');
  const [layerCatalog, setLayerCatalog] = useState(null);
  const [layerCatalogError, setLayerCatalogError] = useState(null);

  // Land-profile layer catalog (soil, climate, terrain…) served by the backend
  useEffect(() => {
    getLayerCatalog()
      .then(setLayerCatalog)
      .catch((err) => {
        console.error('Failed to load layer catalog:', err);
        setLayerCatalogError(err.message);
      });
  }, []);

  const [selectedYear, setSelectedYear] = useState(2026);
  const [debouncedYear, setDebouncedYear] = useState(2026);
  const [adminLevel, setAdminLevel] = useState('admin0-all');
  
  const minYear = 2017;
  const maxYear = 2026;   // season 2025/26

  useEffect(() => {
    const handler = setTimeout(() => {
      setDebouncedYear(selectedYear);
    }, 300);

    return () => {
      clearTimeout(handler);
    };
  }, [selectedYear]);

  // Dynamically manage body overflow class depending on view routing
  useEffect(() => {
    if (view === 'platform') {
      document.body.classList.add('platform-active');
    } else {
      document.body.classList.remove('platform-active');
    }
    return () => {
      document.body.classList.remove('platform-active');
    };
  }, [view]);

  // Pre-download all platform GEE index layers and average metrics in the background
  useEffect(() => {
    preloadAllPlatformData((progress) => {
      console.log(`📦 Morocco GEE preloader: ${progress}% cached`);
    });
  }, []);

  const handleFilterChange = (filter) => {
    setActiveFilter(filter);
  };

  if (view === 'landing') {
    return <LandingPage onLaunch={() => setView('platform')} />;
  }

  return (
    <div className="platform">
      <header className="topbar">
        <button className="back-hub-btn" onClick={() => setView('landing')}>
          <span className="back-arrow">←</span> Home
        </button>
        <div className="topbar-brand">
          <div className="topbar-brand-dot"></div>
          ARDI INVEST
        </div>
        <div style={{ width: '120px' }}></div>
      </header>
      <main className="layout">
        <section className="map-area">
          <div className="toolbar">
            {/* One button for every index: core indices + land-profile layers */}
            <LayerMenu
              catalog={layerCatalog}
              catalogError={layerCatalogError}
              activeFilter={activeFilter}
              onSelect={handleFilterChange}
            />
          </div>
          <div className="map-canvas">
            <MoroccoMap 
              selectedYear={debouncedYear} 
              activeFilter={activeFilter} 
              adminLevel={adminLevel} 
              inspector={selectedLocation}
              onInspect={setSelectedLocation}
              layerCatalog={layerCatalog}
              onSelectLayer={handleFilterChange}
            />
          </div>
        </section>
        <aside className="info-panel">
          <div className="year-section">
            <label>FARMING SEASON</label>
            <div className="year-display">{seasonLabel(selectedYear)}</div>
            <div className="year-hint">Sep {selectedYear - 1} → Aug {selectedYear}</div>
            <input type="range" min={minYear} max={maxYear} step="1" value={selectedYear} onChange={(e) => setSelectedYear(parseInt(e.target.value))} />
          </div>
          <div className="panel-divider"></div>
          <div>
            <label>INSPECTION MODE</label>
            <div className="admin-buttons">
              <button
                onClick={() => setAdminLevel('admin0-all')}
                className={adminLevel === 'admin0-all' ? 'admin-btn active' : 'admin-btn'}>
                <span className="admin-icon">📍</span> Point Inspector
              </button>
              <button
                onClick={() => setAdminLevel('admin1-communes')}
                className={adminLevel === 'admin1-communes' ? 'admin-btn active' : 'admin-btn'}>
                <span className="admin-icon">🏡</span> Commune Level
              </button>
              <button
                onClick={() => setAdminLevel('admin2-regions')}
                className={adminLevel === 'admin2-regions' ? 'admin-btn active' : 'admin-btn'}>
                <span className="admin-icon">🗺️</span> Region Level
              </button>
            </div>
          </div>
        </aside>
      </main>
    </div>
  );
}

export default App;

