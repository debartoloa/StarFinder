/**
 * StarFinder — Main PWA Application Controller (Vanilla ES6)
 * Pure client-side Push-To Astronomy HUD, FSM, WebSocket client & Internal Simulator.
 */

import {
  raDecToAltAz,
  altAzToRaDec,
  angularSeparation,
  deltaAz,
  deltaAlt,
  computeAlignmentOffset,
  applyAlignmentOffset,
  formatRA,
  formatDec,
  formatDegArcmin,
  formatDeg,
  normalizeDeg,
  clamp,
} from './astro_math.js';

import { getAllCatalogObjects } from './catalog.js';

import {
  loadConfig,
  saveLocation,
  saveOffset,
  saveCamera,
  saveBrightness,
  saveWsUrl,
  saveSimMode,
  saveConfig,
  getDefaultWsUrl,
} from './storage.js';

export const APP_VERSION = 'v0.2.9';

/**
 * Explicit Finite State Machine (FSM)
 */
export const AppState = Object.freeze({
  IDLE: 'IDLE',
  CONNECTING: 'CONNECTING',
  LIVE: 'LIVE',
  SIMULATING: 'SIMULATING',
  ALIGNING: 'ALIGNING',
  ERROR: 'ERROR',
  RECOVERY: 'RECOVERY',
});

const ALLOWED_TRANSITIONS = Object.freeze({
  [AppState.IDLE]: [AppState.CONNECTING, AppState.SIMULATING, AppState.ERROR],
  [AppState.CONNECTING]: [AppState.LIVE, AppState.SIMULATING, AppState.ERROR, AppState.IDLE],
  [AppState.LIVE]: [AppState.ALIGNING, AppState.SIMULATING, AppState.ERROR, AppState.RECOVERY, AppState.IDLE],
  [AppState.SIMULATING]: [AppState.ALIGNING, AppState.CONNECTING, AppState.IDLE, AppState.ERROR],
  [AppState.ALIGNING]: [AppState.LIVE, AppState.SIMULATING, AppState.ERROR],
  [AppState.ERROR]: [AppState.RECOVERY, AppState.CONNECTING, AppState.SIMULATING, AppState.IDLE],
  [AppState.RECOVERY]: [AppState.CONNECTING, AppState.LIVE, AppState.SIMULATING, AppState.ERROR, AppState.IDLE],
});

const ON_TARGET_THRESHOLD_DEG = 0.5;
const WS_CONNECT_TIMEOUT_MS = 6000;

// Application runtime state
const state = {
  fsm: AppState.IDLE,
  config: loadConfig(),
  catalog: [],
  activeTarget: null,
  activeView: 'view-pushto',
  catalogFilter: 'Tutti',
  catalogQuery: '',
  aboveHorizonOnly: true,

  // WebSocket
  ws: null,
  wsConnectTimer: null,
  lastError: null,
  cameraDebounceTimer: null,

  // Latest plate-solver telemetry
  telemetry: null, // { solved, ra, dec, roll, stars, solve_ms, exposure_ms, gain, mode, receivedAt }

  // Internal Simulator state
  simTimer: null,
  simAutoSlewTimer: null,
  simStepDeg: 5,
  simScopeAlt: 42.0,
  simScopeAz: 185.0,
  simMechanicalBiasAz: 0,
  simMechanicalBiasAlt: 0,

  // Screen Wake Lock
  wakeLockSentinel: null,

  // Raspberry Pi Network & OTA Maintenance state
  network: {
    mode: 'unknown', // 'hotspot' | 'client' | 'offline' | 'unknown'
    ssid: '',
    ip: '',
    online: false,
    apSsid: 'StarFinder-AP',
    apIp: '192.168.4.1',
    busy: false,
    scannedNetworks: [],
    selectedSsid: '',
    activeTab: 'campo', // 'campo' | 'casa'
    userPickedTab: false,
  },

  // Multi-Optics Camera Profile (FOV 60° vs 77°)
  cameraProfile: {
    active: 'fov60',
    fovDeg: 60,
    busy: false,
  },

  // Live Camera Preview & Plate Solver Debug tab
  live: {
    previewRequested: false,
    frozen: false,
    showOverlay: true,
    lastFrame: null,
    lastDebug: null,
  },
};

// Cached DOM elements
const dom = {};

function cacheDom() {
  const ids = [
    'night-dimmer-overlay',
    'app-version-badge',
    'btn-header-dimmer',
    'header-brightness-val',
    'fsm-badge',
    'btn-header-net-pill',
    'header-net-pill-text',
    'btn-header-wakelock',
    'header-wakelock-val',
    'status-banner',
    'status-banner-spinner',
    'status-banner-title',
    'status-banner-detail',
    'btn-banner-retry',
    'btn-banner-sim',
    'target-title',
    'target-meta',
    'btn-change-target',
    'target-alt-val',
    'target-az-val',
    'total-sep-val',
    'target-horizon-warn',
    'arrow-up',
    'arrow-down',
    'arrow-left',
    'arrow-right',
    'delta-alt-up',
    'delta-alt-down',
    'delta-az-left',
    'delta-az-right',
    'reticle-box',
    'reticle-target-dot',
    'reticle-status-text',
    'summary-daz',
    'summary-dalt',
    'sim-slew-card',
    'btn-sim-up',
    'btn-sim-down',
    'btn-sim-left',
    'btn-sim-right',
    'btn-sim-auto',
    'telemetry-cal-badge',
    'tele-ra',
    'tele-dec',
    'tele-alt',
    'tele-az',
    'solver-stars',
    'solver-ms',
    'solver-exp',
    'solver-mode',
    'align-status-text',
    'align-desc',
    'btn-align-sync',
    'btn-align-reset',
    'catalog-search',
    'catalog-filters',
    'toggle-above-horizon',
    'catalog-count',
    'catalog-list',
    'sim-badge',
    'toggle-sim-mode',
    'sim-extra-actions',
    'btn-sim-inject-offset',
    'btn-sim-jump-near',
    'camera-sync-badge',
    'optics-fov-badge',
    'btn-optics-fov60',
    'btn-optics-fov77',
    'optics-feedback',
    'slider-exposure',
    'val-exposure',
    'slider-gain',
    'val-gain',
    'slider-sigma',
    'val-sigma',
    'gps-status-badge',
    'utc-clock-val',
    'input-lat',
    'input-lon',
    'gps-feedback',
    'btn-gps-acquire',
    'btn-loc-apply',
    'slider-brightness',
    'val-brightness',
    'toggle-wakelock',
    'wakelock-status',
    'ws-conn-badge',
    'input-ws-url',
    'ws-diag-text',
    'btn-ws-connect',
    'btn-ws-disconnect',
    'live-status-badge',
    'live-preview-img',
    'live-overlay-canvas',
    'live-placeholder',
    'live-placeholder-text',
    'btn-live-freeze',
    'live-freeze-label',
    'btn-live-overlay-toggle',
    'live-overlay-label',
    'live-outcome-badge',
    'live-step-extract',
    'live-step-match',
    'live-step-imu',
    'live-step-outcome',
    'live-reason-text',
    'live-cam-badge',
    'live-slider-exposure',
    'live-val-exposure',
    'live-slider-gain',
    'live-val-gain',
    'card-network',
    'net-mode-badge',
    'btn-tab-campo',
    'btn-tab-casa',
    'panel-net-campo',
    'panel-net-casa',
    'net-campo-title',
    'net-campo-badge',
    'net-campo-meta',
    'net-status-title',
    'net-online-badge',
    'net-status-meta',
    'btn-wifi-scan',
    'btn-net-refresh',
    'wifi-list',
    'input-wifi-ssid',
    'input-wifi-pass',
    'btn-wifi-connect',
    'net-feedback',
    'btn-net-hotspot',
    'btn-sys-update',
    'sys-update-offline-msg',
  ];
  for (const id of ids) {
    dom[id] = document.getElementById(id);
  }
}

/* ==========================================================================
   FSM Centralized Transition
   ========================================================================== */

function transitionTo(nextState, context = {}) {
  const prevState = state.fsm;
  if (prevState === nextState && !context.force) {
    return true;
  }
  const allowed = ALLOWED_TRANSITIONS[prevState] || [];
  if (prevState !== nextState && !allowed.includes(nextState)) {
    console.warn(`[FSM] Transizione non consentita: ${prevState} -> ${nextState}`, context);
    return false;
  }

  state.fsm = nextState;
  console.info(`[FSM] ${prevState} -> ${nextState}`, context);
  renderFsmState(context);
  return true;
}

function renderFsmState(context = {}) {
  const badge = dom['fsm-badge'];
  badge.textContent = state.fsm;
  badge.className = `fsm-badge state-${state.fsm.toLowerCase()}`;

  const isSim = state.fsm === AppState.SIMULATING;
  dom['sim-slew-card'].classList.toggle('hidden', !isSim);
  dom['sim-extra-actions'].classList.toggle('hidden', !isSim);
  dom['sim-badge'].textContent = isSim ? 'ATTIVO' : 'OFF';
  dom['toggle-sim-mode'].checked = isSim;

  if (state.fsm === AppState.CONNECTING || state.fsm === AppState.RECOVERY) {
    showStatusBanner({
      loading: true,
      title: state.fsm === AppState.RECOVERY ? 'Ripristino connessione...' : 'Connessione al Raspberry Pi...',
      detail: context.detail || `Tentativo WebSocket verso ${getEffectiveWsUrl()}`,
      showRetry: false,
      showSim: true,
    });
    dom['ws-conn-badge'].textContent = 'CONN...';
    dom['btn-ws-connect'].disabled = true;
  } else if (state.fsm === AppState.ERROR) {
    showStatusBanner({
      loading: false,
      title: context.title || 'Errore connessione Plate Solver',
      detail: context.detail || state.lastError || 'Impossibile raggiungere il server WebSocket.',
      showRetry: true,
      showSim: true,
    });
    dom['ws-conn-badge'].textContent = 'ERRORE';
    dom['ws-diag-text'].textContent = context.detail || state.lastError || 'Errore di rete.';
    dom['btn-ws-connect'].disabled = false;
  } else if (state.fsm === AppState.LIVE) {
    hideStatusBanner();
    dom['ws-conn-badge'].textContent = 'CONNESSO';
    dom['ws-diag-text'].textContent = `Collegato a ${getEffectiveWsUrl()}`;
    dom['btn-ws-connect'].disabled = false;
  } else if (state.fsm === AppState.SIMULATING) {
    hideStatusBanner();
    dom['ws-conn-badge'].textContent = 'SIMULATORE';
    dom['ws-diag-text'].textContent = 'Modalità Simulatore Interno attiva (4 Hz, nessun Pi richiesto).';
    dom['btn-ws-connect'].disabled = false;
  } else if (state.fsm === AppState.IDLE) {
    hideStatusBanner();
    dom['ws-conn-badge'].textContent = 'OFFLINE';
    dom['btn-ws-connect'].disabled = false;
  }
}

