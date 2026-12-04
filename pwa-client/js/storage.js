/**
 * StarFinder — LocalStorage Persistence Wrapper
 * Persists observer location, 1-star calibration offset, camera settings,
 * night-vision brightness, and WebSocket endpoint.
 */

const STORAGE_KEY = 'starfinder_config_v1';

const DEFAULT_CONFIG = Object.freeze({
  location: {
    lat: 45.4642, // Milano default fallback
    lon: 9.19,
    source: 'default',
    updatedAt: null,
  },
  offset: null, // { dAz, dAlt, starName, timestamp }
  camera: {
    exposure_ms: 600,
    gain: 4.0,
    threshold_sigma: 5.0,
  },
  brightness: 100, // 15..100 %
  wsUrl: '', // Empty => auto-derive from window.location or ws://starfinder.local/ws
  simMode: false,
  wakeLockEnabled: true,
});

function cloneDefaults() {
  return {
    location: { ...DEFAULT_CONFIG.location },
    offset: null,
    camera: { ...DEFAULT_CONFIG.camera },
    brightness: DEFAULT_CONFIG.brightness,
    wsUrl: DEFAULT_CONFIG.wsUrl,
    simMode: DEFAULT_CONFIG.simMode,
    wakeLockEnabled: DEFAULT_CONFIG.wakeLockEnabled,
  };
}

export function loadConfig() {
  const base = cloneDefaults();
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return base;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return base;

    if (parsed.location && Number.isFinite(parsed.location.lat) && Number.isFinite(parsed.location.lon)) {
      base.location = {
        lat: parsed.location.lat,
        lon: parsed.location.lon,
        source: parsed.location.source || 'manual',
        updatedAt: parsed.location.updatedAt || null,
      };
    }

    if (parsed.offset && Number.isFinite(parsed.offset.dAz) && Number.isFinite(parsed.offset.dAlt)) {
      base.offset = {
        dAz: parsed.offset.dAz,
        dAlt: parsed.offset.dAlt,
        starName: parsed.offset.starName || 'Stella',
        timestamp: parsed.offset.timestamp || null,
      };
    }

    if (parsed.camera && typeof parsed.camera === 'object') {
      base.camera = {
        exposure_ms: Number.isFinite(parsed.camera.exposure_ms) ? parsed.camera.exposure_ms : base.camera.exposure_ms,
        gain: Number.isFinite(parsed.camera.gain) ? parsed.camera.gain : base.camera.gain,
        threshold_sigma: Number.isFinite(parsed.camera.threshold_sigma)
          ? parsed.camera.threshold_sigma
          : base.camera.threshold_sigma,
      };
    }

    if (Number.isFinite(parsed.brightness)) {
      base.brightness = Math.min(100, Math.max(15, parsed.brightness));
    }

    if (typeof parsed.wsUrl === 'string') {
      base.wsUrl = parsed.wsUrl.trim();
    }

    if (typeof parsed.simMode === 'boolean') {
      base.simMode = parsed.simMode;
    }

    if (typeof parsed.wakeLockEnabled === 'boolean') {
      base.wakeLockEnabled = parsed.wakeLockEnabled;
    }
  } catch (err) {
    console.warn('[Storage] Impossibile leggere configurazione salvata:', err);
  }
  return base;
}

export function saveConfig(config) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
    return true;
  } catch (err) {
    console.warn('[Storage] Impossibile salvare configurazione:', err);
    return false;
  }
}

export function saveLocation(lat, lon, source = 'manual') {
  const cfg = loadConfig();
  cfg.location = { lat, lon, source, updatedAt: new Date().toISOString() };
  saveConfig(cfg);
  return cfg.location;
}

export function saveOffset(offset) {
  const cfg = loadConfig();
  cfg.offset = offset;
  saveConfig(cfg);
  return cfg.offset;
}

export function saveCamera(camera) {
  const cfg = loadConfig();
  cfg.camera = { ...cfg.camera, ...camera };
  saveConfig(cfg);
  return cfg.camera;
}

export function saveBrightness(brightness) {
  const cfg = loadConfig();
  cfg.brightness = Math.min(100, Math.max(15, Math.round(brightness)));
  saveConfig(cfg);
  return cfg.brightness;
}

export function saveWsUrl(wsUrl) {
  const cfg = loadConfig();
  cfg.wsUrl = (wsUrl || '').trim();
  saveConfig(cfg);
  return cfg.wsUrl;
}

export function saveSimMode(simMode) {
  const cfg = loadConfig();
  cfg.simMode = Boolean(simMode);
  saveConfig(cfg);
  return cfg.simMode;
}

export function getDefaultWsUrl() {
  try {
    const loc = window.location;
    const isHttps = loc && loc.protocol === 'https:';
    const proto = isHttps ? 'wss:' : 'ws:';
    if (loc && (loc.protocol === 'http:' || loc.protocol === 'https:') && loc.host) {
      if (!loc.hostname.endsWith('.github.io')) {
        // Uses implicit port 443 for https: and 80 for http:, or explicit dev port (e.g. :8080)
        return `${proto}//${loc.host}/ws`;
      }
      // Hosted on GitHub Pages (https://): connect to local Pi via wss:// on default port 443
      return `${proto}//starfinder.local/ws`;
    }
  } catch (_) {
    // ignore
  }
  return 'ws://starfinder.local/ws';
}
