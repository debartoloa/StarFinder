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

    // Never restore stale session alignment / auto-alignment state at boot from localStorage
    base.offset = null;
    for (const staleKey of [
      'starfinder_auto_align',
      'starfinder_alignment',
      'starfinder_last_solve',
      'starfinder_last_telemetry',
    ]) {
      try {
        window.localStorage.removeItem(staleKey);
      } catch (_ignore) {
        // ignore storage errors
      }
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
    // Strip transient alignment fields so old session alignment is never restored on next boot
    const sanitized = { ...config, offset: null };
    delete sanitized.aligned;
    delete sanitized.auto_aligned;
    delete sanitized.last_auto_align_ts;
    delete sanitized.solve_source;
    delete sanitized.constellation;
    delete sanitized.center_object;
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(sanitized));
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
  // Keep 1-Star Sync offset strictly in-memory for the current session (never persisted across reboots)
  return offset || null;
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
        // Dynamically matches page protocol & host: wss://starfinder.accesscam.org/ws or ws://starfinder.local/ws
        return `${proto}//${loc.host}/ws`;
      }
      // Hosted on GitHub Pages (https://): connect to local Pi via trusted ZeroSSL WSS
      return `${proto}//starfinder.accesscam.org/ws`;
    }
  } catch (_) {
    // ignore
  }
  return 'ws://starfinder.local/ws';
}