function showStatusBanner({ loading, title, detail, showRetry, showSim }) {
  dom['status-banner'].classList.remove('hidden');
  dom['status-banner-spinner'].classList.toggle('hidden', !loading);
  dom['status-banner-title'].textContent = title;
  dom['status-banner-detail'].textContent = detail;
  dom['btn-banner-retry'].classList.toggle('hidden', !showRetry);
  dom['btn-banner-sim'].classList.toggle('hidden', !showSim);
}

function hideStatusBanner() {
  dom['status-banner'].classList.add('hidden');
}

/* ==========================================================================
   Night Vision Brightness & Wake Lock
   ========================================================================== */

function applyBrightness(pct) {
  const clamped = clamp(Math.round(pct), 15, 100);
  const overlayOpacity = (100 - clamped) / 100;
  dom['night-dimmer-overlay'].style.opacity = overlayOpacity.toFixed(2);
  dom['slider-brightness'].value = String(clamped);
  dom['val-brightness'].textContent = `${clamped}%`;
  dom['header-brightness-val'].textContent = `${clamped}%`;
  state.config.brightness = clamped;
}

function updateWakeLockUi(mode, detail = '') {
  const pill = dom['btn-header-wakelock'];
  const pillVal = dom['header-wakelock-val'];
  const statusEl = dom['wakelock-status'];

  if (pill && pillVal) {
    pill.classList.remove('is-active', 'is-inactive');
    if (mode === 'active') {
      pill.classList.add('is-active');
      pillVal.textContent = 'Schermo: ON';
    } else if (mode === 'unsupported') {
      pill.classList.add('is-inactive');
      pillVal.textContent = 'Schermo: N/D';
    } else if (mode === 'pending') {
      pill.classList.add('is-inactive');
      pillVal.textContent = 'Schermo: TAP';
    } else {
      pill.classList.add('is-inactive');
      pillVal.textContent = 'Schermo: OFF';
    }
  }

  if (statusEl && detail) {
    statusEl.textContent = detail;
  }
}

async function requestWakeLock() {
  if (!state.config.wakeLockEnabled) {
    updateWakeLockUi('off', 'Stato Wake Lock: disattivato dall\'utente.');
    return false;
  }
  if (!('wakeLock' in navigator)) {
    updateWakeLockUi('unsupported', 'Stato Wake Lock: non supportato da questo browser.');
    return false;
  }
  if (state.wakeLockSentinel && !state.wakeLockSentinel.released) {
    updateWakeLockUi('active', 'Stato Wake Lock: ATTIVO (schermo sempre acceso).');
    return true;
  }
  try {
    state.wakeLockSentinel = await navigator.wakeLock.request('screen');
    updateWakeLockUi('active', 'Stato Wake Lock: ATTIVO (schermo sempre acceso).');
    state.wakeLockSentinel.addEventListener('release', () => {
      state.wakeLockSentinel = null;
      if (!state.config.wakeLockEnabled) {
        updateWakeLockUi('off', 'Stato Wake Lock: disattivato.');
      } else if (document.visibilityState === 'visible') {
        updateWakeLockUi('pending', 'Stato Wake Lock: rilasciato dal sistema (riattivazione al tocco).');
      }
    });
    return true;
  } catch (err) {
    updateWakeLockUi(
      'pending',
      `Stato Wake Lock: in attesa del primo tocco (${err.name || 'permesso richiesto'}).`
    );
    return false;
  }
}

async function releaseWakeLock() {
  if (state.wakeLockSentinel) {
    try {
      await state.wakeLockSentinel.release();
    } catch (_) {
      // ignore
    }
    state.wakeLockSentinel = null;
  }
  updateWakeLockUi('off', 'Stato Wake Lock: disattivato.');
}

function bindFirstTapWakeLock() {
  const onFirstGesture = () => {
    if (
      state.config.wakeLockEnabled &&
      document.visibilityState === 'visible' &&
      (!state.wakeLockSentinel || state.wakeLockSentinel.released)
    ) {
      requestWakeLock();
    }
  };
  document.addEventListener('pointerdown', onFirstGesture, { passive: true });
  document.addEventListener('keydown', onFirstGesture, { passive: true });
}

/* ==========================================================================
   WebSocket Client (Shared JSON Protocol)
   ========================================================================== */

function getEffectiveWsUrl() {
  return state.config.wsUrl || getDefaultWsUrl();
}

function disconnectWebSocket(silent = false) {
  if (state.wsConnectTimer) {
    clearTimeout(state.wsConnectTimer);
    state.wsConnectTimer = null;
  }
  if (state.ws) {
    const oldWs = state.ws;
    state.ws = null;
    oldWs.onopen = null;
    oldWs.onmessage = null;
    oldWs.onerror = null;
    oldWs.onclose = null;
    try {
      oldWs.close();
    } catch (_) {
      // ignore
    }
  }
  if (!silent && state.fsm !== AppState.SIMULATING) {
    transitionTo(AppState.IDLE);
  }
}

function connectWebSocket() {
  stopSimulator();
  disconnectWebSocket(true);

  const url = getEffectiveWsUrl();
  if (!/^wss?:\/\/.+/i.test(url)) {
    state.lastError = `URL WebSocket non valido ("${url}"). Usa ws:// o wss://.`;
    transitionTo(AppState.ERROR, {
      title: 'Endpoint WebSocket non valido',
      detail: state.lastError,
      force: true,
    });
    return;
  }

  transitionTo(AppState.CONNECTING, {
    detail: `Connessione a ${url}...`,
    force: true,
  });

  let ws;
  try {
    ws = new WebSocket(url);
  } catch (err) {
    state.lastError = `Impossibile aprire socket verso ${url}: ${err.message}`;
    transitionTo(AppState.ERROR, {
      title: 'Errore inizializzazione WebSocket',
      detail: state.lastError,
      force: true,
    });
    return;
  }

  state.ws = ws;

  state.wsConnectTimer = setTimeout(() => {
    if (state.ws === ws && ws.readyState !== WebSocket.OPEN) {
      disconnectWebSocket(true);
      state.lastError = `Timeout connessione (${WS_CONNECT_TIMEOUT_MS / 1000}s): Raspberry Pi non raggiungibile su ${url}. Verifica Wi-Fi o attiva il Simulatore Interno.`;
      transitionTo(AppState.ERROR, {
        title: 'Timeout Server Plate Solver',
        detail: state.lastError,
        force: true,
      });
    }
  }, WS_CONNECT_TIMEOUT_MS);

  ws.onopen = () => {
    if (state.wsConnectTimer) {
      clearTimeout(state.wsConnectTimer);
      state.wsConnectTimer = null;
    }
    transitionTo(AppState.LIVE, { detail: `Connesso a ${url}` });
    sendLocationPacket();
    sendCameraPacket();
    if (state.activeView === 'view-live') {
      setLivePreviewEnabled(true);
    }
  };

  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg && msg.type === 'TELEMETRY') {
        handleTelemetryMessage(msg);
      }
    } catch (err) {
      console.warn('[WS] Errore parsing JSON telemetria:', err);
      dom['ws-diag-text'].textContent = 'Errore parsing JSON dal server (pacchetto malformato).';
    }
  };

  ws.onerror = () => {
    state.lastError = `Errore di rete/connessione verso ${url}. Verifica che il servizio StarFinder sul Raspberry Pi sia avviato.`;
  };

  ws.onclose = (ev) => {
    if (state.wsConnectTimer) {
      clearTimeout(state.wsConnectTimer);
      state.wsConnectTimer = null;
    }
    if (state.ws !== ws) return;
    state.ws = null;
    if (state.fsm !== AppState.SIMULATING && state.fsm !== AppState.IDLE) {
      const reason = ev.reason ? ` (${ev.reason})` : '';
      state.lastError = `Connessione chiusa [codice ${ev.code}${reason}] da ${url}. Verifica Wi-Fi del Raspberry Pi oppure usa il Simulatore Interno.`;
      transitionTo(AppState.ERROR, {
        title: 'Server Disconnesso',
        detail: state.lastError,
        force: true,
      });
    }
  };
}

function sendWsJson(payload) {
  if (state.ws && state.ws.readyState === WebSocket.OPEN) {
    try {
      state.ws.send(JSON.stringify(payload));
      return true;
    } catch (err) {
      console.warn('[WS] Invio fallito:', err);
    }
  }
  return false;
}

function sendLocationPacket() {
  const { lat, lon } = state.config.location;
  const payload = {
    type: 'SET_LOCATION',
    lat: Number(lat),
    lon: Number(lon),
    utc: new Date().toISOString(),
  };
  return sendWsJson(payload);
}

function sendCameraPacket() {
  const { exposure_ms, gain, threshold_sigma } = state.config.camera;
  const payload = {
    type: 'SET_CAMERA',
    exposure_ms: Number(exposure_ms),
    gain: Number(gain),
    threshold_sigma: Number(threshold_sigma),
  };
  const sent = sendWsJson(payload);
  dom['camera-sync-badge'].textContent = sent
    ? 'INVIATO'
    : state.fsm === AppState.SIMULATING
      ? 'SIM OK'
      : 'SALVATO';
  return sent;
}

/* ==========================================================================
   Internal Simulator Mode (Standalone Testing without Raspberry Pi)
   ========================================================================== */

function startSimulator() {
  disconnectWebSocket(true);
  state.config.simMode = true;
  saveSimMode(true);

  // Position virtual scope ~12° away from active target for immediate Push-To demo
  if (state.activeTarget) {
    const tgt = raDecToAltAz(
      state.activeTarget.ra,
      state.activeTarget.dec,
      state.config.location.lat,
      state.config.location.lon,
      new Date()
    );
    state.simScopeAlt = clamp(tgt.alt - 8.5, 5, 85);
    state.simScopeAz = normalizeDeg(tgt.az - 11.2);
  }

  transitionTo(AppState.SIMULATING, { force: true });
  emitSimulatedTelemetry();

  if (state.simTimer) clearInterval(state.simTimer);
  state.simTimer = setInterval(emitSimulatedTelemetry, 250);
}

function stopSimulator() {
  if (state.simTimer) {
    clearInterval(state.simTimer);
    state.simTimer = null;
  }
  stopSimAutoSlew();
  state.config.simMode = false;
  saveSimMode(false);
}

function stopSimAutoSlew() {
  if (state.simAutoSlewTimer) {
    clearInterval(state.simAutoSlewTimer);
    state.simAutoSlewTimer = null;
  }
}

function emitSimulatedTelemetry() {
  const now = new Date();
  // Add subtle realistic star-centroid jitter (±0.015°) + any simulated mechanical finder bias
  const jitterAlt = (Math.random() - 0.5) * 0.03;
  const jitterAz = (Math.random() - 0.5) * 0.03;
  const rawAlt = clamp(state.simScopeAlt + state.simMechanicalBiasAlt + jitterAlt, -89, 89);
  const rawAz = normalizeDeg(state.simScopeAz + state.simMechanicalBiasAz + jitterAz);

  const eq = altAzToRaDec(rawAlt, rawAz, state.config.location.lat, state.config.location.lon, now);

  handleTelemetryMessage({
    type: 'TELEMETRY',
    solved: true,
    ra: eq.ra,
    dec: eq.dec,
    roll: 12.4,
    stars: 15 + Math.floor(Math.random() * 8),
    solve_ms: 34 + Math.floor(Math.random() * 14),
    exposure_ms: state.config.camera.exposure_ms,
    gain: state.config.camera.gain,
    mode: 'sim',
  });
}

function nudgeSimulator(dAzStep, dAltStep) {
  stopSimAutoSlew();
  state.simScopeAz = normalizeDeg(state.simScopeAz + dAzStep);
  state.simScopeAlt = clamp(state.simScopeAlt + dAltStep, 0, 89.5);
  emitSimulatedTelemetry();
}

function startSimAutoSlew() {
  if (!state.activeTarget || state.fsm !== AppState.SIMULATING) return;
  stopSimAutoSlew();

  state.simAutoSlewTimer = setInterval(() => {
    if (state.fsm !== AppState.SIMULATING || !state.activeTarget) {
      stopSimAutoSlew();
      return;
    }
    const tgt = raDecToAltAz(
      state.activeTarget.ra,
      state.activeTarget.dec,
      state.config.location.lat,
      state.config.location.lon,
      new Date()
    );
    const offset = state.config.offset;
    const effectiveAz = normalizeDeg(state.simScopeAz + state.simMechanicalBiasAz + (offset ? offset.dAz : 0));
    const effectiveAlt = clamp(state.simScopeAlt + state.simMechanicalBiasAlt + (offset ? offset.dAlt : 0), -89, 89);

    const remAz = deltaAz(effectiveAz, tgt.az);
    const remAlt = deltaAlt(effectiveAlt, tgt.alt);
    const sep = angularSeparation(effectiveAz, effectiveAlt, tgt.az, tgt.alt);

    if (sep < 0.15) {
      stopSimAutoSlew();
      return;
    }

    const stepFactor = sep > 4 ? 0.28 : 0.35;
    state.simScopeAz = normalizeDeg(state.simScopeAz + remAz * stepFactor);
    state.simScopeAlt = clamp(state.simScopeAlt + remAlt * stepFactor, -89, 89.5);
  }, 120);
}

/* ==========================================================================
   Telemetry Processing & Push-To HUD Rendering
   ========================================================================== */

function handleTelemetryMessage(msg) {
  state.telemetry = {
    solved: Boolean(msg.solved),
    ra: Number(msg.ra),
    dec: Number(msg.dec),
    roll: Number.isFinite(msg.roll) ? msg.roll : 0,
    stars: Number.isFinite(msg.stars) ? msg.stars : 0,
    solve_ms: Number.isFinite(msg.solve_ms) ? msg.solve_ms : 0,
    exposure_ms: Number.isFinite(msg.exposure_ms) ? msg.exposure_ms : state.config.camera.exposure_ms,
    gain: Number.isFinite(msg.gain) ? msg.gain : state.config.camera.gain,
    fov_deg: Number.isFinite(msg.fov_deg) ? msg.fov_deg : null,
    camera_profile: msg.camera_profile || null,
    mode: msg.mode || (state.fsm === AppState.SIMULATING ? 'sim' : 'live'),
    receivedAt: Date.now(),
  };
  if (!state.cameraProfile.busy && (msg.camera_profile === 'fov60' || msg.camera_profile === 'fov77')) {
    state.cameraProfile.active = msg.camera_profile;
    if (Number.isFinite(msg.fov_deg)) {
      state.cameraProfile.fovDeg = msg.fov_deg;
    } else {
      state.cameraProfile.fovDeg = msg.camera_profile === 'fov77' ? 77 : 60;
    }
    renderCameraProfile();
  }
  if (msg.preview_frame || msg.solver_debug) {
    handleLivePreviewTelemetry(msg);
  }
  renderPushToHud();
}

function getRawSolvedAltAz(now = new Date()) {
  if (!state.telemetry || !state.telemetry.solved) return null;
  if (!Number.isFinite(state.telemetry.ra) || !Number.isFinite(state.telemetry.dec)) return null;
  return raDecToAltAz(
    state.telemetry.ra,
    state.telemetry.dec,
    state.config.location.lat,
    state.config.location.lon,
    now
  );
}

function renderPushToHud() {
  const now = new Date();
  const { lat, lon } = state.config.location;

  // Target info & Alt/Az
  let targetAltAz = null;
  if (state.activeTarget) {
    const t = state.activeTarget;
    dom['target-title'].textContent = `${t.name} · ${t.commonName}`;
    dom['target-meta'].textContent = `${t.type} · ${t.constellation} · Mag ${t.mag.toFixed(1)}`;
    targetAltAz = raDecToAltAz(t.ra, t.dec, lat, lon, now);
    dom['target-alt-val'].textContent = formatDeg(targetAltAz.alt, 1);
    dom['target-az-val'].textContent = formatDeg(targetAltAz.az, 1);
    dom['target-horizon-warn'].classList.toggle('hidden', targetAltAz.alt >= 0);
  }

  // Calibration status
  const offset = state.config.offset;
  dom['telemetry-cal-badge'].classList.toggle('hidden', !offset);
  dom['btn-align-reset'].disabled = !offset;
  if (offset) {
    dom['align-status-text'].textContent = `SYNC: ${offset.starName || '1-STELLA'}`;
    dom['align-desc'].textContent = `Offset attivo: ΔAz ${formatDegArcmin(offset.dAz, true)} · ΔAlt ${formatDegArcmin(offset.dAlt, true)}`;
  } else {
    dom['align-status-text'].textContent = 'NON ALLINEATO';
    dom['align-desc'].textContent = 'Centra l\'oggetto attivo nell\'oculare principale e premi Allinea per sincronizzare il cercatore.';
  }

  // Solver strip
  if (state.telemetry) {
    dom['solver-stars'].textContent = String(state.telemetry.stars);
    dom['solver-ms'].textContent = `${Math.round(state.telemetry.solve_ms)} ms`;
    dom['solver-exp'].textContent = `${Math.round(state.telemetry.exposure_ms)} ms`;
    dom['solver-mode'].textContent = String(state.telemetry.mode).toUpperCase();
  } else {
    dom['solver-stars'].textContent = '--';
    dom['solver-ms'].textContent = '-- ms';
    dom['solver-exp'].textContent = '-- ms';
    dom['solver-mode'].textContent = '--';
  }

  const rawAltAz = getRawSolvedAltAz(now);
  if (!rawAltAz) {
    dom['tele-ra'].textContent = '--h --m --s';
    dom['tele-dec'].textContent = "--° --' --\"";
    dom['tele-alt'].textContent = '--.-°';
    dom['tele-az'].textContent = '--.-°';
    dom['total-sep-val'].textContent = "--° --'";
    dom['summary-daz'].textContent = "--° --'";
    dom['summary-dalt'].textContent = "--° --'";
    dom['reticle-status-text'].textContent = state.telemetry && !state.telemetry.solved ? 'NO SOLVE' : 'IN ATTESA';
    dom['reticle-box'].classList.remove('on-target');
    clearArrows();
    return;
  }

  const scopeAltAz = applyAlignmentOffset(rawAltAz, offset);
  const calibratedEq = offset
    ? altAzToRaDec(scopeAltAz.alt, scopeAltAz.az, lat, lon, now)
    : { ra: state.telemetry.ra, dec: state.telemetry.dec };

  dom['tele-ra'].textContent = formatRA(calibratedEq.ra);
  dom['tele-dec'].textContent = formatDec(calibratedEq.dec);
  dom['tele-alt'].textContent = formatDeg(scopeAltAz.alt, 2);
  dom['tele-az'].textContent = formatDeg(scopeAltAz.az, 2);

  if (!targetAltAz) return;

  const dAzVal = deltaAz(scopeAltAz.az, targetAltAz.az);
  const dAltVal = deltaAlt(scopeAltAz.alt, targetAltAz.alt);
  const sep = angularSeparation(scopeAltAz.az, scopeAltAz.alt, targetAltAz.az, targetAltAz.alt);

  dom['total-sep-val'].textContent = formatDegArcmin(sep, false);
  dom['summary-daz'].textContent = formatDegArcmin(dAzVal, true);
  dom['summary-dalt'].textContent = formatDegArcmin(dAltVal, true);

  // Directional arrows threshold (0.25° per axis)
  const axisTol = 0.25;
  const needUp = dAltVal > axisTol;
  const needDown = dAltVal < -axisTol;
  const needRight = dAzVal > axisTol;
  const needLeft = dAzVal < -axisTol;

  dom['arrow-up'].classList.toggle('active', needUp);
  dom['arrow-down'].classList.toggle('active', needDown);
  dom['arrow-right'].classList.toggle('active', needRight);
  dom['arrow-left'].classList.toggle('active', needLeft);

  dom['delta-alt-up'].textContent = needUp ? formatDegArcmin(Math.abs(dAltVal)) : 'OK';
  dom['delta-alt-down'].textContent = needDown ? formatDegArcmin(Math.abs(dAltVal)) : 'OK';
  dom['delta-az-right'].textContent = needRight ? formatDegArcmin(Math.abs(dAzVal)) : 'OK';
  dom['delta-az-left'].textContent = needLeft ? formatDegArcmin(Math.abs(dAzVal)) : 'OK';

  // Reticle dot mapping (center 80,80; max radius 64px at >= 15° offset)
  const scaleDeg = 15;
  let nx = clamp(dAzVal / scaleDeg, -1, 1);
  let ny = clamp(-dAltVal / scaleDeg, -1, 1);
  const mag = Math.hypot(nx, ny);
  if (mag > 1) {
    nx /= mag;
    ny /= mag;
  }
  dom['reticle-target-dot'].setAttribute('cx', (80 + nx * 62).toFixed(1));
  dom['reticle-target-dot'].setAttribute('cy', (80 + ny * 62).toFixed(1));

  const onTarget = sep < ON_TARGET_THRESHOLD_DEG;
  dom['reticle-box'].classList.toggle('on-target', onTarget);
  dom['reticle-status-text'].textContent = onTarget
    ? 'IN TARGET'
    : formatDegArcmin(sep, false);
}

function clearArrows() {
  for (const id of ['arrow-up', 'arrow-down', 'arrow-left', 'arrow-right']) {
    dom[id].classList.remove('active');
  }
  dom['delta-alt-up'].textContent = '--';
  dom['delta-alt-down'].textContent = '--';
  dom['delta-az-left'].textContent = '--';
  dom['delta-az-right'].textContent = '--';
  dom['reticle-target-dot'].setAttribute('cx', '80');
  dom['reticle-target-dot'].setAttribute('cy', '80');
}

/* ==========================================================================
   1-Star Digital Calibration (Offset Sync)
   ========================================================================== */

function performOneStarAlign() {
  const prevState = state.fsm;
  if (prevState !== AppState.LIVE && prevState !== AppState.SIMULATING) {
    showStatusBanner({
      loading: false,
      title: 'Allineamento non disponibile',
      detail: 'Attiva prima la connessione LIVE al Raspberry Pi o il Simulatore Interno per leggere la posizione del cercatore.',
      showRetry: false,
      showSim: true,
    });
    return;
  }
  const now = new Date();
  const rawAltAz = getRawSolvedAltAz(now);
  if (!rawAltAz || !state.activeTarget) {
    showStatusBanner({
      loading: false,
      title: 'Nessuna soluzione Plate Solver valida',
      detail: 'Attendi che il plate solver risolva il campo stellare prima di eseguire Allinea (1-Stella).',
      showRetry: false,
      showSim: false,
    });
    return;
  }

  transitionTo(AppState.ALIGNING, { target: state.activeTarget.name });
  const targetAltAz = raDecToAltAz(
    state.activeTarget.ra,
    state.activeTarget.dec,
    state.config.location.lat,
    state.config.location.lon,
    now
  );

  const offset = computeAlignmentOffset(rawAltAz, targetAltAz, state.activeTarget.name);
  state.config.offset = saveOffset(offset);
  transitionTo(prevState, { alignedTo: state.activeTarget.name });
  renderPushToHud();
}

function resetAlignmentOffset() {
  state.config.offset = saveOffset(null);
  renderPushToHud();
}

/* ==========================================================================
   Catalog Filtering & Rendering
   ========================================================================== */

function refreshCatalogData() {
  state.catalog = getAllCatalogObjects(new Date());
}

function pickInitialTarget() {
  refreshCatalogData();
  const now = new Date();
  const { lat, lon } = state.config.location;
  const preferredIds = ['M42', 'M31', 'M45', 'M13', 'JUPITER', 'HIP11767'];
  for (const id of preferredIds) {
    const obj = state.catalog.find((o) => o.id === id);
    if (obj) {
      const pos = raDecToAltAz(obj.ra, obj.dec, lat, lon, now);
      if (pos.alt > 10) {
        state.activeTarget = obj;
        return;
      }
    }
  }
  state.activeTarget = state.catalog.find((o) => o.id === 'HIP11767') || state.catalog[0];
}

function renderCatalogList() {
  const now = new Date();
  const { lat, lon } = state.config.location;
  const q = state.catalogQuery.trim().toLowerCase();
  const cat = state.catalogFilter;
  const aboveOnly = state.aboveHorizonOnly;

  const enriched = [];
  for (const obj of state.catalog) {
    if (cat !== 'Tutti' && obj.category !== cat) continue;
    if (q) {
      const hay = `${obj.id} ${obj.name} ${obj.commonName} ${obj.constellation} ${obj.type}`.toLowerCase();
      if (!hay.includes(q)) continue;
    }
    const pos = raDecToAltAz(obj.ra, obj.dec, lat, lon, now);
    if (aboveOnly && pos.alt <= 0) continue;
    enriched.push({ obj, alt: pos.alt, az: pos.az });
  }

  // Sort: highest altitude first when above-horizon filter is on, else preserve catalog order
  if (aboveOnly && !q) {
    enriched.sort((a, b) => b.alt - a.alt);
  }

  dom['catalog-count'].textContent = `${enriched.length} oggetti`;

  const frag = document.createDocumentFragment();
  if (enriched.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'card';
    empty.textContent = 'Nessun oggetto trovato con i filtri attuali. Prova a disattivare "Solo sopra l\'orizzonte" o cambia ricerca.';
    frag.appendChild(empty);
  } else {
    for (const item of enriched) {
      const { obj, alt, az } = item;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'catalog-item';
      if (state.activeTarget && state.activeTarget.id === obj.id) {
        btn.classList.add('selected');
      }
      if (alt <= 0) {
        btn.classList.add('below-horizon');
      }

      const main = document.createElement('div');
      main.className = 'cat-main';

      const titleRow = document.createElement('div');
      titleRow.className = 'cat-title-row';

      const idSpan = document.createElement('span');
      idSpan.className = 'cat-id';
      idSpan.textContent = obj.name;

      const nameSpan = document.createElement('span');
      nameSpan.className = 'cat-name';
      nameSpan.textContent = obj.commonName;

      titleRow.append(idSpan, nameSpan);

      const sub = document.createElement('div');
      sub.className = 'cat-sub';
      sub.textContent = `${obj.type} · ${obj.constellation} · Mag ${obj.mag.toFixed(1)}`;

      main.append(titleRow, sub);

      const altaz = document.createElement('div');
      altaz.className = 'cat-altaz';
      const altStrong = document.createElement('strong');
      altStrong.textContent = `Alt ${alt.toFixed(1)}°`;
      const azSpan = document.createElement('span');
      azSpan.textContent = `Az ${az.toFixed(0)}°`;
      altaz.append(altStrong, azSpan);

      btn.append(main, altaz);
      btn.addEventListener('click', () => {
        state.activeTarget = obj;
        switchView('view-pushto');
        renderPushToHud();
        renderCatalogList();
      });

      frag.appendChild(btn);
    }
  }

  dom['catalog-list'].replaceChildren(frag);
}

/* ==========================================================================
   GPS & Manual Location
   ========================================================================== */

function acquireGpsLocation() {
  const fb = dom['gps-feedback'];
  fb.classList.remove('hidden');

  if (!('geolocation' in navigator)) {
    fb.textContent = 'Errore GPS: Geolocation API non supportata da questo browser. Inserisci Lat/Lon manualmente.';
    dom['gps-status-badge'].textContent = 'NON SUPP.';
    return;
  }

  dom['btn-gps-acquire'].disabled = true;
  dom['gps-status-badge'].textContent = 'RICERCA...';
  fb.textContent = 'Acquisizione posizione GPS in corso...';

  navigator.geolocation.getCurrentPosition(
    (pos) => {
      const lat = Number(pos.coords.latitude.toFixed(5));
      const lon = Number(pos.coords.longitude.toFixed(5));
      state.config.location = saveLocation(lat, lon, 'gps');
      dom['input-lat'].value = String(lat);
      dom['input-lon'].value = String(lon);
      dom['gps-status-badge'].textContent = 'GPS OK';
      fb.textContent = `Posizione GPS acquisita (±${Math.round(pos.coords.accuracy)} m).`;
      dom['btn-gps-acquire'].disabled = false;
      sendLocationPacket();
      renderPushToHud();
      renderCatalogList();
    },
    (err) => {
      let reason = 'Errore sconosciuto.';
      if (err.code === 1) {
        reason = window.isSecureContext === false
          ? `Contesto HTTP non sicuro: apri la PWA in HTTPS (https://${window.location.host}/) per usare il GPS.`
          : 'Permesso GPS negato dall\'utente o contesto non HTTPS.';
      }
      else if (err.code === 2) reason = 'Segnale GPS/posizione non disponibile.';
      else if (err.code === 3) reason = 'Timeout acquisizione GPS (10s).';

      const cached = state.config.location;
      const hasSaved = cached && (cached.source === 'gps' || cached.source === 'manual');
      if (hasSaved) {
        dom['gps-status-badge'].textContent = 'CACHE OK';
        fb.textContent = `GPS non disponibile (${reason}) — uso ultime coordinate salvate (${cached.lat.toFixed(4)}°, ${cached.lon.toFixed(4)}°).`;
        sendLocationPacket();
      } else {
        dom['gps-status-badge'].textContent = 'ERRORE GPS';
        fb.textContent = `Acquisizione GPS fallita: ${reason} Puoi inserire le coordinate manualmente qui sopra.`;
      }
      dom['btn-gps-acquire'].disabled = false;
    },
    { enableHighAccuracy: true, timeout: 10000, maximumAge: 30000 }
  );
}

function applyManualLocation() {
  const lat = Number(dom['input-lat'].value);
  const lon = Number(dom['input-lon'].value);
  const fb = dom['gps-feedback'];
  fb.classList.remove('hidden');

  if (!Number.isFinite(lat) || lat < -90 || lat > 90 || !Number.isFinite(lon) || lon < -180 || lon > 180) {
    fb.textContent = 'Coordinate non valide: Latitudine deve essere tra -90 e +90, Longitudine tra -180 e +180.';
    return;
  }

  state.config.location = saveLocation(lat, lon, 'manual');
  dom['gps-status-badge'].textContent = 'MANUALE';
  const sent = sendLocationPacket();
  fb.textContent = sent
    ? 'Posizione salvata e inviata al Raspberry Pi (SET_LOCATION).'
    : 'Posizione salvata localmente (verrà inviata alla prossima connessione Pi).';
  renderPushToHud();
  renderCatalogList();
}

/* ==========================================================================
   Raspberry Pi Connectivity & OTA Maintenance (Field Hotspot vs Wi-Fi Client)
   ========================================================================== */

function getApiBaseUrl() {
  const wsUrl = getEffectiveWsUrl();
  try {
    const parsed = new URL(wsUrl);
    const proto = parsed.protocol === 'wss:' ? 'https:' : 'http:';
    return `${proto}//${parsed.host}`;
  } catch {
    return window.location.origin;
  }
}

async function apiFetchJson(path, options = {}, timeoutMs = 15000) {
  const base = getApiBaseUrl();
  const url = `${base}${path}`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const resp = await fetch(url, {
      ...options,
      signal: controller.signal,
      headers: {
        Accept: 'application/json',
        ...(options.body ? { 'Content-Type': 'application/json' } : {}),
        ...(options.headers || {}),
      },
    });

    let data = null;
    try {
      data = await resp.json();
    } catch {
      data = null;
    }

    if (!resp.ok) {
      const serverMsg = (data && (data.error || data.message)) || `HTTP ${resp.status}`;
      throw new Error(`Errore HTTP ${resp.status}: ${serverMsg}`);
    }
    if (!data || typeof data !== 'object') {
      throw new Error('Risposta JSON non valida dal Raspberry Pi.');
    }
    return data;
  } catch (err) {
    if (err && err.name === 'AbortError') {
      throw new Error(`Timeout risposta dal Raspberry Pi (${Math.round(timeoutMs / 1000)}s) su ${path}.`);
    }
    if (err instanceof TypeError) {
      throw new Error(`Raspberry Pi non raggiungibile (${base}). Verifica la connessione Wi-Fi o il certificato HTTPS.`);
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

function setNetFeedback(message, isError = false) {
  const fb = dom['net-feedback'];
  if (!fb) return;
  if (!message) {
    fb.classList.add('hidden');
    fb.classList.remove('is-error');
    fb.textContent = '';
    return;
  }
  fb.textContent = message;
  fb.classList.remove('hidden');
  fb.classList.toggle('is-error', Boolean(isError));
}

function setNetworkControlsBusy(busy) {
  state.network.busy = busy;
  if (dom['btn-wifi-scan']) dom['btn-wifi-scan'].disabled = busy;
  if (dom['btn-net-refresh']) dom['btn-net-refresh'].disabled = busy;
  if (dom['btn-wifi-connect']) dom['btn-wifi-connect'].disabled = busy;
  if (dom['btn-net-hotspot']) dom['btn-net-hotspot'].disabled = busy;
  if (dom['btn-sys-update']) {
    dom['btn-sys-update'].disabled = busy || !state.network.online;
  }
}

function setNetworkTab(tab, { userInitiated = false, autoScan = false } = {}) {
  const target = tab === 'casa' ? 'casa' : 'campo';
  state.network.activeTab = target;
  if (userInitiated) state.network.userPickedTab = true;

  const isCampo = target === 'campo';
  if (dom['btn-tab-campo']) {
    dom['btn-tab-campo'].classList.toggle('active', isCampo);
    dom['btn-tab-campo'].setAttribute('aria-selected', String(isCampo));
  }
  if (dom['btn-tab-casa']) {
    dom['btn-tab-casa'].classList.toggle('active', !isCampo);
    dom['btn-tab-casa'].classList.toggle('is-casa', !isCampo);
    dom['btn-tab-casa'].setAttribute('aria-selected', String(!isCampo));
  }
  if (dom['panel-net-campo']) dom['panel-net-campo'].classList.toggle('hidden', !isCampo);
  if (dom['panel-net-casa']) dom['panel-net-casa'].classList.toggle('hidden', isCampo);

  if (!isCampo && autoScan && state.network.scannedNetworks.length === 0 && !state.network.busy) {
    scanWifiNetworks();
  }
}

function renderNetworkStatus() {
  const net = state.network;
  if (!dom['net-mode-badge']) return;

  // 1. Persistent Header Status Pill
  if (dom['btn-header-net-pill'] && dom['header-net-pill-text']) {
    const pill = dom['btn-header-net-pill'];
    pill.classList.remove('mode-campo', 'mode-casa', 'mode-offline');
    if (net.mode === 'client') {
      pill.classList.add('mode-casa');
      dom['header-net-pill-text'].textContent = `CASA · ${net.ssid || 'Wi-Fi'}`;
    } else if (net.mode === 'hotspot') {
      pill.classList.add('mode-campo');
      dom['header-net-pill-text'].textContent = 'CAMPO · Hotspot';
    } else {
      pill.classList.add('mode-offline');
      dom['header-net-pill-text'].textContent = net.mode === 'offline' ? 'RETE · Offline' : 'CAMPO · Hotspot';
    }
  }

  // Auto-select matching tab on first load before user manually taps a tab
  if (!net.userPickedTab && (net.mode === 'hotspot' || net.mode === 'client')) {
    setNetworkTab(net.mode === 'client' ? 'casa' : 'campo', { userInitiated: false, autoScan: false });
  }

  // 2. Card Header Badge
  dom['net-mode-badge'].classList.remove('is-amber');
  if (net.mode === 'hotspot') {
    dom['net-mode-badge'].textContent = 'CAMPO · AP';
  } else if (net.mode === 'client') {
    dom['net-mode-badge'].textContent = 'CASA · WI-FI';
    dom['net-mode-badge'].classList.add('is-amber');
  } else if (net.mode === 'offline') {
    dom['net-mode-badge'].textContent = 'OFFLINE';
  } else {
    dom['net-mode-badge'].textContent = 'VERIFICA...';
  }

  // 3. CAMPO (Hotspot) Panel
  if (dom['net-campo-title'] && dom['net-campo-badge'] && dom['net-campo-meta']) {
    if (net.mode === 'hotspot') {
      dom['net-campo-title'].textContent = `Access Point ${net.ssid || net.apSsid}`;
      dom['net-campo-badge'].textContent = 'ATTIVO';
      dom['net-campo-meta'].textContent =
        `Modalità Campo attiva su ${net.ip || net.apIp}. Nessuna connessione Internet richiesta sotto le stelle.`;
    } else {
      dom['net-campo-title'].textContent = `Access Point ${net.apSsid}`;
      dom['net-campo-badge'].textContent = 'IN STANDBY';
      dom['net-campo-meta'].textContent =
        `Il Raspberry Pi è attualmente su "${net.ssid || 'rete esterna'}". Premi il pulsante qui sotto per tornare offline sul campo.`;
    }
  }
  if (dom['btn-net-hotspot']) {
    dom['btn-net-hotspot'].classList.toggle('hidden', net.mode === 'hotspot');
  }

  // 4. CASA / AGGIORNA (Wi-Fi) Panel
  if (net.mode === 'client') {
    dom['net-status-title'].textContent = `Connesso a ${net.ssid || 'Wi-Fi'}`;
    dom['net-status-meta'].textContent =
      `IP: ${net.ip || 'assegnazione...'} · Indirizzo locale: https://starfinder.local/`;
  } else if (net.mode === 'hotspot') {
    dom['net-status-title'].textContent = 'Nessun Wi-Fi esterno connesso';
    dom['net-status-meta'].textContent =
      'Seleziona una rete Wi-Fi qui sotto per collegare il Raspberry Pi a casa o all\'hotspot dello smartphone.';
  } else {
    dom['net-status-title'].textContent = 'Rete Wi-Fi non attiva';
    dom['net-status-meta'].textContent =
      'Avvia una scansione per collegare il Raspberry Pi a una rete Wi-Fi oppure attiva la Modalità Campo.';
  }

  dom['net-online-badge'].textContent = net.online ? 'INTERNET OK' : 'OFFLINE';
  dom['net-online-badge'].classList.toggle('is-amber', Boolean(net.online));

  // Show Update button ONLY when Pi has Internet; otherwise show explicit guidance message
  if (dom['btn-sys-update']) {
    dom['btn-sys-update'].classList.toggle('hidden', !net.online);
    dom['btn-sys-update'].disabled = net.busy || !net.online;
  }
  if (dom['sys-update-offline-msg']) {
    dom['sys-update-offline-msg'].classList.toggle('hidden', Boolean(net.online));
  }
}

async function refreshNetworkStatus({ silent = false } = {}) {
  if (!dom['net-mode-badge']) return;
  if (!silent) {
    dom['net-mode-badge'].textContent = 'CARICO...';
    setNetFeedback('Lettura stato rete dal Raspberry Pi...');
    setNetworkControlsBusy(true);
  }
  try {
    const data = await apiFetchJson('/api/network/status', { method: 'GET' }, 8000);
    state.network.mode = data.mode || 'offline';
    state.network.ssid = data.ssid || '';
    state.network.ip = data.ip || '';
    state.network.online = Boolean(data.online);
    state.network.apSsid = data.ap_ssid || 'StarFinder-AP';
    state.network.apIp = data.ap_ip || '192.168.4.1';
    renderNetworkStatus();
    if (!silent) {
      setNetFeedback(
        state.network.online
          ? `Connessione Internet verificata (${state.network.ssid || state.network.ip}). Aggiornamenti abilitati.`
          : `Stato aggiornato: ${state.network.mode === 'hotspot' ? 'Modalità Campo (Hotspot)' : 'Modalità Client'} (${state.network.ip || 'nessun IP'}).`
      );
    }
  } catch (err) {
    if (!silent) {
      dom['net-mode-badge'].textContent = 'ERRORE';
      setNetFeedback(`Impossibile leggere lo stato di rete: ${err.message}`, true);
    }
  } finally {
    if (!silent) {
      setNetworkControlsBusy(false);
    }
  }
}

function renderWifiList(networks) {
  const listEl = dom['wifi-list'];
  if (!listEl) return;
  listEl.innerHTML = '';

  if (!Array.isArray(networks) || networks.length === 0) {
    listEl.classList.add('hidden');
    return;
  }

  const frag = document.createDocumentFragment();
  for (const net of networks) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'wifi-item' + (state.network.selectedSsid === net.ssid ? ' selected' : '');
    btn.setAttribute('role', 'option');
    btn.setAttribute('aria-selected', String(state.network.selectedSsid === net.ssid));

    const nameSpan = document.createElement('span');
    nameSpan.className = 'wifi-item-name';
    nameSpan.textContent = net.ssid;

    const metaSpan = document.createElement('span');
    metaSpan.className = 'wifi-item-meta';

    if (net.secured) {
      metaSpan.innerHTML =
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">' +
        '<rect x="3" y="11" width="18" height="11" rx="2" ry="2"></rect>' +
        '<path d="M7 11V7a5 5 0 0 1 10 0v4"></path>' +
        '</svg>';
    }

    const sigSpan = document.createElement('span');
    sigSpan.textContent = `${net.signal}%`;
    metaSpan.appendChild(sigSpan);

    btn.appendChild(nameSpan);
    btn.appendChild(metaSpan);

    btn.addEventListener('click', () => {
      state.network.selectedSsid = net.ssid;
      if (dom['input-wifi-ssid']) dom['input-wifi-ssid'].value = net.ssid;
      renderWifiList(state.network.scannedNetworks);
      if (dom['input-wifi-pass']) dom['input-wifi-pass'].focus();
    });

    frag.appendChild(btn);
  }

  listEl.appendChild(frag);
  listEl.classList.remove('hidden');
}

async function scanWifiNetworks() {
  setNetworkControlsBusy(true);
  setNetFeedback('Scansione reti Wi-Fi in corso (può richiedere alcuni secondi)...');
  try {
    const data = await apiFetchJson('/api/wifi/scan', { method: 'GET' }, 20000);
    const networks = Array.isArray(data.networks) ? data.networks : [];
    state.network.scannedNetworks = networks;
    renderWifiList(networks);
    if (networks.length === 0) {
      setNetFeedback('Nessuna rete Wi-Fi rilevata nelle vicinanze. Riprova o inserisci l\'SSID manualmente.');
    } else {
      setNetFeedback(`Trovate ${networks.length} reti Wi-Fi. Seleziona una rete dalla lista e inserisci la password.`);
    }
  } catch (err) {
    setNetFeedback(`Scansione Wi-Fi fallita: ${err.message}`, true);
  } finally {
    setNetworkControlsBusy(false);
  }
}

async function connectSelectedWifi() {
  const ssid = (dom['input-wifi-ssid']?.value || '').trim();
  const password = dom['input-wifi-pass']?.value || '';

  if (!ssid) {
    setNetFeedback('Seleziona una rete Wi-Fi dalla lista oppure inserisci il nome rete (SSID) prima di connettere.', true);
    return;
  }

  setNetworkControlsBusy(true);
  setNetFeedback(`Invio configurazione per "${ssid}" al Raspberry Pi...`);
  try {
    const data = await apiFetchJson(
      '/api/wifi/connect',
      {
        method: 'POST',
        body: JSON.stringify({ ssid, password }),
      },
      12000
    );
    const nextUrl = data.next_url || 'https://starfinder.local/';
    const fallbackSec = data.fallback_timeout_s || 30;
    const guidance =
      data.message ||
      `Il Raspberry Pi si sta collegando a ${ssid}. Ricollega il telefono alla stessa rete Wi-Fi e apri ${nextUrl}`;
    setNetFeedback(
      `${guidance} (Se la connessione non riesce entro ${fallbackSec}s, il Raspberry Pi riattiverà automaticamente l'hotspot ${state.network.apSsid} su ${state.network.apIp}.)`
    );
    if (dom['input-wifi-pass']) dom['input-wifi-pass'].value = '';
    setTimeout(() => {
      refreshNetworkStatus({ silent: true });
    }, 6000);
  } catch (err) {
    setNetFeedback(`Connessione Wi-Fi non avviata: ${err.message}`, true);
  } finally {
    setNetworkControlsBusy(false);
  }
}

async function switchToHotspotMode() {
  setNetworkControlsBusy(true);
  setNetFeedback(`Attivazione Modalità Campo (Hotspot ${state.network.apSsid}) in corso...`);
  try {
    const data = await apiFetchJson('/api/network/hotspot', { method: 'POST', body: '{}' }, 12000);
    setNetFeedback(
      data.message ||
        `Ritorno a Modalità Campo in corso. Collega il telefono al Wi-Fi ${state.network.apSsid} e apri https://${state.network.apIp}/`
    );
    setTimeout(() => {
      refreshNetworkStatus({ silent: true });
    }, 5000);
  } catch (err) {
    setNetFeedback(`Impossibile attivare la Modalità Campo: ${err.message}`, true);
  } finally {
    setNetworkControlsBusy(false);
  }
}

async function triggerSystemUpdate() {
  if (!state.network.online) {
    setNetFeedback('Connessione Internet assente. Collega prima il Raspberry Pi a una rete Wi-Fi in Modalità Manutenzione.', true);
    return;
  }

  setNetworkControlsBusy(true);
  setNetFeedback('Controllo e installazione aggiornamenti da GitHub in corso (non spegnere il Raspberry Pi)...');
  try {
    const data = await apiFetchJson('/api/system/update', { method: 'POST', body: '{}' }, 120000);
    if (data.status === 'up_to_date') {
      setNetFeedback(data.message || `StarFinder è già aggiornato (${data.revision || APP_VERSION}).`);
    } else if (data.status === 'updated') {
      setNetFeedback(
        `${data.message || 'Aggiornamento completato!'} Riavvio servizio in corso — ricarica la pagina tra 5 secondi.`
      );
      setTimeout(() => {
        window.location.reload();
      }, 6000);
    } else {
      setNetFeedback(data.message || 'Risposta aggiornamento ricevuta.');
    }
  } catch (err) {
    setNetFeedback(`Aggiornamento sistema fallito: ${err.message}`, true);
  } finally {
    setNetworkControlsBusy(false);
  }
}

/* ==========================================================================
   Multi-Optics Camera Profile (60° Standard vs 77° Wide LED IR)
   ========================================================================== */

function setOpticsFeedback(message, isError = false) {
  const fb = dom['optics-feedback'];
  if (!fb) return;
  if (!message) {
    fb.classList.add('hidden');
    fb.classList.remove('is-error');
    fb.textContent = '';
    return;
  }
  fb.textContent = message;
  fb.classList.remove('hidden');
  fb.classList.toggle('is-error', Boolean(isError));
}

function renderCameraProfile() {
  const { active, fovDeg, busy } = state.cameraProfile;
  const is60 = active !== 'fov77';
  if (dom['optics-fov-badge']) {
    dom['optics-fov-badge'].textContent = `${Math.round(Number(fovDeg) || (is60 ? 60 : 77))}°`;
  }
  if (dom['btn-optics-fov60']) {
    dom['btn-optics-fov60'].classList.toggle('active', is60);
    dom['btn-optics-fov60'].setAttribute('aria-pressed', String(is60));
    dom['btn-optics-fov60'].disabled = busy;
  }
  if (dom['btn-optics-fov77']) {
    dom['btn-optics-fov77'].classList.toggle('active', !is60);
    dom['btn-optics-fov77'].setAttribute('aria-pressed', String(!is60));
    dom['btn-optics-fov77'].disabled = busy;
  }
}

async function refreshCameraProfile({ silent = false } = {}) {
  if (!dom['btn-optics-fov60']) return;
  try {
    const data = await apiFetchJson('/api/camera/profile', { method: 'GET' }, 8000);
    if (data.active_profile === 'fov60' || data.active_profile === 'fov77') {
      state.cameraProfile.active = data.active_profile;
      state.cameraProfile.fovDeg = Number(data.fov_deg) || (data.active_profile === 'fov77' ? 77 : 60);
      renderCameraProfile();
      if (!silent) {
        setOpticsFeedback(`Ottica attiva: ${data.label} (FOV ${state.cameraProfile.fovDeg}°).`);
      }
    }
  } catch (err) {
    if (!silent) {
      setOpticsFeedback(`Impossibile leggere il profilo ottica: ${err.message}`, true);
    }
  }
}

async function selectCameraProfile(profileId) {
  if (state.cameraProfile.busy) return;
  const targetFov = profileId === 'fov77' ? 77 : 60;
  state.cameraProfile.busy = true;
  renderCameraProfile();
  if (dom['camera-sync-badge']) dom['camera-sync-badge'].textContent = 'CARICO DB...';
  setOpticsFeedback(`Caricamento database stellare FOV ${targetFov}° sul Raspberry Pi in corso...`);

  try {
    const data = await apiFetchJson(
      '/api/camera/profile',
      {
        method: 'POST',
        body: JSON.stringify({ profile: profileId }),
      },
      30000
    );
    state.cameraProfile.active = data.active_profile || profileId;
    state.cameraProfile.fovDeg = Number(data.fov_deg) || targetFov;
    if (dom['camera-sync-badge']) dom['camera-sync-badge'].textContent = `FOV ${state.cameraProfile.fovDeg}°`;
    setOpticsFeedback(
      `Ottica impostata: ${data.short_label || data.label} — Plate Solver attivo a FOV ${state.cameraProfile.fovDeg}°.`,
      false
    );
  } catch (err) {
    if (dom['camera-sync-badge']) dom['camera-sync-badge'].textContent = 'ERRORE';
    setOpticsFeedback(`Cambio ottica non riuscito: ${err.message}`, true);
  } finally {
    state.cameraProfile.busy = false;
    renderCameraProfile();
  }
}

/* ==========================================================================
   Live Camera Preview & Plate Solver Debug Overlay (Tab 3: Live)
   ========================================================================== */

function setLivePreviewEnabled(enabled) {
  const want = Boolean(enabled);
  state.live.previewRequested = want;
  const sent = sendWsJson({ type: 'set_preview', enabled: want });
  if (want) {
    if (state.fsm === AppState.SIMULATING) {
      if (dom['live-status-badge']) dom['live-status-badge'].textContent = 'SIMULATORE';
      if (dom['live-placeholder']) dom['live-placeholder'].classList.remove('hidden');
      if (dom['live-placeholder-text']) {
        dom['live-placeholder-text'].textContent =
          'Simulatore interno attivo nel browser: collegati al Raspberry Pi (anche in --simulate) per ricevere il flusso camera OV5647 e il debug del plate solver.';
      }
    } else if (!sent) {
      if (dom['live-status-badge']) dom['live-status-badge'].textContent = 'OFFLINE';
      if (dom['live-placeholder']) dom['live-placeholder'].classList.remove('hidden');
      if (dom['live-placeholder-text']) {
        dom['live-placeholder-text'].textContent =
          'Raspberry Pi non connesso via WebSocket: impossibile avviare il flusso Live.';
      }
    } else if (!state.live.lastFrame) {
      if (dom['live-status-badge']) dom['live-status-badge'].textContent = 'ATTESA FRAME...';
      if (dom['live-placeholder']) dom['live-placeholder'].classList.remove('hidden');
      if (dom['live-placeholder-text']) {
        dom['live-placeholder-text'].textContent = 'In attesa del primo fotogramma dalla camera OV5647...';
      }
    }
  }
}

function drawLiveOverlay(debug) {
  const canvas = dom['live-overlay-canvas'];
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  if (!state.live.showOverlay) return;

  // Optical center reticle
  const cx = w * 0.5;
  const cy = h * 0.5;
  ctx.save();
  ctx.strokeStyle = 'rgba(255, 30, 30, 0.45)';
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(cx - 14, cy);
  ctx.lineTo(cx + 14, cy);
  ctx.moveTo(cx, cy - 14);
  ctx.lineTo(cx, cy + 14);
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(cx, cy, 8, 0, Math.PI * 2);
  ctx.stroke();

  if (!debug) {
    ctx.restore();
    return;
  }

  const detected = Array.isArray(debug.detected_stars) ? debug.detected_stars : [];
  const matched = Array.isArray(debug.matched_stars) ? debug.matched_stars : [];
  const asterisms = Array.isArray(debug.matched_asterisms) ? debug.matched_asterisms : [];
  const matchedIdx = new Set(matched.map((s) => s.det_idx).filter((idx) => Number.isInteger(idx)));

  // 1. Detected (unmatched) stars: subtle dashed circles
  ctx.setLineDash([3, 3]);
  ctx.strokeStyle = 'rgba(255, 70, 70, 0.55)';
  ctx.lineWidth = 1.2;
  for (let i = 0; i < detected.length; i += 1) {
    if (matchedIdx.has(i)) continue;
    const sx = detected[i].x * w;
    const sy = detected[i].y * h;
    ctx.beginPath();
    ctx.arc(sx, sy, 6, 0, Math.PI * 2);
    ctx.stroke();
  }
  ctx.setLineDash([]);

  // 2. Matched asterism triangles
  ctx.strokeStyle = 'rgba(255, 30, 30, 0.85)';
  ctx.lineWidth = 1.6;
  for (const tri of asterisms) {
    if (!Array.isArray(tri) || tri.length < 3) continue;
    ctx.beginPath();
    ctx.moveTo(tri[0].x * w, tri[0].y * h);
    for (let k = 1; k < tri.length; k += 1) {
      ctx.lineTo(tri[k].x * w, tri[k].y * h);
    }
    ctx.closePath();
    ctx.stroke();
  }

  // 3. Confirmed inlier stars: bright solid rings + catalog name
  ctx.strokeStyle = '#ff2a2a';
  ctx.fillStyle = '#ff6b6b';
  ctx.lineWidth = 2;
  ctx.font = 'bold 11px monospace';
  for (let i = 0; i < matched.length; i += 1) {
    const m = matched[i];
    const sx = m.x * w;
    const sy = m.y * h;
    ctx.beginPath();
    ctx.arc(sx, sy, 9, 0, Math.PI * 2);
    ctx.stroke();
    if (m.name && i < 8) {
      ctx.fillText(String(m.name), Math.min(w - 60, sx + 11), Math.max(12, sy - 6));
    }
  }
  ctx.restore();
}

function handleLivePreviewTelemetry(msg) {
  if (state.live.frozen) return;

  if (msg.preview_frame) {
    state.live.lastFrame = msg.preview_frame;
    if (dom['live-preview-img']) {
      dom['live-preview-img'].src = msg.preview_frame;
      dom['live-preview-img'].classList.remove('hidden');
    }
    if (dom['live-placeholder']) {
      dom['live-placeholder'].classList.add('hidden');
    }
    if (dom['live-status-badge']) {
      dom['live-status-badge'].textContent = msg.mode === 'simulate' ? 'LIVE (SIM)' : 'LIVE';
    }
  }

  const dbg = msg.solver_debug || null;
  state.live.lastDebug = dbg;
  drawLiveOverlay(dbg);

  if (dbg && dbg.reasoning_steps) {
    const rs = dbg.reasoning_steps;
    if (dom['live-outcome-badge']) dom['live-outcome-badge'].textContent = rs.status || '--';
    if (dom['live-step-extract']) {
      dom['live-step-extract'].textContent = `${rs.detected_count ?? 0} stelle (${rs.extract_ms ?? 0} ms)`;
    }
    if (dom['live-step-match']) {
      dom['live-step-match'].textContent =
        `${rs.inliers ?? 0}/${rs.min_inliers ?? 6} inliers (${rs.candidates_tested ?? 0} cand. · ${rs.solve_ms ?? 0} ms)`;
    }
    if (dom['live-step-imu']) {
      const rate = Number.isFinite(msg.slew_rate_dps) ? `${msg.slew_rate_dps.toFixed(1)} °/s` : '0.0 °/s';
      dom['live-step-imu'].textContent = msg.slewing ? `SLEWING (${rate})` : `OK (${rate})`;
    }
    if (dom['live-step-outcome']) {
      const rmseTxt = Number.isFinite(rs.rmse_arcmin) ? ` · RMSE ${rs.rmse_arcmin}'` : '';
      dom['live-step-outcome'].textContent = `${rs.status || '--'}${rmseTxt}`;
    }
    if (dom['live-reason-text']) {
      const expTxt = Number.isFinite(msg.exposure_ms) ? `Exp ${msg.exposure_ms}ms · Gain ${msg.gain}×` : '';
      dom['live-reason-text'].textContent = `${rs.reason || 'In attesa...'}${expTxt ? ` (${expTxt})` : ''}`;
    }
  }
}

/* ==========================================================================
   Navigation & UI Event Bindings
   ========================================================================== */

function switchView(viewId) {
  const prevView = state.activeView;
  state.activeView = viewId;
  document.querySelectorAll('.view').forEach((sec) => {
    sec.classList.toggle('active', sec.id === viewId);
  });
  document.querySelectorAll('.nav-item').forEach((btn) => {
    const active = btn.dataset.view === viewId;
    btn.classList.toggle('active', active);
    if (active) btn.setAttribute('aria-current', 'page');
    else btn.removeAttribute('aria-current');
  });

  if (prevView === 'view-live' && viewId !== 'view-live') {
    setLivePreviewEnabled(false);
  }
  if (viewId === 'view-live') {
    setLivePreviewEnabled(true);
  } else if (viewId === 'view-catalog') {
    refreshCatalogData();
    renderCatalogList();
  } else if (viewId === 'view-setup') {
    refreshNetworkStatus({ silent: true });
    refreshCameraProfile({ silent: true });
  }
}

function bindEvents() {
  // Bottom Nav
  document.querySelectorAll('.nav-item').forEach((btn) => {
    btn.addEventListener('click', () => switchView(btn.dataset.view));
  });

  // Quick Catalog Jump
  dom['btn-change-target'].addEventListener('click', () => switchView('view-catalog'));

  // Header Dimmer Quick Cycle (100 -> 60 -> 35 -> 15 -> 100)
  dom['btn-header-dimmer'].addEventListener('click', () => {
    const cur = state.config.brightness;
    const next = cur > 70 ? 60 : cur > 40 ? 35 : cur > 20 ? 15 : 100;
    applyBrightness(next);
    saveBrightness(next);
  });

  // Banner Retry / Simulator
  dom['btn-banner-retry'].addEventListener('click', () => {
    transitionTo(AppState.RECOVERY, { detail: 'Nuovo tentativo di connessione WebSocket...' });
    connectWebSocket();
  });
  dom['btn-banner-sim'].addEventListener('click', () => startSimulator());

  // 1-Star Calibration
  dom['btn-align-sync'].addEventListener('click', performOneStarAlign);
  dom['btn-align-reset'].addEventListener('click', resetAlignmentOffset);

  // Simulator Slew Pad
  document.querySelectorAll('[data-sim-step]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.simStepDeg = Number(btn.dataset.simStep);
      document.querySelectorAll('[data-sim-step]').forEach((b) => b.classList.toggle('active', b === btn));
    });
  });
  dom['btn-sim-up'].addEventListener('click', () => nudgeSimulator(0, state.simStepDeg));
  dom['btn-sim-down'].addEventListener('click', () => nudgeSimulator(0, -state.simStepDeg));
  dom['btn-sim-left'].addEventListener('click', () => nudgeSimulator(-state.simStepDeg, 0));
  dom['btn-sim-right'].addEventListener('click', () => nudgeSimulator(state.simStepDeg, 0));
  dom['btn-sim-auto'].addEventListener('click', startSimAutoSlew);

  // Catalog Search, Filters & Horizon Toggle
  dom['catalog-search'].addEventListener('input', (e) => {
    state.catalogQuery = e.target.value;
    renderCatalogList();
  });
  dom['catalog-filters'].addEventListener('click', (e) => {
    const btn = e.target.closest('[data-cat]');
    if (!btn) return;
    state.catalogFilter = btn.dataset.cat;
    dom['catalog-filters'].querySelectorAll('.chip-btn').forEach((b) => b.classList.toggle('active', b === btn));
    renderCatalogList();
  });
  dom['toggle-above-horizon'].addEventListener('change', (e) => {
    state.aboveHorizonOnly = e.target.checked;
    renderCatalogList();
  });

  // Setup: Simulator Toggle & Extra Buttons
  dom['toggle-sim-mode'].addEventListener('change', (e) => {
    if (e.target.checked) {
      startSimulator();
    } else {
      stopSimulator();
      transitionTo(AppState.IDLE);
      state.telemetry = null;
      renderPushToHud();
    }
  });
  dom['btn-sim-inject-offset'].addEventListener('click', () => {
    state.simMechanicalBiasAz = 2.0;
    state.simMechanicalBiasAlt = -1.5;
    emitSimulatedTelemetry();
    switchView('view-pushto');
  });
  dom['btn-sim-jump-near'].addEventListener('click', () => {
    if (!state.activeTarget) return;
    const tgt = raDecToAltAz(
      state.activeTarget.ra,
      state.activeTarget.dec,
      state.config.location.lat,
      state.config.location.lon,
      new Date()
    );
    state.simScopeAlt = clamp(tgt.alt - 2.2, 1, 88);
    state.simScopeAz = normalizeDeg(tgt.az - 3.1);
    emitSimulatedTelemetry();
    switchView('view-pushto');
  });

  if (dom['btn-optics-fov60']) {
    dom['btn-optics-fov60'].addEventListener('click', () => selectCameraProfile('fov60'));
  }
  if (dom['btn-optics-fov77']) {
    dom['btn-optics-fov77'].addEventListener('click', () => selectCameraProfile('fov77'));
  }

  // Setup: Camera Sliders (debounced WebSocket SET_CAMERA)
  const onCameraSlider = () => {
    const exposure_ms = Number(dom['slider-exposure'].value);
    const gain = Number(dom['slider-gain'].value);
    const threshold_sigma = Number(dom['slider-sigma'].value);

    dom['val-exposure'].textContent = `${exposure_ms} ms`;
    dom['val-gain'].textContent = `${gain.toFixed(1)}×`;
    dom['val-sigma'].textContent = `${threshold_sigma.toFixed(1)} σ`;

    state.config.camera = saveCamera({ exposure_ms, gain, threshold_sigma });
    dom['camera-sync-badge'].textContent = 'INVIO...';

    if (state.cameraDebounceTimer) clearTimeout(state.cameraDebounceTimer);
    state.cameraDebounceTimer = setTimeout(() => {
      sendCameraPacket();
    }, 250);
  };
  dom['slider-exposure'].addEventListener('input', onCameraSlider);
  dom['slider-gain'].addEventListener('input', onCameraSlider);
  dom['slider-sigma'].addEventListener('input', onCameraSlider);

  // Setup: GPS & Manual Location
  dom['btn-gps-acquire'].addEventListener('click', acquireGpsLocation);
  dom['btn-loc-apply'].addEventListener('click', applyManualLocation);

  // Setup: Brightness Slider
  dom['slider-brightness'].addEventListener('input', (e) => {
    applyBrightness(Number(e.target.value));
  });
  dom['slider-brightness'].addEventListener('change', (e) => {
    saveBrightness(Number(e.target.value));
  });

  // Setup: Wake Lock (Setup toggle + Header quick toggle + first tap & visibilitychange)
  if (dom['btn-header-wakelock']) {
    dom['btn-header-wakelock'].addEventListener('click', () => {
      const next = !state.config.wakeLockEnabled;
      state.config.wakeLockEnabled = next;
      if (dom['toggle-wakelock']) dom['toggle-wakelock'].checked = next;
      saveConfig(state.config);
      if (next) requestWakeLock();
      else releaseWakeLock();
    });
  }
  dom['toggle-wakelock'].addEventListener('change', (e) => {
    state.config.wakeLockEnabled = e.target.checked;
    saveConfig(state.config);
    if (e.target.checked) requestWakeLock();
    else releaseWakeLock();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && state.config.wakeLockEnabled) {
      requestWakeLock();
    }
  });
  bindFirstTapWakeLock();

  // Setup: WebSocket Controls
  dom['btn-ws-connect'].addEventListener('click', () => {
    const val = dom['input-ws-url'].value.trim();
    state.config.wsUrl = saveWsUrl(val);
    connectWebSocket();
  });
  dom['btn-ws-disconnect'].addEventListener('click', () => {
    stopSimulator();
    disconnectWebSocket(false);
  });

  // Setup: Connectivity & OTA Maintenance
  if (dom['btn-header-net-pill']) {
    dom['btn-header-net-pill'].addEventListener('click', () => {
      switchView('view-setup');
      if (dom['card-network']) {
        dom['card-network'].scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    });
  }
  if (dom['btn-tab-campo']) {
    dom['btn-tab-campo'].addEventListener('click', () => {
      setNetworkTab('campo', { userInitiated: true, autoScan: false });
    });
  }
  if (dom['btn-tab-casa']) {
    dom['btn-tab-casa'].addEventListener('click', () => {
      setNetworkTab('casa', { userInitiated: true, autoScan: true });
    });
  }
  if (dom['btn-wifi-scan']) dom['btn-wifi-scan'].addEventListener('click', scanWifiNetworks);
  if (dom['btn-net-refresh']) dom['btn-net-refresh'].addEventListener('click', () => refreshNetworkStatus({ silent: false }));
  if (dom['btn-wifi-connect']) dom['btn-wifi-connect'].addEventListener('click', connectSelectedWifi);
  if (dom['btn-net-hotspot']) dom['btn-net-hotspot'].addEventListener('click', switchToHotspotMode);
  if (dom['btn-sys-update']) dom['btn-sys-update'].addEventListener('click', triggerSystemUpdate);

  // Live Tab: Freeze, Overlay Toggle & Quick Exposure/Gain Sliders
  if (dom['btn-live-freeze']) {
    dom['btn-live-freeze'].addEventListener('click', () => {
      state.live.frozen = !state.live.frozen;
      if (dom['live-freeze-label']) {
        dom['live-freeze-label'].textContent = state.live.frozen ? 'Riprendi Live' : 'Congela Frame';
      }
      if (dom['live-status-badge']) {
        dom['live-status-badge'].textContent = state.live.frozen ? 'CONGELATO' : 'LIVE';
      }
    });
  }
  if (dom['btn-live-overlay-toggle']) {
    dom['btn-live-overlay-toggle'].addEventListener('click', () => {
      state.live.showOverlay = !state.live.showOverlay;
      if (dom['live-overlay-label']) {
        dom['live-overlay-label'].textContent = state.live.showOverlay ? 'Overlay: ON' : 'Overlay: OFF';
      }
      drawLiveOverlay(state.live.lastDebug);
    });
  }
  const onLiveQuickCamera = () => {
    const exp = Number(dom['live-slider-exposure'].value);
    const gain = Number(dom['live-slider-gain'].value);
    if (dom['live-val-exposure']) dom['live-val-exposure'].textContent = `${exp} ms`;
    if (dom['live-val-gain']) dom['live-val-gain'].textContent = `${gain.toFixed(1)}×`;
    if (dom['slider-exposure']) dom['slider-exposure'].value = String(exp);
    if (dom['val-exposure']) dom['val-exposure'].textContent = `${exp} ms`;
    if (dom['slider-gain']) dom['slider-gain'].value = String(gain);
    if (dom['val-gain']) dom['val-gain'].textContent = `${gain.toFixed(1)}×`;
    state.config.camera = saveCamera({
      exposure_ms: exp,
      gain,
      threshold_sigma: state.config.camera.threshold_sigma,
    });
    if (dom['live-cam-badge']) dom['live-cam-badge'].textContent = 'INVIO...';
    if (state.cameraDebounceTimer) clearTimeout(state.cameraDebounceTimer);
    state.cameraDebounceTimer = setTimeout(() => {
      const ok = sendCameraPacket();
      if (dom['live-cam-badge']) dom['live-cam-badge'].textContent = ok ? 'INVIATO' : 'SALVATO';
    }, 250);
  };
  if (dom['live-slider-exposure']) dom['live-slider-exposure'].addEventListener('input', onLiveQuickCamera);
  if (dom['live-slider-gain']) dom['live-slider-gain'].addEventListener('input', onLiveQuickCamera);

  window.addEventListener('pagehide', () => {
    if (state.live.previewRequested) {
      setLivePreviewEnabled(false);
    }
  });
}

/* ==========================================================================
   Service Worker & Initialization
   ========================================================================== */

function registerServiceWorker() {
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
      navigator.serviceWorker
        .register('./sw.js')
        .then((reg) => console.info('[SW] Registrato:', reg.scope))
        .catch((err) => console.warn('[SW] Registrazione fallita:', err));
    });
  }
}

function hydrateSetupInputs() {
  dom['app-version-badge'].textContent = APP_VERSION;
  applyBrightness(state.config.brightness);

  dom['slider-exposure'].value = String(state.config.camera.exposure_ms);
  dom['val-exposure'].textContent = `${state.config.camera.exposure_ms} ms`;
  dom['slider-gain'].value = String(state.config.camera.gain);
  dom['val-gain'].textContent = `${Number(state.config.camera.gain).toFixed(1)}×`;
  dom['slider-sigma'].value = String(state.config.camera.threshold_sigma);
  dom['val-sigma'].textContent = `${Number(state.config.camera.threshold_sigma).toFixed(1)} σ`;
  if (dom['live-slider-exposure']) dom['live-slider-exposure'].value = String(state.config.camera.exposure_ms);
  if (dom['live-val-exposure']) dom['live-val-exposure'].textContent = `${state.config.camera.exposure_ms} ms`;
  if (dom['live-slider-gain']) dom['live-slider-gain'].value = String(state.config.camera.gain);
  if (dom['live-val-gain']) dom['live-val-gain'].textContent = `${Number(state.config.camera.gain).toFixed(1)}×`;

  dom['input-lat'].value = String(state.config.location.lat);
  dom['input-lon'].value = String(state.config.location.lon);
  dom['gps-status-badge'].textContent = state.config.location.source.toUpperCase();

  dom['input-ws-url'].value = getEffectiveWsUrl();
  dom['toggle-wakelock'].checked = state.config.wakeLockEnabled;
}

function startClocks() {
  const tick = () => {
    dom['utc-clock-val'].textContent = new Date().toISOString().replace('T', ' ').slice(0, 19) + 'Z';
    if (state.activeView === 'view-pushto') {
      renderPushToHud();
    }
  };
  tick();
  setInterval(tick, 1000);
  setInterval(() => {
    if (state.activeView === 'view-catalog') {
      renderCatalogList();
    }
  }, 15000);
}

function init() {
  cacheDom();
  hydrateSetupInputs();
  pickInitialTarget();
  bindEvents();
  registerServiceWorker();
  startClocks();
  requestWakeLock();

  if (state.config.simMode) {
    startSimulator();
  } else {
    renderPushToHud();
    connectWebSocket();
  }
  refreshNetworkStatus({ silent: true });
  refreshCameraProfile({ silent: true });
}

document.addEventListener('DOMContentLoaded', init);
