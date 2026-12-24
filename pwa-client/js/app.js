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

export const APP_VERSION = 'v0.5.28';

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

  // Explicit clean alignment state at boot (never pre-populated before a real LIVE Plate Solve)
  aligned: false,
  auto_aligned: false,
  last_auto_align_ts: null,
  solve_source: null,
  constellation: null,
  center_object: null,

  // Latest plate-solver telemetry
  telemetry: null, // { solved, aligned, auto_aligned, last_auto_align_ts, solve_source, ra, dec, roll, stars, solve_ms, exposure_ms, gain, mode, constellation, center_object, receivedAt }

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
  debugMode: false,

  // Raspberry Pi Network & OTA Maintenance state
  network: {
    mode: 'unknown', // 'hotspot' | 'client' | 'offline' | 'unknown'
    state: 'IDLE',
    error: null,
    ssid: '',
    ip: '',
    online: false,
    apSsid: 'StarFinder-AP',
    apIp: '192.168.4.1',
    ethConnected: false,
    ethIp: '',
    ethConnection: '',
    wifiMode: 'unknown',
    wifiSsid: '',
    wifiIp: '',
    wifiDriver: '',
    hotspotActive: false,
    lan: null,
    wifi: null,
    interfaces: null,
    consecutiveFailures: 0,
    busy: false,
    bootstrapping: false,
    bootStatusMessage: '',
    message: '',
    savedWifiMode: null,
    _bootPollTimer: null,
    scannedNetworks: [],
    selectedSsid: '',
    activeTab: 'campo', // 'campo' | 'casa'
    userPickedTab: false,
  },

  // Multi-Optics Camera Profile (FOV 30° / 60° / 77°)
  cameraProfile: {
    active: 'fov60',
    fovDeg: 60,
    fovRange: '50°–65°',
    dbFilename: 'starfinder_fov60.npz',
    solverBackend: 'numpy',
    busy: false,
  },

  // Camera Source (Live Camera vs Static Test Sky Image)
  cameraSource: {
    source: 'camera', // 'camera' | 'test_image'
    testImageName: null,
    testSolveTimeoutMs: 12000,
    samples: [],
    busy: false,
    autoRestoreTimer: null,
  },

  // Live Camera Preview & Plate Solver Debug tab
  live: {
    previewRequested: false,
    previewTimeoutTimer: null,
    frozen: false,
    showOverlay: true,
    lastFrame: null,
    lastDebug: null,
    lastFieldContext: null,
  },
  lastTargetThumbId: null,
  autoAlign: {
    lastPulseAt: 0,
    lastAlignTs: null,
    lastConstellation: null,
    lastRa: null,
    lastDec: null,
    pulseTimer: null,
    captionTimer: null,
  },
  sonar: {
    enabled: false,
    ctx: null,
    timerId: null,
    prevSepDeg: null,
    currentSepDeg: null,
    trend: 'approaching', // 'approaching' | 'receding'
    wasOnTarget: false,
  },

  // StarDrive External Motor Controller (ESP32 + 2x TMC2209)
  motor: {
    connected: false,
    aligned: false,
    state: 'DISCONNECTED', // DISCONNECTED | IDLE | SLEWING | SETTLING | VERIFYING | NUDGING | TRACKING | ERROR
    firmware: null,
    motorsEnabled: true,
    statusMessage: 'StarDrive non connesso',
    lastError: null,
    busy: false,
    joyStepDeg: 1.0,
    joySpeedDegS: 2.0,
    joyStepLabel: 'MEDIO · 1.0°',
    target: null,
    progress: {
      rem_az: 0,
      rem_alt: 0,
      mode: null,
      nudge_attempt: 0,
      max_nudge_attempts: 3,
      residual_error_deg: null,
    },
    tracking: {
      enabled: false,
      rate_az_arcsec: 0,
      rate_alt_arcsec: 0,
    },
    toleranceDeg: 0.08,
    config: {
      steps_per_deg_az: 88.8889,
      steps_per_deg_alt: 88.8889,
      teeth_wheel_az: 200,
      teeth_motor_az: 20,
      teeth_wheel_alt: 200,
      teeth_motor_alt: 20,
      microsteps: 16,
      max_speed_deg_s: 4.0,
      accel_deg_s2: 8.0,
      invert_az: false,
      invert_alt: false,
      inv_az: false,
      inv_alt: false,
      steps_per_deg_override_az: null,
      steps_per_deg_override_alt: null,
    },
    transport: null,
    simAbortToken: 0,
    simTrackTimer: null,
  },
};

// Cached DOM elements
const dom = {};

function cacheDom() {
  const ids = [
    'night-dimmer-overlay',
    'app-version-badge',
    'header-lan-status',
    'header-wifi-status',
    'wifi-icon-client',
    'wifi-icon-ap',
    'wifi-icon-error',
    'header-wifi-error-badge',
    'btn-mode-observer',
    'btn-mode-tech',
    'btn-header-dimmer',
    'header-brightness-val',
    'fsm-badge',
    'btn-header-net-pill',
    'header-net-pill-text',
    'btn-header-wakelock',
    'header-wakelock-val',
    'cert-upgrade-banner',
    'cert-banner-spinner',
    'cert-banner-icon',
    'cert-banner-title',
    'cert-banner-detail',
    'cert-banner-actions',
    'btn-cert-activate',
    'btn-cert-skip',
    'pwa-install-banner',
    'pwa-install-spinner',
    'pwa-install-icon',
    'pwa-install-title',
    'pwa-install-desc',
    'pwa-install-actions',
    'btn-pwa-install',
    'btn-pwa-dismiss',
    'card-pwa-install',
    'btn-setup-install-app',
    'setup-install-feedback',
    'status-banner',
    'status-banner-spinner',
    'status-banner-title',
    'status-banner-detail',
    'btn-banner-retry',
    'btn-banner-sim',
    'target-title',
    'target-meta',
    'target-thumb',
    'btn-clear-target',
    'btn-change-target',
    'btn-pushto-no-target',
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
    'btn-sonar-audio',
    'sonar-icon-on',
    'sonar-icon-off',
    'sonar-audio-label',
    'reticle-box',
    'reticle-align-caption',
    'reticle-target-dot',
    'reticle-status-text',
    'pushto-sky-strip',
    'pushto-sky-now',
    'pushto-align-state-badge',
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
    'btn-optics-fov30',
    'btn-optics-fov60',
    'btn-optics-fov77',
    'optics-db-range-info',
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
    'red-shift-segmented',
    'val-red-shift',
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
    'live-placeholder-spinner',
    'live-placeholder-text',
    'btn-live-retry',
    'live-solved-panel',
    'live-solved-constellation',
    'live-solved-center-btn',
    'live-solved-objects-wrap',
    'live-solved-objects',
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
    'live-test-image-banner',
    'live-test-image-name',
    'btn-live-restore-camera',
    'camera-source-badge',
    'slider-test-timeout',
    'val-test-timeout',
    'select-sample-sky',
    'btn-load-sample-sky',
    'input-test-sky-file',
    'btn-camera-source-live',
    'test-image-feedback',
    'card-network',
    'net-mode-badge',
    'net-eth-badge',
    'net-eth-detail',
    'net-wifi-badge',
    'net-wifi-detail',
    'net-wifi-driver',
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
    'btn-net-hotspot-quick',
    'btn-sys-update',
    'sys-update-offline-msg',
    'motor-joystick-card',
    'motor-goto-card',
    'motor-fw-meta',
    'motor-state-badge',
    'motor-phase-stepper',
    'motor-step-slew',
    'motor-step-verify',
    'motor-step-nudge',
    'motor-step-track',
    'motor-progress-spinner',
    'motor-status-text',
    'motor-telemetry-detail',
    'motor-error-box',
    'motor-align-lock-hint',
    'btn-motor-goto',
    'btn-motor-stop',
    'btn-motor-track',
    'motor-track-label',
    'btn-motor-unlock',
    'motor-unlock-label',
    'motor-joystick-details',
    'joystick-step-badge',
    'motor-joystick-panel',
    'btn-joy-stop',
    'card-motor-setup',
    'motor-config-details',
    'motor-setup-sub',
    'motor-setup-badge',
    'select-motor-port',
    'btn-motor-connect',
    'input-steps-deg-az',
    'input-steps-deg-alt',
    'input-teeth-wheel-az',
    'input-teeth-motor-az',
    'input-teeth-wheel-alt',
    'input-teeth-motor-alt',
    'input-motor-microsteps',
    'input-motor-max-speed',
    'input-motor-accel',
    'toggle-motor-inv-az',
    'toggle-motor-inv-alt',
    'motor-override-info',
    'btn-motor-cfg-read',
    'btn-motor-cfg-save',
    'btn-motor-calibrate-steps',
    'motor-setup-feedback',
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

function syncFixedHeaderOffset() {
  const header = document.querySelector('.app-header');
  if (!header) return;
  const h = Math.ceil(header.getBoundingClientRect().height);
  if (h > 0) {
    document.documentElement.style.setProperty('--header-offset', `${h}px`);
  }
}

function applyUiMode(mode) {
  const normalized = mode === 'tech' ? 'tech' : 'observer';
  const isTech = normalized === 'tech';
  document.documentElement.classList.toggle('mode-tech', isTech);
  document.documentElement.classList.toggle('mode-observer', !isTech);
  if (document.body) {
    document.body.classList.toggle('mode-tech', isTech);
    document.body.classList.toggle('mode-observer', !isTech);
  }
  if (dom['btn-mode-observer']) {
    dom['btn-mode-observer'].classList.toggle('active', !isTech);
    dom['btn-mode-observer'].setAttribute('aria-pressed', String(!isTech));
  }
  if (dom['btn-mode-tech']) {
    dom['btn-mode-tech'].classList.toggle('active', isTech);
    dom['btn-mode-tech'].setAttribute('aria-pressed', String(isTech));
  }
  try {
    localStorage.setItem('starfinder_ui_mode', normalized);
  } catch (_err) {
    // Ignore storage quota/privacy mode errors
  }
  if (!isTech && state.catalogFilter === 'NGC/Caldwell') {
    state.catalogFilter = 'Tutti';
    document.querySelectorAll('#catalog-filters .chip-btn').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.cat === 'Tutti');
    });
    renderCatalogList();
  }
  syncFixedHeaderOffset();
}

function renderHeaderConnectionStatus() {
  const lanBtn = dom['header-lan-status'];
  const wifiBtn = dom['header-wifi-status'];
  const iconClient = dom['wifi-icon-client'];
  const iconAp = dom['wifi-icon-ap'];
  const iconErr = dom['wifi-icon-error'];
  const errBadge = dom['header-wifi-error-badge'];

  const net = state.network;
  const lanObj = net.lan || null;
  const wifiObj = net.wifi || null;

  // 1. LAN (eth0) badge — independent indicator
  const lanConnected = Boolean(lanObj ? lanObj.connected : (net.ethConnected && net.ethIp));
  const lanIface = (lanObj && lanObj.iface) || 'eth0';
  const lanIp = (lanObj && lanObj.ip) || net.ethIp || '';
  if (lanBtn) {
    lanBtn.classList.remove('is-connected', 'is-disconnected', 'is-ethernet', 'is-error');
    if (lanConnected) {
      lanBtn.classList.add('is-connected');
      const lanLabel = `LAN (${lanIface}): ${lanIp || 'connessa'}`;
      lanBtn.setAttribute('title', lanLabel);
      lanBtn.setAttribute('aria-label', lanLabel);
    } else {
      lanBtn.classList.add('is-disconnected');
      const lanLabel = `LAN (${lanIface}): scollegata`;
      lanBtn.setAttribute('title', lanLabel);
      lanBtn.setAttribute('aria-label', lanLabel);
    }
  }

  // 2. Wi-Fi (wlan0) badge — AP | CLIENT | DISCONNECTED | ERROR (debounced: >= 3 consecutive failures)
  const rawWifiMode = wifiObj && wifiObj.mode
    ? String(wifiObj.mode).toUpperCase()
    : (String(net.state || '').toUpperCase() === 'ERROR'
      ? 'ERROR'
      : (net.hotspotActive || net.mode === 'hotspot'
        ? 'AP'
        : (net.wifiMode === 'client' ? 'CLIENT' : 'DISCONNECTED')));

  const pollFailedDebounced = (net.consecutiveFailures || 0) >= 3;
  const isWifiError = rawWifiMode === 'ERROR' || (pollFailedDebounced && state.fsm !== AppState.SIMULATING);
  const effectiveWifiMode = isWifiError ? 'ERROR' : rawWifiMode;
  const wifiSsid = (wifiObj && wifiObj.ssid) || net.wifiSsid || net.apSsid || 'StarFinder-AP';
  const wifiIp = (wifiObj && wifiObj.ip) || net.wifiIp || (effectiveWifiMode === 'AP' ? net.apIp : '');
  const wifiErrText = (wifiObj && wifiObj.error) || net.error || state.lastError || 'Errore connessione Wi-Fi';

  let wifiVariant = 'disconnected';
  let wifiLabel = 'Wi-Fi disconnesso';
  if (net.bootstrapping) {
    wifiVariant = 'disconnected';
    wifiLabel = net.bootStatusMessage || 'Ripristino modalità Wi-Fi in corso...';
  } else if (effectiveWifiMode === 'AP') {
    wifiVariant = 'hotspot';
    wifiLabel = `Hotspot ${wifiSsid} · ${wifiIp || net.apIp || '192.168.4.1'}`;
  } else if (effectiveWifiMode === 'CLIENT') {
    wifiVariant = 'wifi';
    wifiLabel = `Wi-Fi: ${wifiSsid}${wifiIp ? ` · ${wifiIp}` : ''}`;
  } else if (effectiveWifiMode === 'ERROR') {
    wifiVariant = 'error';
    wifiLabel = `Wi-Fi ERROR: ${wifiErrText}`;
  } else if (state.fsm === AppState.SIMULATING) {
    wifiVariant = 'wifi';
    wifiLabel = 'Simulatore interno attivo';
  }

  if (iconClient) iconClient.classList.toggle('hidden', wifiVariant !== 'wifi');
  if (iconAp) iconAp.classList.toggle('hidden', wifiVariant !== 'hotspot');
  if (iconErr) iconErr.classList.toggle('hidden', wifiVariant !== 'error' && wifiVariant !== 'disconnected');
  if (errBadge) errBadge.classList.toggle('hidden', wifiVariant !== 'error');

  if (wifiBtn) {
    wifiBtn.classList.remove('is-wifi', 'is-hotspot', 'is-disconnected', 'is-error');
    wifiBtn.classList.add(`is-${wifiVariant}`);
    wifiBtn.setAttribute('title', wifiLabel);
    wifiBtn.setAttribute('aria-label', wifiLabel);
  }
}

function renderFsmState(context = {}) {
  const badge = dom['fsm-badge'];
  if (badge) {
    badge.textContent = state.fsm;
    badge.className = `fsm-badge state-${state.fsm.toLowerCase()}`;
  }
  renderHeaderConnectionStatus();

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
  if (dom['val-brightness']) dom['val-brightness'].textContent = `${clamped}%`;
  if (dom['header-brightness-val']) dom['header-brightness-val'].textContent = `${clamped}%`;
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
  const saved = (state.config.wsUrl || '').trim();
  const fallback = getDefaultWsUrl();
  if (!saved) return fallback;
  try {
    const parsed = new URL(saved);
    const isHttpsPage = window.location && window.location.protocol === 'https:';
    // Avoid Mixed Content / stale hardcoded hotspot IP or direct backend port when served over HTTPS or HTTP
    if (isHttpsPage && parsed.protocol === 'ws:') {
      if (parsed.hostname === '192.168.4.1' || parsed.port === '8080') {
        return fallback;
      }
      parsed.protocol = 'wss:';
      return parsed.toString();
    }
    if (!isHttpsPage && (parsed.port === '8080' || parsed.protocol === 'wss:')) {
      return fallback;
    }
    return saved;
  } catch {
    return fallback;
  }
}

function disconnectWebSocket(silent = false) {
  stopSonarTimer();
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
    if (state.config.offset) {
      sendWsJson({
        type: 'SET_ALIGNMENT',
        aligned: true,
        offset_az: Number(state.config.offset.dAz || 0),
        offset_alt: Number(state.config.offset.dAlt || 0),
        star_name: state.config.offset.starName || '',
      });
    }
    if (state.activeView === 'view-live') {
      setLivePreviewEnabled(true);
    }
  };

  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (!msg) return;
      if (msg.type === 'TELEMETRY') {
        handleTelemetryMessage(msg);
      } else if (msg.type === 'MOTOR_STATUS') {
        handleMotorStatusMessage(msg);
      } else if (msg.type === 'ACK' && msg.motor) {
        handleMotorAckMessage(msg);
      } else if (msg.type === 'ERROR' && msg.for && String(msg.for).match(/^(GOTO_|MOTOR_)/)) {
        handleMotorErrorMessage(msg);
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
    stopSonarTimer();
    if (state.wsConnectTimer) {
      clearTimeout(state.wsConnectTimer);
      state.wsConnectTimer = null;
    }
    if (state.ws !== ws) return;
    state.ws = null;
    if (state.fsm !== AppState.SIMULATING) {
      resetAlignmentState();
      resetMotorDisconnected('Connessione WebSocket chiusa.');
      renderPushToHud();
    }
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

  // Activate virtual StarDrive motor controller in Internal Simulator mode
  initSimulatedStarDrive();
}

function stopSimulator() {
  if (state.simTimer) {
    clearInterval(state.simTimer);
    state.simTimer = null;
  }
  stopSimAutoSlew();
  stopSimulatedStarDrive();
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

  // Identify nearest catalog object & constellation for simulated auto-alignment
  if (!Array.isArray(state.catalog) || state.catalog.length === 0) {
    refreshCatalogData();
  }
  let nearestObj = null;
  let nearestSep = 999;
  for (const obj of state.catalog) {
    const sep = angularSeparation(eq.ra, eq.dec, obj.ra, obj.dec);
    if (sep < nearestSep) {
      nearestSep = sep;
      nearestObj = obj;
    }
  }
  const simConstAbbr = nearestObj ? nearestObj.constellation : null;
  const simCenterObj =
    nearestObj && nearestSep <= 18
      ? {
          id: nearestObj.id,
          name: `${nearestObj.name} - ${nearestObj.commonName}`,
          short_name: nearestObj.name,
          type: nearestObj.type,
          sep_deg: Number(nearestSep.toFixed(2)),
        }
      : null;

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
    solve_source: 'sim',
    auto_aligned: false,
    last_auto_align_ts: null,
    constellation: simConstAbbr,
    constellation_abbr: simConstAbbr,
    center_object: simCenterObj,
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

function resetAlignmentState() {
  state.aligned = false;
  state.auto_aligned = false;
  state.last_auto_align_ts = null;
  state.solve_source = null;
  state.constellation = null;
  state.center_object = null;
  state.telemetry = null;
  state.autoAlign.lastAlignTs = null;
  state.autoAlign.lastConstellation = null;
  state.autoAlign.lastRa = null;
  state.autoAlign.lastDec = null;
}

function resolveSolveSource(msg) {
  const raw =
    typeof msg?.solve_source === 'string'
      ? msg.solve_source.trim().toLowerCase()
      : typeof msg?.source === 'string'
        ? msg.source.trim().toLowerCase()
        : '';
  if (raw === 'live' || raw === 'sample' || raw === 'upload' || raw === 'test' || raw === 'sim') {
    return raw;
  }
  if (msg?.camera_source === 'test_image' || msg?.mode === 'test_image') return 'test';
  if (msg?.mode === 'sim' || msg?.mode === 'simulate') return 'sim';
  return null;
}

function hasLiveSessionAutoAlignment() {
  return Boolean(
    state.auto_aligned === true &&
      state.last_auto_align_ts !== null &&
      state.solve_source === 'live' &&
      state.telemetry &&
      state.telemetry.solved === true
  );
}

function maybeTriggerReticleAutoAlignPulse(tele) {
  if (!tele || !tele.solved || !Number.isFinite(tele.ra) || !Number.isFinite(tele.dec)) return;
  if (tele.solve_source !== 'live' || tele.auto_aligned !== true || tele.last_auto_align_ts == null) return;

  const aa = state.autoAlign;
  const nowMs = Date.now();
  const elapsed = nowMs - aa.lastPulseAt;
  const hasPrevPos = Number.isFinite(aa.lastRa) && Number.isFinite(aa.lastDec);
  const moveDeg = hasPrevPos ? angularSeparation(aa.lastRa, aa.lastDec, tele.ra, tele.dec) : null;
  const constChanged = Boolean(tele.constellation && tele.constellation !== aa.lastConstellation);
  const movedFar = moveDeg !== null && moveDeg > 1.5;
  const movedSlightly = moveDeg !== null && moveDeg > 0.15;

  const shouldPulse =
    aa.lastPulseAt === 0 ||
    ((constChanged || movedFar) && elapsed >= 800) ||
    (movedSlightly && elapsed >= 3000);

  aa.lastAlignTs = tele.last_auto_align_ts ?? nowMs;
  if (!shouldPulse) return;

  aa.lastPulseAt = nowMs;
  aa.lastConstellation = tele.constellation || aa.lastConstellation;
  aa.lastRa = tele.ra;
  aa.lastDec = tele.dec;

  const box = dom['reticle-box'];
  if (box) {
    if (aa.pulseTimer) clearTimeout(aa.pulseTimer);
    if (aa.captionTimer) clearTimeout(aa.captionTimer);
    box.classList.remove('align-pulse');
    void box.offsetWidth; // restart single CSS pulse animation
    box.classList.add('align-pulse', 'show-align-caption');
    aa.pulseTimer = setTimeout(() => {
      box.classList.remove('align-pulse');
      aa.pulseTimer = null;
    }, 720);
    aa.captionTimer = setTimeout(() => {
      box.classList.remove('show-align-caption');
      aa.captionTimer = null;
    }, 1500);
  }

  try {
    if (navigator.vibrate) navigator.vibrate(25);
  } catch (_err) {
    // Ignore unsupported or blocked haptics
  }
}

function handleTelemetryMessage(msg) {
  const solveSource = resolveSolveSource(msg);
  const isTestImageMsg =
    msg.camera_source === 'test_image' ||
    msg.mode === 'test_image' ||
    solveSource === 'sample' ||
    solveSource === 'upload' ||
    solveSource === 'test';

  if (msg.camera_source === 'camera' || msg.camera_source === 'test_image') {
    state.cameraSource.source = msg.camera_source;
    state.cameraSource.testImageName = msg.test_image_name || null;
    renderCameraSourceUi();
  }

  // Test Image Mode isolation: never overwrite real Push-To alignment / IMU / reticle state
  if (isTestImageMsg) {
    if (msg.preview_frame || msg.solver_debug || msg.constellation !== undefined) {
      handleLivePreviewTelemetry(msg);
    }
    renderHeaderConnectionStatus();
    return;
  }

  const hasValidStarCount = !Number.isFinite(msg.stars) || msg.stars >= 5;
  const isLiveAutoAligned = Boolean(
    msg.solved === true &&
      !msg.error &&
      hasValidStarCount &&
      msg.auto_aligned === true &&
      msg.last_auto_align_ts !== null &&
      msg.last_auto_align_ts !== undefined &&
      solveSource === 'live'
  );
  const prevAlignTs = state.autoAlign.lastAlignTs;

  const isSolvedValid = Boolean(msg.solved === true && !msg.error && hasValidStarCount);
  state.telemetry = {
    solved: isSolvedValid,
    aligned: Boolean(isLiveAutoAligned || state.config.offset),
    ra: isSolvedValid && msg.ra !== null && msg.ra !== undefined ? Number(msg.ra) : NaN,
    dec: isSolvedValid && msg.dec !== null && msg.dec !== undefined ? Number(msg.dec) : NaN,
    roll: isSolvedValid && Number.isFinite(msg.roll) ? msg.roll : 0,
    stars: Number.isFinite(msg.stars) ? msg.stars : 0,
    solve_ms: Number.isFinite(msg.solve_ms) ? msg.solve_ms : 0,
    exposure_ms: Number.isFinite(msg.exposure_ms) ? msg.exposure_ms : state.config.camera.exposure_ms,
    gain: Number.isFinite(msg.gain) ? msg.gain : state.config.camera.gain,
    fov_deg: Number.isFinite(msg.fov_deg) ? msg.fov_deg : null,
    camera_profile: msg.camera_profile || null,
    mode: msg.mode || (state.fsm === AppState.SIMULATING ? 'sim' : 'live'),
    solve_source: isSolvedValid ? solveSource : null,
    constellation: isLiveAutoAligned || (state.fsm === AppState.SIMULATING && isSolvedValid) ? msg.constellation || null : null,
    constellation_abbr:
      isLiveAutoAligned || (state.fsm === AppState.SIMULATING && isSolvedValid) ? msg.constellation_abbr || null : null,
    center_object: isLiveAutoAligned || (state.fsm === AppState.SIMULATING && isSolvedValid) ? msg.center_object || null : null,
    auto_aligned: isLiveAutoAligned,
    last_auto_align_ts: isLiveAutoAligned ? msg.last_auto_align_ts : null,
    error: msg.error || null,
    receivedAt: Date.now(),
  };

  if (isLiveAutoAligned) {
    state.aligned = true;
    state.auto_aligned = true;
    state.last_auto_align_ts = msg.last_auto_align_ts;
    state.solve_source = 'live';
    state.constellation = state.telemetry.constellation;
    state.center_object = state.telemetry.center_object;
    if (msg.last_auto_align_ts !== prevAlignTs) {
      maybeTriggerReticleAutoAlignPulse(state.telemetry);
    }
  } else {
    state.auto_aligned = false;
    state.last_auto_align_ts = null;
    state.solve_source = isSolvedValid && solveSource === 'sim' ? 'sim' : null;
    state.constellation = null;
    state.center_object = null;
    state.aligned = Boolean(state.config.offset);
    if (!isSolvedValid) {
      state.live.lastFieldContext = null;
    }
  }
  if (!state.cameraProfile.busy && (msg.camera_profile === 'fov30' || msg.camera_profile === 'fov60' || msg.camera_profile === 'fov77')) {
    state.cameraProfile.active = msg.camera_profile;
    if (Number.isFinite(msg.fov_deg)) {
      state.cameraProfile.fovDeg = msg.fov_deg;
    } else {
      state.cameraProfile.fovDeg = msg.camera_profile === 'fov77' ? 77 : msg.camera_profile === 'fov30' ? 28 : 60;
    }
    state.cameraProfile.fovRange =
      msg.camera_profile === 'fov77' ? '66°–88°' : msg.camera_profile === 'fov30' ? '15°–40°' : '50°–65°';
    renderCameraProfile();
  }
  // Only cover the Live preview with an error overlay when no video frame is being received
  if (msg.error && state.live.previewRequested && !state.live.frozen && !msg.preview_frame && !state.live.lastFrame) {
    clearLivePreviewTimer();
    setLivePlaceholderState('error', `Errore camera/backend: ${msg.error}`, 'ERRORE');
  }
  if (msg.preview_frame || msg.solver_debug || msg.constellation !== undefined || msg.error || !isSolvedValid) {
    handleLivePreviewTelemetry(msg);
  }
  renderPushToHud();
  renderMotorUi();
  renderHeaderConnectionStatus();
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

  // Target info & Alt/Az (never auto-overwritten by Plate Solver)
  let targetAltAz = null;
  const hasTarget = Boolean(state.activeTarget);
  if (dom['btn-clear-target']) dom['btn-clear-target'].classList.toggle('hidden', !hasTarget);
  if (dom['btn-pushto-no-target']) dom['btn-pushto-no-target'].classList.toggle('hidden', hasTarget);

  if (hasTarget) {
    const t = state.activeTarget;
    dom['target-title'].textContent = `${t.name} · ${t.commonName}`;
    dom['target-meta'].textContent = `${t.type} · ${t.constellation} · Mag ${t.mag.toFixed(1)}`;
    if (dom['target-thumb']) {
      dom['target-thumb'].classList.remove('hidden');
      if (state.lastTargetThumbId !== t.id) {
        state.lastTargetThumbId = t.id;
        dom['target-thumb'].innerHTML = getCatalogThumbnailInnerHTML(t);
      }
    }
    targetAltAz = raDecToAltAz(t.ra, t.dec, lat, lon, now);
    dom['target-alt-val'].textContent = formatDeg(targetAltAz.alt, 1);
    dom['target-az-val'].textContent = formatDeg(targetAltAz.az, 1);
    dom['target-horizon-warn'].classList.toggle('hidden', targetAltAz.alt >= 0);
  } else {
    state.lastTargetThumbId = null;
    dom['target-title'].textContent = 'Nessun obiettivo selezionato';
    dom['target-meta'].textContent = 'Scegli un oggetto nel Catalogo per avviare la guida.';
    if (dom['target-thumb']) dom['target-thumb'].classList.add('hidden');
    dom['target-alt-val'].textContent = '--°';
    dom['target-az-val'].textContent = '--°';
    dom['total-sep-val'].textContent = "--° --'";
    dom['summary-daz'].textContent = "--° --'";
    dom['summary-dalt'].textContent = "--° --'";
    dom['target-horizon-warn'].classList.add('hidden');
  }

  // Calibration status (Observer-friendly + technical offset in .tech-only)
  const isLiveSynced = hasLiveSessionAutoAlignment();
  const offset = state.config.offset;
  if (dom['telemetry-cal-badge']) dom['telemetry-cal-badge'].classList.toggle('hidden', !offset);
  dom['btn-align-reset'].disabled = !offset;
  if (offset) {
    dom['align-status-text'].classList.remove('hidden');
    dom['align-status-text'].textContent = `SYNC: ${offset.starName || '1-STELLA'}`;
    dom['align-desc'].innerHTML = isLiveSynced
      ? `Posizione sincronizzata. <span class="tech-only">Offset attivo: ΔAz ${formatDegArcmin(offset.dAz, true)} · ΔAlt ${formatDegArcmin(offset.dAlt, true)}</span>`
      : `Offset manuale 1-Stella attivo. <span class="tech-only">ΔAz ${formatDegArcmin(offset.dAz, true)} · ΔAlt ${formatDegArcmin(offset.dAlt, true)}</span>`;
  } else if (isLiveSynced) {
    dom['align-status-text'].classList.remove('hidden');
    dom['align-status-text'].textContent = 'AUTO-ALLINEATO';
    dom['align-desc'].textContent = 'Posizione sincronizzata automaticamente dal Plate Solver.';
  } else {
    dom['align-status-text'].classList.add('hidden');
    dom['align-status-text'].textContent = 'Non ancora allineato';
    dom['align-desc'].textContent = 'In attesa di allineamento dal Plate Solver sulla camera live (oppure esegui Allinea 1-Stella).';
  }

  // Real-time Sky Identification Strip ("Stai inquadrando")
  if (dom['pushto-sky-now'] && dom['pushto-align-state-badge']) {
    if (isLiveSynced) {
      const cName = state.telemetry.constellation || state.telemetry.constellation_abbr || '';
      const centerShort = state.telemetry.center_object?.short_name || state.telemetry.center_object?.id || '';
      const skyLabel = cName && centerShort
        ? `${cName} · ${centerShort}`
        : (cName || centerShort || 'Campo stellare risolto');
      dom['pushto-sky-now'].textContent = skyLabel;
      dom['pushto-align-state-badge'].textContent = 'Posizione sincronizzata';
      dom['pushto-align-state-badge'].classList.add('is-amber');
    } else if (state.fsm === AppState.SIMULATING && state.telemetry && state.telemetry.solved) {
      const cName = state.telemetry.constellation || state.telemetry.constellation_abbr || '';
      const centerShort = state.telemetry.center_object?.short_name || state.telemetry.center_object?.id || '';
      const skyLabel = cName && centerShort
        ? `${cName} · ${centerShort}`
        : (cName || centerShort || 'Campo simulato');
      dom['pushto-sky-now'].textContent = skyLabel;
      dom['pushto-align-state-badge'].textContent = 'SIMULAZIONE';
      dom['pushto-align-state-badge'].classList.remove('is-amber');
    } else {
      dom['pushto-sky-now'].textContent = 'In attesa di allineamento...';
      dom['pushto-align-state-badge'].textContent = 'Non ancora allineato';
      dom['pushto-align-state-badge'].classList.remove('is-amber');
    }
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
    dom['reticle-box'].classList.remove('on-target', 'in-target');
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

  if (!targetAltAz) {
    dom['reticle-box'].classList.remove('on-target', 'in-target');
    dom['reticle-status-text'].textContent = isLiveSynced
      ? 'ALLINEATO'
      : state.fsm === AppState.SIMULATING
        ? 'SIMULAZIONE'
        : 'IN ATTESA';
    clearArrows();
    return;
  }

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
  dom['reticle-box'].classList.toggle('in-target', onTarget);
  dom['reticle-status-text'].textContent = onTarget
    ? 'IN TARGET'
    : formatDegArcmin(sep, false);

  updateSonarProximity(sep);
}

function clearArrows() {
  stopSonarTimer();
  state.sonar.prevSepDeg = null;
  state.sonar.currentSepDeg = null;
  state.sonar.wasOnTarget = false;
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
   Web Audio API Proximity Sonar (Parking-Sensor Style, Zero External Files)
   ========================================================================== */

const SONAR_STORAGE_KEY = 'starfinder_sonar_audio';
const SONAR_ON_TARGET_DEG = 0.15;

function ensureAudioContextUnlocked() {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return null;
    if (!state.sonar.ctx) {
      state.sonar.ctx = new AudioCtx();
    }
    if (state.sonar.ctx.state === 'suspended') {
      state.sonar.ctx.resume().catch(() => {});
    }
    return state.sonar.ctx;
  } catch (_err) {
    return null;
  }
}

function playSonarTone(freqHz, durationMs = 60, volume = 0.12, delaySec = 0) {
  const ctx = state.sonar.ctx;
  if (!ctx || ctx.state !== 'running') return;
  try {
    const now = ctx.currentTime + delaySec;
    const dur = Math.max(0.02, durationMs / 1000);
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = 'sine';
    osc.frequency.setValueAtTime(freqHz, now);

    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(Math.max(0.001, volume), now + 0.008);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + dur);

    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + dur + 0.015);
  } catch (_err) {
    // Ignore transient Web Audio scheduling errors
  }
}

function playSonarOnTargetChime() {
  // Harmonic double-chime (880 Hz + 1320 Hz)
  playSonarTone(880, 90, 0.14, 0);
  playSonarTone(1320, 170, 0.15, 0.11);
}

function stopSonarTimer() {
  if (state.sonar.timerId) {
    clearTimeout(state.sonar.timerId);
    state.sonar.timerId = null;
  }
}

function renderSonarToggleUi() {
  const btn = dom['btn-sonar-audio'];
  if (!btn) return;
  const on = Boolean(state.sonar.enabled);
  btn.classList.toggle('is-active', on);
  btn.setAttribute('aria-pressed', String(on));
  if (dom['sonar-icon-on']) dom['sonar-icon-on'].classList.toggle('hidden', !on);
  if (dom['sonar-icon-off']) dom['sonar-icon-off'].classList.toggle('hidden', on);
  if (dom['sonar-audio-label']) dom['sonar-audio-label'].textContent = on ? 'Audio: ON' : 'Audio: OFF';
}

function setSonarEnabled(enabled, { persist = true, fromGesture = false } = {}) {
  const want = Boolean(enabled);
  state.sonar.enabled = want;
  if (persist) {
    try {
      localStorage.setItem(SONAR_STORAGE_KEY, want ? '1' : '0');
    } catch (_err) {
      // Ignore storage errors
    }
  }
  renderSonarToggleUi();
  if (!want) {
    stopSonarTimer();
    return;
  }
  if (fromGesture) {
    ensureAudioContextUnlocked();
    // Subtle confirmation blip on manual activation
    playSonarTone(660, 50, 0.09, 0);
  }
  if (Number.isFinite(state.sonar.currentSepDeg) && state.sonar.currentSepDeg >= SONAR_ON_TARGET_DEG) {
    scheduleNextSonarBeep();
  }
}

function computeSonarIntervalMs(sepDeg, receding) {
  let baseMs = 1200;
  if (sepDeg <= 0.5) baseMs = 100;
  else if (sepDeg <= 2.0) baseMs = 250;
  else if (sepDeg <= 10.0) baseMs = 600;
  else baseMs = 1200;
  return receding ? Math.min(1800, Math.round(baseMs * 1.6)) : baseMs;
}

function computeSonarFreqHz(sepDeg, receding) {
  if (receding) return 300;
  // Smooth pitch rise: 520 Hz (>= 15°) -> 880 Hz (0.15°)
  const norm = clamp((15 - sepDeg) / (15 - SONAR_ON_TARGET_DEG), 0, 1);
  return Math.round(520 + norm * (880 - 520));
}

function scheduleNextSonarBeep() {
  stopSonarTimer();
  if (!state.sonar.enabled || document.hidden) return;
  const sep = state.sonar.currentSepDeg;
  if (!Number.isFinite(sep) || sep < SONAR_ON_TARGET_DEG) return;

  const receding = state.sonar.trend === 'receding';
  const intervalMs = computeSonarIntervalMs(sep, receding);
  state.sonar.timerId = setTimeout(() => {
    state.sonar.timerId = null;
    if (!state.sonar.enabled || document.hidden) return;
    const curSep = state.sonar.currentSepDeg;
    if (!Number.isFinite(curSep) || curSep < SONAR_ON_TARGET_DEG) return;
    const isRec = state.sonar.trend === 'receding';
    const freq = computeSonarFreqHz(curSep, isRec);
    playSonarTone(freq, isRec ? 75 : 60, isRec ? 0.11 : 0.13, 0);
    scheduleNextSonarBeep();
  }, intervalMs);
}

function updateSonarProximity(sepDeg) {
  if (!Number.isFinite(sepDeg)) {
    stopSonarTimer();
    return;
  }
  const prev = state.sonar.prevSepDeg;
  if (Number.isFinite(prev)) {
    if (sepDeg < prev - 0.02) {
      state.sonar.trend = 'approaching';
    } else if (sepDeg > prev + 0.02) {
      state.sonar.trend = 'receding';
    }
  } else {
    state.sonar.trend = 'approaching';
  }
  state.sonar.prevSepDeg = sepDeg;
  state.sonar.currentSepDeg = sepDeg;

  if (!state.sonar.enabled || document.hidden) {
    stopSonarTimer();
    return;
  }

  if (sepDeg < SONAR_ON_TARGET_DEG) {
    stopSonarTimer();
    if (!state.sonar.wasOnTarget) {
      state.sonar.wasOnTarget = true;
      playSonarOnTargetChime();
    }
    return;
  }

  state.sonar.wasOnTarget = false;
  if (!state.sonar.timerId) {
    scheduleNextSonarBeep();
  }
}

function unlockSonarOnFirstControlGesture() {
  let pref = false;
  try {
    pref = localStorage.getItem(SONAR_STORAGE_KEY) === '1';
  } catch (_err) {
    pref = false;
  }
  if (state.sonar.enabled) {
    ensureAudioContextUnlocked();
  } else if (pref) {
    setSonarEnabled(true, { persist: false, fromGesture: true });
  }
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
  sendWsJson({
    type: 'SET_ALIGNMENT',
    aligned: true,
    offset_az: offset.dAz,
    offset_alt: offset.dAlt,
    star_name: offset.starName,
  });
  transitionTo(prevState, { alignedTo: state.activeTarget.name });
  renderPushToHud();
  renderMotorUi();
  renderHeaderConnectionStatus();
}

function resetAlignmentOffset() {
  state.config.offset = saveOffset(null);
  sendWsJson({ type: 'SET_ALIGNMENT', aligned: false });
  renderPushToHud();
  renderMotorUi();
  renderHeaderConnectionStatus();
}

/* ==========================================================================
   Catalog Filtering & Rendering
   ========================================================================== */

function refreshCatalogData() {
  state.catalog = getAllCatalogObjects(new Date());
}

function pickInitialTarget() {
  refreshCatalogData();
  state.activeTarget = null;
}

function getCatalogThumbnailInnerHTML(item) {
  const idSlug = String(item?.id || item?.name || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]/g, '');
  const alt = String(item?.commonName || item?.name || idSlug).replace(/"/g, '&quot;');
  return `<img src="./assets/catalog/${idSlug}.webp" alt="${alt}" loading="lazy" decoding="async">`;
}

function getCatalogThumbnailHTML(item) {
  return `<span class="cat-thumb" aria-hidden="true">${getCatalogThumbnailInnerHTML(item)}</span>`;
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
      sub.textContent = `${obj.type} · ${obj.constellation}`;
      const techMeta = document.createElement('span');
      techMeta.className = 'tech-only';
      const raH = (Number(obj.ra) / 15).toFixed(2);
      const decS = Number(obj.dec) >= 0 ? `+${Number(obj.dec).toFixed(1)}°` : `${Number(obj.dec).toFixed(1)}°`;
      techMeta.textContent = ` · Mag ${obj.mag.toFixed(1)} · J2000 ${raH}h ${decS}`;
      sub.appendChild(techMeta);

      main.append(titleRow, sub);

      const altaz = document.createElement('div');
      altaz.className = 'cat-altaz';
      const altStrong = document.createElement('strong');
      altStrong.textContent = `Alt ${alt.toFixed(1)}°`;
      const azSpan = document.createElement('span');
      azSpan.textContent = `Az ${az.toFixed(0)}°`;
      altaz.append(altStrong, azSpan);

      const thumbWrap = document.createElement('span');
      thumbWrap.className = 'cat-thumb';
      thumbWrap.setAttribute('aria-hidden', 'true');
      thumbWrap.innerHTML = getCatalogThumbnailInnerHTML(obj);

      btn.append(thumbWrap, main, altaz);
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
          ? `Contesto HTTP non sicuro: attiva il certificato Root CA su /cert per usare il GPS in HTTPS (https://${window.location.host}/).`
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
  const customWs = (state.config.wsUrl || '').trim();
  const loc = window.location;
  const isHttpOrHttps = loc && (loc.protocol === 'http:' || loc.protocol === 'https:');
  const isGitHubPages = isHttpOrHttps && loc.hostname.endsWith('.github.io');

  // Default same-origin mode (HTTPS with Private Root CA or HTTP on starfinder.local / 192.168.4.1):
  // use pure relative paths ('/api/...') to prevent Mixed Content and port/host mismatches.
  if (!customWs && isHttpOrHttps && !isGitHubPages) {
    return '';
  }

  const wsUrl = getEffectiveWsUrl();
  try {
    const parsed = new URL(wsUrl);
    if (isHttpOrHttps && !isGitHubPages && parsed.host === loc.host) {
      return '';
    }
    const isHttpsPage = loc && loc.protocol === 'https:';
    const proto = parsed.protocol === 'wss:' || isHttpsPage ? 'https:' : 'http:';
    return `${proto}//${parsed.host}`;
  } catch {
    return '';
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

function setNetFeedback(message, variant = 'info') {
  const fb = dom['net-feedback'];
  if (!fb) return;
  // Backwards-compatible: boolean true -> 'error', false -> 'info'
  const mode = typeof variant === 'boolean' ? (variant ? 'error' : 'info') : String(variant || 'info');
  fb.classList.remove('is-error', 'is-success', 'is-loading');
  if (!message) {
    fb.classList.add('hidden');
    fb.textContent = '';
    return;
  }
  fb.innerHTML = '';
  if (mode === 'loading') {
    const sp = document.createElement('span');
    sp.className = 'spinner';
    sp.setAttribute('aria-hidden', 'true');
    fb.appendChild(sp);
  }
  const span = document.createElement('span');
  span.textContent = message;
  fb.appendChild(span);
  fb.classList.remove('hidden');
  if (mode === 'error') fb.classList.add('is-error');
  else if (mode === 'success') fb.classList.add('is-success');
  else if (mode === 'loading') fb.classList.add('is-loading');
}

function setWifiConnectButtonState(connecting, ssid = '') {
  const btn = dom['btn-wifi-connect'];
  if (!btn) return;
  if (connecting) {
    btn.disabled = true;
    btn.innerHTML = '';
    const sp = document.createElement('span');
    sp.className = 'spinner';
    sp.setAttribute('aria-hidden', 'true');
    const lbl = document.createElement('span');
    lbl.textContent = `Connessione a ${ssid || 'Wi-Fi'} in corso...`;
    btn.appendChild(sp);
    btn.appendChild(lbl);
  } else {
    btn.disabled = Boolean(state.network.busy);
    btn.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">' +
      '<polyline points="20 6 9 17 4 12"></polyline>' +
      '</svg>' +
      '<span>Connetti al Wi-Fi</span>';
  }
}

function setNetworkControlsBusy(busy) {
  state.network.busy = busy;
  if (dom['btn-wifi-scan']) dom['btn-wifi-scan'].disabled = busy;
  if (dom['btn-net-refresh']) dom['btn-net-refresh'].disabled = busy;
  if (dom['btn-wifi-connect']) dom['btn-wifi-connect'].disabled = busy;
  if (dom['btn-net-hotspot']) dom['btn-net-hotspot'].disabled = busy;
  if (dom['btn-net-hotspot-quick']) dom['btn-net-hotspot-quick'].disabled = busy;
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
    if (net.ethConnected && net.ethIp) {
      pill.classList.add('mode-casa');
      dom['header-net-pill-text'].textContent = `ETH · ${net.ethIp}`;
    } else if (net.mode === 'client') {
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
  renderHeaderConnectionStatus();

  // Auto-select matching tab on first load before user manually taps a tab
  if (!net.userPickedTab && (net.mode === 'hotspot' || net.mode === 'client')) {
    setNetworkTab(net.mode === 'client' ? 'casa' : 'campo', { userInitiated: false, autoScan: false });
  }

  // 2. Card Header Badge
  dom['net-mode-badge'].classList.remove('is-amber');
  if (net.bootstrapping) {
    dom['net-mode-badge'].textContent = 'AVVIO WI-FI...';
  } else if (net.ethConnected && net.ethIp) {
    dom['net-mode-badge'].textContent = 'ETHERNET';
    dom['net-mode-badge'].classList.add('is-amber');
  } else if (net.mode === 'hotspot') {
    dom['net-mode-badge'].textContent = 'CAMPO · AP';
  } else if (net.mode === 'client') {
    dom['net-mode-badge'].textContent = 'CASA · WI-FI';
    dom['net-mode-badge'].classList.add('is-amber');
  } else if (net.mode === 'offline') {
    dom['net-mode-badge'].textContent = 'OFFLINE';
  } else {
    dom['net-mode-badge'].textContent = 'VERIFICA...';
  }

  // 2B. Separate LAN (eth0) & Wi-Fi (wlan0) Overview
  const ethIface = net.interfaces?.eth0 || null;
  const wlanIface = net.interfaces?.wlan0 || null;
  const ethIsUp = Boolean(ethIface ? ethIface.connected : net.ethConnected);
  const ethIpVal = (ethIface ? ethIface.ip : net.ethIp) || '';
  if (dom['net-eth-badge']) {
    dom['net-eth-badge'].textContent = ethIsUp ? 'CONNESSA' : 'DISCONNESSA';
    dom['net-eth-badge'].classList.toggle('is-amber', ethIsUp);
  }
  if (dom['net-eth-detail']) {
    dom['net-eth-detail'].textContent = ethIsUp
      ? `IP: ${ethIpVal || 'assegnazione...'}`
      : 'Cavo scollegato';
  }

  const wifiModeLabel = wlanIface?.mode || (net.hotspotActive || net.mode === 'hotspot' ? 'AP' : (net.wifiMode === 'client' ? 'CLIENT' : 'DISCONNESSO'));
  const wifiSsidVal = wlanIface?.ssid || net.wifiSsid || (wifiModeLabel === 'AP' ? net.apSsid : '');
  const wifiIpVal = wlanIface?.ip || net.wifiIp || (wifiModeLabel === 'AP' ? net.apIp : '');
  const wifiDriverVal = wlanIface?.driver || net.wifiDriver || '';
  if (dom['net-wifi-badge']) {
    dom['net-wifi-badge'].textContent = net.bootstrapping ? 'AVVIO...' : wifiModeLabel;
    dom['net-wifi-badge'].classList.toggle('is-amber', !net.bootstrapping && wifiModeLabel === 'CLIENT');
  }
  if (dom['net-wifi-detail']) {
    if (net.bootstrapping) {
      dom['net-wifi-detail'].textContent = net.bootStatusMessage || 'Ripristino modalità Wi-Fi in corso...';
    } else if (wifiModeLabel === 'AP') {
      dom['net-wifi-detail'].textContent = `${wifiSsidVal || net.apSsid} · ${wifiIpVal || net.apIp}`;
    } else if (wifiModeLabel === 'CLIENT') {
      dom['net-wifi-detail'].textContent = `${wifiSsidVal || 'Wi-Fi'} · ${wifiIpVal || 'IP...'}`;
    } else {
      dom['net-wifi-detail'].textContent = 'Nessuna rete attiva';
    }
  }
  if (dom['net-wifi-driver']) {
    dom['net-wifi-driver'].textContent = wifiDriverVal ? ` · ${wifiDriverVal}` : '';
  }

  // 3. CAMPO (Hotspot) Panel
  const apIsActive = Boolean(net.hotspotActive || net.mode === 'hotspot');
  if (dom['net-campo-title'] && dom['net-campo-badge'] && dom['net-campo-meta']) {
    if (apIsActive) {
      dom['net-campo-title'].textContent = `Access Point ${net.wifiSsid || net.apSsid}`;
      dom['net-campo-badge'].textContent = 'ATTIVO';
      dom['net-campo-meta'].textContent = net.ethConnected && net.ethIp
        ? `Rete aperta (nessuna password) · Hotspot attivo su ${net.wifiIp || net.apIp} · Ethernet su ${net.ethIp}.`
        : `Rete aperta (nessuna password) · http://starfinder.local/ (${net.wifiIp || net.ip || net.apIp}).`;
    } else {
      dom['net-campo-title'].textContent = `Access Point ${net.apSsid}`;
      dom['net-campo-badge'].textContent = 'IN STANDBY';
      dom['net-campo-meta'].textContent =
        `Rete aperta (nessuna password). Il Raspberry Pi è attualmente su "${net.ssid || 'rete esterna'}". Premi il pulsante per tornare ad Hotspot.`;
    }
  }
  if (dom['btn-net-hotspot']) {
    dom['btn-net-hotspot'].classList.toggle('hidden', apIsActive);
  }
  if (dom['btn-net-hotspot-quick']) {
    dom['btn-net-hotspot-quick'].classList.toggle('hidden', apIsActive);
  }

  // 4. CASA / AGGIORNA (Wi-Fi & Ethernet) Panel
  if (net.ethConnected && net.ethIp) {
    const wifiDetail =
      net.wifiMode === 'client' && net.wifiSsid
        ? `Wi-Fi "${net.wifiSsid}" (${net.wifiIp || 'IP...'})`
        : `Hotspot ${net.apSsid}: ${apIsActive ? `ATTIVO (${net.wifiIp || net.apIp})` : 'IN STANDBY'}`;
    dom['net-status-title'].textContent = `Connesso via Ethernet (IP: ${net.ethIp})`;
    dom['net-status-meta'].textContent =
      `${wifiDetail} · Indirizzo locale: http://starfinder.local/`;
  } else if (net.mode === 'client') {
    dom['net-status-title'].textContent = `Connesso a ${net.ssid || 'Wi-Fi'}`;
    dom['net-status-meta'].textContent =
      `IP: ${net.ip || 'assegnazione...'} · Indirizzo locale: http://starfinder.local/`;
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
    setNetFeedback('Lettura stato rete dal Raspberry Pi...', 'loading');
    setNetworkControlsBusy(true);
  }
  try {
    const data = await apiFetchJson('/api/network/status', { method: 'GET' }, 8000);
    state.network.mode = data.mode || 'offline';
    state.network.state = data.state || 'IDLE';
    state.network.error = data.error || null;
    state.network.ssid = data.ssid || '';
    state.network.ip = data.ip || '';
    state.network.online = Boolean(data.online);
    state.network.apSsid = data.ap_ssid || 'StarFinder-AP';
    state.network.apIp = data.ap_ip || '192.168.4.1';
    state.network.ethConnected = Boolean(data.eth_connected);
    state.network.ethIp = data.eth_ip || '';
    state.network.ethConnection = data.eth_connection || '';
    state.network.wifiMode = data.wifi_mode || data.mode || 'offline';
    state.network.wifiSsid = data.wifi_ssid || '';
    state.network.wifiIp = data.wifi_ip || '';
    state.network.wifiDriver = data.wifi_driver || data.interfaces?.wlan0?.driver || '';
    state.network.hotspotActive = Boolean(data.hotspot_active);
    state.network.lan = data.lan || null;
    state.network.wifi = data.wifi || null;
    state.network.interfaces = data.interfaces || null;
    state.network.bootstrapping = Boolean(data.bootstrapping);
    state.network.bootStatusMessage = data.boot_status_message || '';
    state.network.message = data.message || '';
    state.network.savedWifiMode = data.saved_wifi_mode || null;
    state.network.consecutiveFailures = 0;
    renderNetworkStatus();

    if (state.network.bootstrapping) {
      setNetFeedback(
        state.network.bootStatusMessage || "Ripristino modalità Wi-Fi all'avvio in corso...",
        'loading'
      );
      setNetworkControlsBusy(true);
      if (!state.network._bootPollTimer) {
        state.network._bootPollTimer = setTimeout(() => {
          state.network._bootPollTimer = null;
          refreshNetworkStatus({ silent: true });
        }, 2500);
      }
      return;
    }

    if (state.network._bootPollTimer) {
      clearTimeout(state.network._bootPollTimer);
      state.network._bootPollTimer = null;
    }
    if (silent && state.network.busy) {
      setNetworkControlsBusy(false);
    }

    if (
      !state.network.error &&
      state.network.message &&
      state.network.message.includes("non trovata all'avvio")
    ) {
      setNetFeedback(state.network.message, 'info');
    } else if (!silent) {
      if (state.network.error) {
        setNetFeedback(state.network.error, 'error');
      } else {
        setNetFeedback(
          state.network.online
            ? `Connessione Internet verificata (${state.network.ssid || state.network.ip}). Aggiornamenti abilitati.`
            : `Stato aggiornato: ${state.network.mode === 'hotspot' ? 'Modalità Campo (Hotspot)' : 'Modalità Client'} (${state.network.ip || 'nessun IP'}).`
        );
      }
    }
  } catch (err) {
    state.network.consecutiveFailures = (state.network.consecutiveFailures || 0) + 1;
    state.network.error = err.message;
    renderHeaderConnectionStatus();
    if (!silent) {
      dom['net-mode-badge'].textContent = 'ERRORE';
      setNetFeedback(`Impossibile leggere lo stato di rete: ${err.message}`, 'error');
    }
  } finally {
    if (!silent && !state.network.bootstrapping) {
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
  setNetFeedback('Scansione reti Wi-Fi in corso (può richiedere alcuni secondi)...', 'loading');
  try {
    const data = await apiFetchJson('/api/wifi/scan', { method: 'GET' }, 20000);
    if (data.ok === false) {
      throw new Error(data.error || 'Scansione Wi-Fi non riuscita.');
    }
    const networks = Array.isArray(data.networks) ? data.networks : [];
    state.network.scannedNetworks = networks;
    renderWifiList(networks);
    if (networks.length === 0) {
      setNetFeedback('Nessuna rete Wi-Fi rilevata nelle vicinanze. Riprova o inserisci l\'SSID manualmente.');
    } else {
      setNetFeedback(`Trovate ${networks.length} reti Wi-Fi. Seleziona una rete dalla lista e inserisci la password.`);
    }
  } catch (err) {
    setNetFeedback(`Scansione Wi-Fi fallita: ${err.message}`, 'error');
  } finally {
    setNetworkControlsBusy(false);
  }
}

function evaluateWifiConnectOutcome(st, targetSsid, { allowWithoutIp = false } = {}) {
  if (!st || typeof st !== 'object') return { status: 'pending' };

  const stState = String(st.state || '').toLowerCase();
  const wifiMode = String(st.wifi_mode || '').toLowerCase();
  const wifiSsid = String(st.wifi_ssid || '').trim();
  const wifiIp = String(st.wifi_ip || '').trim();
  const primaryMode = String(st.mode || '').toLowerCase();
  const primarySsid = String(st.ssid || '').trim();
  const target = String(targetSsid || '').trim();

  const ssidMatches =
    !target ||
    wifiSsid === target ||
    wifiSsid.startsWith(`${target} `) ||
    primarySsid === target;

  // Success: wlan0 is connected in client mode (works even when eth0 is active on the same subnet)
  if (wifiMode === 'client' && (ssidMatches || (!wifiSsid && Boolean(wifiIp)))) {
    if (wifiIp || stState === 'client' || allowWithoutIp) {
      return {
        status: 'connected',
        ssid: wifiSsid || target || primarySsid,
        ip: wifiIp || st.ip || '--',
      };
    }
    return { status: 'pending' };
  }

  // Fallback success when backend has no eth0 override or legacy payload without wifi_mode
  if (
    (primaryMode === 'client' && target && primarySsid === target) ||
    (stState === 'client' && !st.hotspot_active && !st.eth_connected && (!wifiSsid || ssidMatches))
  ) {
    return {
      status: 'connected',
      ssid: wifiSsid || (st.eth_connected ? target : primarySsid) || target,
      ip: wifiIp || st.ip || '--',
    };
  }

  // Explicit backend error or recovery/fallback to Hotspot
  const errText = st.error || st.last_error || '';
  if (errText || stState === 'error' || stState === 'recovery') {
    return {
      status: 'error',
      message: errText || `Connessione a "${target}" fallita (ripristinato Hotspot ${state.network.apSsid}).`,
    };
  }

  if (stState !== 'connecting' && (st.hotspot_active || stState === 'hotspot' || wifiMode === 'hotspot')) {
    return {
      status: 'error',
      message: `Connessione a "${target}" non riuscita: il Raspberry Pi ha ripristinato l'Hotspot ${state.network.apSsid}.`,
    };
  }

  return { status: 'pending' };
}

async function connectSelectedWifi() {
  const ssid = (dom['input-wifi-ssid']?.value || '').trim();
  const password = dom['input-wifi-pass']?.value || '';

  if (!ssid) {
    setNetFeedback('Seleziona una rete Wi-Fi dalla lista oppure inserisci il nome rete (SSID) prima di connettere.', 'error');
    return;
  }

  setNetworkControlsBusy(true);
  setWifiConnectButtonState(true, ssid);
  setNetFeedback(`Connessione a ${ssid} in corso...`, 'loading');
  try {
    const data = await apiFetchJson(
      '/api/wifi/connect',
      {
        method: 'POST',
        body: JSON.stringify({ ssid, password }),
      },
      15000
    );

    if (data.ok === false) {
      throw new Error(data.error || 'Errore sconosciuto da nmcli');
    }

    if (dom['input-wifi-pass']) dom['input-wifi-pass'].value = '';

    // Immediate completion (e.g., simulated mode or synchronous backend reply)
    if (data.status === 'connected' || data.simulated === true) {
      const ipStr = data.wifi_ip || data.ip || state.network.wifiIp || state.network.ip || '--';
      setNetFeedback(`Connesso a ${data.ssid || ssid} (IP: ${ipStr})`, 'success');
      await refreshNetworkStatus({ silent: true });
      return;
    }

    // Async nmcli connection on Raspberry Pi: poll /api/network/status on current origin until outcome or timeout
    const nextUrl = data.next_url || 'http://starfinder.local/';
    const fallbackSec = data.fallback_timeout_s || 55;
    const deadline = Date.now() + (fallbackSec + 6) * 1000;
    let consecutiveNetErrors = 0;

    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 2000));
      try {
        const st = await apiFetchJson('/api/network/status', { method: 'GET' }, 4000);
        consecutiveNetErrors = 0;

        const outcome = evaluateWifiConnectOutcome(st, ssid);
        if (outcome.status === 'connected') {
          setNetFeedback(`Connesso a ${outcome.ssid} (IP: ${outcome.ip})`, 'success');
          await refreshNetworkStatus({ silent: true });
          return;
        }
        if (outcome.status === 'error') {
          setNetFeedback(outcome.message, 'error');
          await refreshNetworkStatus({ silent: true });
          return;
        }
      } catch (_pollErr) {
        consecutiveNetErrors += 1;
        if (consecutiveNetErrors >= 4) {
          setNetFeedback(
            `Il Raspberry Pi ha lasciato l'Hotspot per collegarsi a "${ssid}". Collega il telefono a "${ssid}" e apri ${nextUrl} (se fallisce entro ${fallbackSec}s tornerà attivo ${state.network.apSsid} — rete aperta — su http://starfinder.local/ o http://${state.network.apIp}/).`,
            'info'
          );
          return;
        }
      }
    }

    // Final authoritative check before reporting a timeout
    try {
      const finalSt = await apiFetchJson('/api/network/status', { method: 'GET' }, 5000);
      const finalOutcome = evaluateWifiConnectOutcome(finalSt, ssid, { allowWithoutIp: true });
      if (finalOutcome.status === 'connected') {
        setNetFeedback(`Connesso a ${finalOutcome.ssid} (IP: ${finalOutcome.ip})`, 'success');
        await refreshNetworkStatus({ silent: true });
        return;
      }
      if (finalOutcome.status === 'error') {
        setNetFeedback(finalOutcome.message, 'error');
        await refreshNetworkStatus({ silent: true });
        return;
      }
    } catch (_finalErr) {
      // Proceed to timeout message below
    }

    setNetFeedback(
      `Timeout verifica connessione a "${ssid}". Controlla la rete "${ssid}" (${nextUrl}) o l'Hotspot ${state.network.apSsid}.`,
      'error'
    );
    await refreshNetworkStatus({ silent: true });
  } catch (err) {
    setNetFeedback(`Connessione a "${ssid}" fallita: ${err.message}`, 'error');
  } finally {
    setNetworkControlsBusy(false);
    setWifiConnectButtonState(false);
  }
}

async function switchToHotspotMode() {
  const apSsid = state.network.apSsid || 'StarFinder-AP';
  const apIp = state.network.apIp || '192.168.4.1';
  setNetworkControlsBusy(true);
  setNetFeedback(`Attivazione Hotspot ${apSsid} (rete aperta) in corso...`, 'loading');
  try {
    const data = await apiFetchJson('/api/network/hotspot', { method: 'POST', body: '{}' }, 12000);
    if (data.ok === false) {
      throw new Error(data.error || 'Errore sconosciuto durante il ritorno ad Hotspot.');
    }

    if (data.status === 'hotspot' || data.simulated === true) {
      setNetFeedback(`Hotspot ${apSsid} attivo (rete aperta, nessuna password) · http://starfinder.local/`, 'success');
      await refreshNetworkStatus({ silent: true });
      return;
    }

    // Poll /api/network/status up to ~12s to confirm AP activation or report explicit backend error
    const deadline = Date.now() + 12000;
    let consecutiveErrors = 0;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 2000));
      try {
        const st = await apiFetchJson('/api/network/status', { method: 'GET' }, 4000);
        consecutiveErrors = 0;
        const stState = String(st.state || '').toUpperCase();
        if (st.hotspot_active || stState === 'HOTSPOT') {
          setNetFeedback(
            `Hotspot ${apSsid} attivo (rete aperta, nessuna password) · http://starfinder.local/ (${st.wifi_ip || apIp})`,
            'success'
          );
          await refreshNetworkStatus({ silent: true });
          return;
        }
        if (stState === 'ERROR' || st.error) {
          setNetFeedback(st.error || `Impossibile attivare Hotspot ${apSsid}.`, 'error');
          await refreshNetworkStatus({ silent: true });
          return;
        }
      } catch (_pollErr) {
        consecutiveErrors += 1;
        if (consecutiveErrors >= 2) {
          setNetFeedback(
            `Passaggio ad Hotspot ${apSsid} in corso. Collega il telefono alla rete aperta ${apSsid} (nessuna password) e apri http://starfinder.local/ (o http://${apIp}/).`,
            'info'
          );
          return;
        }
      }
    }

    setNetFeedback(
      `Attivazione Hotspot ${apSsid} avviata. Collega il telefono alla rete aperta ${apSsid} (nessuna password) e apri http://starfinder.local/ (o http://${apIp}/).`,
      'info'
    );
    await refreshNetworkStatus({ silent: true });
  } catch (err) {
    setNetFeedback(`Impossibile attivare l'Hotspot ${apSsid}: ${err.message}`, 'error');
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
    const semver = data.new_version || data.version || data.remote_version || data.current_version || APP_VERSION;
    if (data.status === 'up_to_date' || data.updated === false) {
      setNetFeedback(data.message || `StarFinder è già all'ultima versione (${semver}).`);
    } else if (data.status === 'updated' || data.updated === true) {
      setNetFeedback(
        `${data.message || `Aggiornato a ${semver}!`} Riavvio servizio in corso — ricarica la pagina tra 5 secondi.`
      );
      setTimeout(() => {
        window.location.reload();
      }, 6000);
    } else {
      setNetFeedback(data.message || `Stato aggiornamento verificato (${semver}).`);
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
  const { active, fovRange, dbFilename, solverBackend, busy } = state.cameraProfile;
  if (dom['optics-fov-badge']) {
    dom['optics-fov-badge'].textContent = fovRange || '50°–65°';
  }
  if (dom['optics-db-range-info']) {
    const bk = solverBackend && solverBackend !== 'none' ? ` (${solverBackend})` : '';
    dom['optics-db-range-info'].textContent = `DB attivo: ${dbFilename || 'starfinder_fov60.npz'}${bk} · Range FOV supportato: ${fovRange || '50°–65°'}`;
  }
  const map = [
    ['btn-optics-fov30', 'fov30'],
    ['btn-optics-fov60', 'fov60'],
    ['btn-optics-fov77', 'fov77'],
  ];
  for (const [id, pid] of map) {
    const btn = dom[id];
    if (btn) {
      const sel = active === pid;
      btn.classList.toggle('active', sel);
      btn.setAttribute('aria-pressed', String(sel));
      btn.disabled = busy;
    }
  }
}

async function refreshCameraProfile({ silent = false } = {}) {
  if (!dom['btn-optics-fov60']) return;
  try {
    const data = await apiFetchJson('/api/camera/profile', { method: 'GET' }, 8000);
    if (data.active_profile === 'fov30' || data.active_profile === 'fov60' || data.active_profile === 'fov77') {
      state.cameraProfile.active = data.active_profile;
      state.cameraProfile.fovDeg =
        Number(data.fov_deg) || (data.active_profile === 'fov77' ? 77 : data.active_profile === 'fov30' ? 28 : 60);
      state.cameraProfile.fovRange = data.fov_range || state.cameraProfile.fovRange;
      state.cameraProfile.dbFilename = data.db_filename || state.cameraProfile.dbFilename;
      state.cameraProfile.solverBackend = data.solver_backend || state.cameraProfile.solverBackend;
      if (Number.isFinite(data.test_solve_timeout_ms)) {
        state.cameraSource.testSolveTimeoutMs = clamp(Number(data.test_solve_timeout_ms), 1000, 15000);
        if (dom['slider-test-timeout']) dom['slider-test-timeout'].value = String(state.cameraSource.testSolveTimeoutMs);
        if (dom['val-test-timeout']) dom['val-test-timeout'].textContent = `${state.cameraSource.testSolveTimeoutMs} ms`;
      }
      renderCameraProfile();
      if (!silent) {
        setOpticsFeedback(`Ottica attiva: ${data.label} (Range FOV ${state.cameraProfile.fovRange}).`);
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
  const targetRange = profileId === 'fov77' ? '66°–88°' : profileId === 'fov30' ? '15°–40°' : '50°–65°';
  const targetFov = profileId === 'fov77' ? 77 : profileId === 'fov30' ? 28 : 60;
  state.cameraProfile.busy = true;
  renderCameraProfile();
  if (dom['camera-sync-badge']) dom['camera-sync-badge'].textContent = 'CARICO DB...';
  setOpticsFeedback(`Caricamento/generazione database stellare (${targetRange}) sul Raspberry Pi in corso...`);

  try {
    const data = await apiFetchJson(
      '/api/camera/profile',
      {
        method: 'POST',
        body: JSON.stringify({ profile: profileId }),
      },
      90000
    );
    state.cameraProfile.active = data.active_profile || profileId;
    state.cameraProfile.fovDeg = Number(data.fov_deg) || targetFov;
    state.cameraProfile.fovRange = data.fov_range || targetRange;
    state.cameraProfile.dbFilename = data.db_filename || state.cameraProfile.dbFilename;
    state.cameraProfile.solverBackend = data.solver_backend || state.cameraProfile.solverBackend;
    if (dom['camera-sync-badge']) dom['camera-sync-badge'].textContent = state.cameraProfile.fovRange;
    setOpticsFeedback(
      `Database attivo: ${state.cameraProfile.dbFilename} — Range FOV ${state.cameraProfile.fovRange}.`,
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

function clearLivePreviewTimer() {
  if (state.live.previewTimeoutTimer) {
    clearTimeout(state.live.previewTimeoutTimer);
    state.live.previewTimeoutTimer = null;
  }
}

function setLivePlaceholderState(mode, text, badgeText) {
  const placeholder = dom['live-placeholder'];
  const spinner = dom['live-placeholder-spinner'];
  const textEl = dom['live-placeholder-text'];
  const retryBtn = dom['btn-live-retry'];
  if (badgeText && dom['live-status-badge']) {
    dom['live-status-badge'].textContent = badgeText;
  }
  if (!placeholder) return;
  if (mode === 'hidden') {
    placeholder.classList.add('hidden');
    if (retryBtn) retryBtn.classList.add('hidden');
    return;
  }
  placeholder.classList.remove('hidden');
  if (spinner) spinner.classList.toggle('hidden', mode !== 'loading');
  if (retryBtn) retryBtn.classList.toggle('hidden', mode !== 'error');
  if (textEl && text) textEl.textContent = text;
}

function setLivePreviewEnabled(enabled) {
  const want = Boolean(enabled);
  state.live.previewRequested = want;
  clearLivePreviewTimer();
  const sent = sendWsJson({ type: 'set_preview', enabled: want });
  if (want) {
    if (state.fsm === AppState.SIMULATING) {
      setLivePlaceholderState(
        'error',
        'Simulatore interno attivo nel browser: collegati al Raspberry Pi (anche in --simulate) per ricevere il flusso camera OV5647 e il debug del plate solver.',
        'SIMULATORE'
      );
    } else if (!sent) {
      setLivePlaceholderState(
        'error',
        `Raspberry Pi non connesso via WebSocket (${getEffectiveWsUrl()}): impossibile avviare il flusso Live.`,
        'OFFLINE'
      );
    } else if (!state.live.lastFrame) {
      setLivePlaceholderState(
        'loading',
        'In attesa del primo fotogramma dalla camera OV5647...',
        'ATTESA FRAME...'
      );
      state.live.previewTimeoutTimer = setTimeout(() => {
        state.live.previewTimeoutTimer = null;
        if (state.live.previewRequested && !state.live.lastFrame && !state.live.frozen) {
          setLivePlaceholderState(
            'error',
            `Nessun fotogramma ricevuto entro 10s da ${getEffectiveWsUrl()}. Verifica che il servizio starfinder sia attivo, la camera CSI rilevata e non occupata da altri processi.`,
            'TIMEOUT'
          );
        }
      }, 10000);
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

  // Compute the actual rendered image rectangle inside the canvas (`object-fit: contain`)
  const img = dom['live-preview-img'];
  let drawX = 0;
  let drawY = 0;
  let drawW = w;
  let drawH = h;
  if (img && img.naturalWidth > 0 && img.naturalHeight > 0) {
    const imgAspect = img.naturalWidth / img.naturalHeight;
    const canvasAspect = w / h;
    if (imgAspect > canvasAspect) {
      // Wider than container (e.g., 21:9 or 16:9 panoramic): letterbox top/bottom
      drawW = w;
      drawH = w / imgAspect;
      drawX = 0;
      drawY = (h - drawH) * 0.5;
    } else if (imgAspect < canvasAspect) {
      // Taller than container (e.g., 1:1 square or portrait): pillarbox left/right
      drawH = h;
      drawW = h * imgAspect;
      drawX = (w - drawW) * 0.5;
      drawY = 0;
    }
  }

  // Optical center reticle
  const cx = drawX + drawW * 0.5;
  const cy = drawY + drawH * 0.5;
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

  if (!debug && !state.live.lastFieldContext) {
    ctx.restore();
    return;
  }

  const detected = Array.isArray(debug?.detected_stars) ? debug.detected_stars : [];
  const matched = Array.isArray(debug?.matched_stars) ? debug.matched_stars : [];
  const asterisms = Array.isArray(debug?.matched_asterisms) ? debug.matched_asterisms : [];
  const fieldCtx = state.live.lastFieldContext || {};
  const constellationLines = Array.isArray(debug?.constellation_lines)
    ? debug.constellation_lines
    : Array.isArray(fieldCtx.constellation_lines)
      ? fieldCtx.constellation_lines
      : [];
  const fieldObjects = Array.isArray(debug?.field_objects)
    ? debug.field_objects
    : Array.isArray(fieldCtx.field_objects)
      ? fieldCtx.field_objects
      : [];
  const centerObjId = (debug?.center_object || fieldCtx.center_object)?.id || null;
  const matchedIdx = new Set(matched.map((s) => s.det_idx).filter((idx) => Number.isInteger(idx)));

  const cs = getComputedStyle(document.documentElement);
  const accentColor = cs.getPropertyValue('--amber-bright').trim() || '#ff9f43';

  // Clip constellation lines & markers cleanly to the actual image rectangle
  ctx.save();
  ctx.beginPath();
  ctx.rect(drawX, drawY, drawW, drawH);
  ctx.clip();

  // 0. Constellation stick-figure asterism lines crossing the solved field
  if (constellationLines.length > 0) {
    ctx.strokeStyle = accentColor;
    ctx.globalAlpha = 0.55;
    ctx.lineWidth = 1.4;
    ctx.setLineDash([5, 4]);
    for (const seg of constellationLines) {
      ctx.beginPath();
      ctx.moveTo(drawX + seg.x1 * drawW, drawY + seg.y1 * drawH);
      ctx.lineTo(drawX + seg.x2 * drawW, drawY + seg.y2 * drawH);
      ctx.stroke();
    }
    ctx.setLineDash([]);
    ctx.globalAlpha = 1.0;
  }

  // 1. Detected (unmatched) stars: subtle dashed circles
  ctx.setLineDash([3, 3]);
  ctx.strokeStyle = 'rgba(255, 70, 70, 0.55)';
  ctx.lineWidth = 1.2;
  for (let i = 0; i < detected.length; i += 1) {
    if (matchedIdx.has(i)) continue;
    const sx = drawX + detected[i].x * drawW;
    const sy = drawY + detected[i].y * drawH;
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
    ctx.moveTo(drawX + tri[0].x * drawW, drawY + tri[0].y * drawH);
    for (let k = 1; k < tri.length; k += 1) {
      ctx.lineTo(drawX + tri[k].x * drawW, drawY + tri[k].y * drawH);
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
    const sx = drawX + m.x * drawW;
    const sy = drawY + m.y * drawH;
    ctx.beginPath();
    ctx.arc(sx, sy, 9, 0, Math.PI * 2);
    ctx.stroke();
    if (m.name && i < 8) {
      ctx.fillText(String(m.name), Math.min(drawX + drawW - 60, sx + 11), Math.max(drawY + 12, sy - 6));
    }
  }

  // 4. Recognized StarFinder catalog objects inside FOV (Messier / NGC / Planets / Bright Stars)
  ctx.font = 'bold 11px monospace';
  for (let i = 0; i < Math.min(fieldObjects.length, 12); i += 1) {
    const obj = fieldObjects[i];
    const nx = Number.isFinite(obj.norm_x) ? obj.norm_x : null;
    const ny = Number.isFinite(obj.norm_y) ? obj.norm_y : null;
    if (nx === null || ny === null) continue;
    const ox = drawX + nx * drawW;
    const oy = drawY + ny * drawH;
    const isCenter = Boolean(centerObjId && obj.id === centerObjId);
    const isStarOrPlanet = obj.type === 'Stella' || obj.type === 'Pianeta' || obj.type === 'Luna';

    ctx.strokeStyle = accentColor;
    ctx.lineWidth = isCenter ? 2.2 : 1.5;
    ctx.beginPath();
    if (isStarOrPlanet) {
      ctx.arc(ox, oy, isCenter ? 10 : 7, 0, Math.PI * 2);
    } else {
      // Diamond marker for DSO (Messier / NGC / Nebula / Galaxy / Cluster)
      const rad = isCenter ? 9 : 7;
      ctx.moveTo(ox, oy - rad);
      ctx.lineTo(ox + rad, oy);
      ctx.lineTo(ox, oy + rad);
      ctx.lineTo(ox - rad, oy);
      ctx.closePath();
    }
    ctx.stroke();

    const label = String(obj.short_name || obj.id || obj.name || '');
    if (label) {
      const textW = ctx.measureText(label).width;
      const lx = Math.max(drawX + 4, Math.min(drawX + drawW - textW - 8, ox + 10));
      const ly = Math.max(drawY + 14, Math.min(drawY + drawH - 4, oy - 6));
      ctx.fillStyle = 'rgba(8, 10, 15, 0.72)';
      ctx.fillRect(lx - 3, ly - 10, textW + 6, 13);
      ctx.fillStyle = accentColor;
      ctx.fillText(label, lx, ly);
    }
  }

  ctx.restore();
  ctx.restore();
}

function selectFieldObjectAsTarget(fieldObj) {
  if (!fieldObj) return;
  if (!Array.isArray(state.catalog) || state.catalog.length === 0) {
    refreshCatalogData();
  }
  const existing = state.catalog.find((item) => item.id === fieldObj.id);
  const targetObj = existing || {
    id: fieldObj.id || fieldObj.short_name || fieldObj.name,
    name: fieldObj.short_name || fieldObj.id || fieldObj.name,
    commonName: fieldObj.name || fieldObj.short_name || '',
    type: fieldObj.type || 'Oggetto',
    constellation: state.live.lastFieldContext?.constellation_abbr || '',
    ra: Number(fieldObj.ra) || 0,
    dec: Number(fieldObj.dec) || 0,
    mag: Number.isFinite(fieldObj.mag) ? fieldObj.mag : 9.9,
    category: fieldObj.type || 'Catalogo',
  };
  state.activeTarget = targetObj;
  switchView('view-pushto');
  renderPushToHud();
  renderCatalogList();
}

function renderSolvedFieldPanel(msg) {
  const panel = dom['live-solved-panel'];
  if (!panel) return;

  const isSolved = Boolean(msg && msg.solved && !msg.error && (!Number.isFinite(msg.stars) || msg.stars >= 5));
  const constName = isSolved ? (msg?.constellation || msg?.solver_debug?.constellation || null) : null;
  const constAbbr = isSolved ? (msg?.constellation_abbr || msg?.solver_debug?.constellation_abbr || null) : null;
  const centerObj = isSolved ? (msg?.center_object || msg?.solver_debug?.center_object || null) : null;
  const fieldObjs = isSolved
    ? (Array.isArray(msg?.field_objects)
      ? msg.field_objects
      : Array.isArray(msg?.solver_debug?.field_objects)
        ? msg.solver_debug.field_objects
        : [])
    : [];
  const constLines = isSolved
    ? (Array.isArray(msg?.constellation_lines)
      ? msg.constellation_lines
      : Array.isArray(msg?.solver_debug?.constellation_lines)
        ? msg.solver_debug.constellation_lines
        : [])
    : [];

  if (!isSolved || (!constName && !centerObj && fieldObjs.length === 0)) {
    state.live.lastFieldContext = null;
    if (dom['live-solved-constellation']) {
      dom['live-solved-constellation'].textContent = 'Costellazione: --';
    }
    panel.classList.add('hidden');
    return;
  }

  state.live.lastFieldContext = {
    constellation: constName,
    constellation_abbr: constAbbr,
    center_object: centerObj,
    field_objects: fieldObjs,
    constellation_lines: constLines,
  };
  panel.classList.remove('hidden');

  if (dom['live-solved-constellation']) {
    dom['live-solved-constellation'].textContent = constName
      ? `Costellazione: ${constName}${constAbbr ? ` (${constAbbr})` : ''}`
      : 'Costellazione: --';
  }

  const centerBtn = dom['live-solved-center-btn'];
  if (centerBtn) {
    if (centerObj) {
      const sepTxt = Number.isFinite(centerObj.sep_deg) ? ` · ${centerObj.sep_deg.toFixed(1)}°` : '';
      centerBtn.textContent = `${centerObj.name}${sepTxt}`;
      centerBtn.disabled = false;
      centerBtn.onclick = () => selectFieldObjectAsTarget(centerObj);
    } else {
      centerBtn.textContent = 'Campo stellare (nessun oggetto catalogo al centro)';
      centerBtn.disabled = true;
      centerBtn.onclick = null;
    }
  }

  const wrap = dom['live-solved-objects-wrap'];
  const badgesEl = dom['live-solved-objects'];
  if (wrap && badgesEl) {
    badgesEl.innerHTML = '';
    if (fieldObjs.length > 0) {
      wrap.classList.remove('hidden');
      for (const obj of fieldObjs.slice(0, 10)) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'solved-obj-badge';
        b.title = `${obj.name} (${obj.type}) — Tocca per impostare come target Push-To`;
        const sepSpan = Number.isFinite(obj.sep_deg)
          ? `<span class="solved-obj-badge-sep">${obj.sep_deg.toFixed(1)}°</span>`
          : '';
        b.innerHTML = `<span>${obj.short_name || obj.id}</span>${sepSpan}`;
        b.addEventListener('click', () => selectFieldObjectAsTarget(obj));
        badgesEl.appendChild(b);
      }
    } else {
      wrap.classList.add('hidden');
    }
  }
}

function handleLivePreviewTelemetry(msg) {
  if (state.live.frozen) return;

  if (msg.preview_frame) {
    clearLivePreviewTimer();
    state.live.lastFrame = msg.preview_frame;
    if (dom['live-preview-img']) {
      dom['live-preview-img'].src = msg.preview_frame;
      dom['live-preview-img'].classList.remove('hidden');
    }
    setLivePlaceholderState('hidden');
    if (dom['live-status-badge']) {
      if (msg.camera_source === 'test_image' || msg.mode === 'test_image') {
        dom['live-status-badge'].textContent = 'TEST';
      } else {
        dom['live-status-badge'].textContent = msg.mode === 'simulate' ? 'LIVE (SIM)' : 'LIVE';
      }
    }
  }

  renderSolvedFieldPanel(msg);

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
        `${rs.inliers ?? 0}/${rs.min_inliers ?? 5} inliers (${rs.candidates_tested ?? 0} cand. · ${rs.solve_ms ?? 0} ms)`;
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
      dom['live-reason-text'].textContent = `${rs.reason || msg.error || 'In attesa...'}${expTxt ? ` (${expTxt})` : ''}`;
    }
  } else if (msg.error) {
    if (dom['live-outcome-badge']) dom['live-outcome-badge'].textContent = 'ERRORE';
    if (dom['live-reason-text']) dom['live-reason-text'].textContent = String(msg.error);
  }
}

/* ==========================================================================
   Navigation & UI Event Bindings
   ========================================================================== */

function switchView(viewId) {
  const prevView = state.activeView;
  state.activeView = viewId;
  window.scrollTo(0, 0);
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

  // Quick Catalog Jump & Clear Target
  dom['btn-change-target'].addEventListener('click', () => switchView('view-catalog'));
  if (dom['btn-pushto-no-target']) {
    dom['btn-pushto-no-target'].addEventListener('click', () => switchView('view-catalog'));
  }
  if (dom['btn-clear-target']) {
    dom['btn-clear-target'].addEventListener('click', () => {
      state.activeTarget = null;
      state.lastTargetThumbId = null;
      renderPushToHud();
      renderMotorUi();
      renderCatalogList();
    });
  }

  // Header UI Mode Toggle (Osservatore / Tecnico)
  if (dom['btn-mode-observer']) {
    dom['btn-mode-observer'].addEventListener('click', () => applyUiMode('observer'));
  }
  if (dom['btn-mode-tech']) {
    dom['btn-mode-tech'].addEventListener('click', () => applyUiMode('tech'));
  }

  // Header LAN & Wi-Fi Icons -> Jump to Setup Network Card
  const jumpToNetworkSetup = () => {
    switchView('view-setup');
    if (dom['card-network']) {
      dom['card-network'].scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  };
  if (dom['header-lan-status']) dom['header-lan-status'].addEventListener('click', jumpToNetworkSetup);
  if (dom['header-wifi-status']) dom['header-wifi-status'].addEventListener('click', jumpToNetworkSetup);

  // Setup: Dimmer Quick Cycle (100 -> 60 -> 35 -> 15 -> 100)
  if (dom['btn-header-dimmer']) {
    dom['btn-header-dimmer'].addEventListener('click', () => {
      const cur = state.config.brightness;
      const next = cur > 70 ? 60 : cur > 40 ? 35 : cur > 20 ? 15 : 100;
      applyBrightness(next);
      saveBrightness(next);
    });
  }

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
      resetAlignmentState();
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

  if (dom['btn-optics-fov30']) {
    dom['btn-optics-fov30'].addEventListener('click', () => selectCameraProfile('fov30'));
  }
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

  // Setup: Night Vision Pure-Red Filter Segmented Control (discrete 0% / 50% / 100%)
  if (dom['red-shift-segmented']) {
    const applyRedShiftStep = (val) => {
      const normalized =
        typeof window.normalizeNightVisionMix === 'function'
          ? window.normalizeNightVisionMix(val)
          : Math.round(clamp(Number(val) || 0, 0, 100) / 50) * 50;
      if (typeof window.applyNightVisionMix === 'function') {
        window.applyNightVisionMix(normalized);
      }
      try {
        localStorage.setItem('starfinder_red_shift', String(normalized));
      } catch (_err) {
        // Ignore storage quota/privacy mode errors
      }
    };
    dom['red-shift-segmented'].addEventListener('click', (e) => {
      const btn = e.target.closest('[data-red-shift]');
      if (!btn) return;
      applyRedShiftStep(btn.getAttribute('data-red-shift'));
    });
  }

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
  if (dom['btn-net-hotspot-quick']) dom['btn-net-hotspot-quick'].addEventListener('click', switchToHotspotMode);
  if (dom['btn-sys-update']) dom['btn-sys-update'].addEventListener('click', triggerSystemUpdate);

  // Live Tab: Redraw overlay when image aspect ratio updates (e.g. 21:9 / 16:9 / 1:1 test images)
  if (dom['live-preview-img']) {
    dom['live-preview-img'].addEventListener('load', () => {
      drawLiveOverlay(state.live.lastDebug);
    });
    dom['live-preview-img'].addEventListener('error', () => {
      state.live.lastFrame = null;
      dom['live-preview-img'].classList.add('hidden');
      setLivePlaceholderState(
        'error',
        'Impossibile decodificare il fotogramma ricevuto dalla camera OV5647.',
        'ERRORE'
      );
    });
  }
  if (dom['btn-live-retry']) {
    dom['btn-live-retry'].addEventListener('click', () => {
      state.live.lastFrame = null;
      state.live.frozen = false;
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        setLivePreviewEnabled(true);
      } else {
        connectWebSocket();
        setLivePlaceholderState('loading', 'Riconnessione WebSocket e riavvio flusso Live...', 'RICONNESSIONE...');
      }
    });
  }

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

  // Push-To: Proximity Sonar Audio Toggle
  if (dom['btn-sonar-audio']) {
    dom['btn-sonar-audio'].addEventListener('click', () => {
      setSonarEnabled(!state.sonar.enabled, { persist: true, fromGesture: true });
    });
  }
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      stopSonarTimer();
    } else if (state.sonar.enabled && Number.isFinite(state.sonar.currentSepDeg) && state.sonar.currentSepDeg >= SONAR_ON_TARGET_DEG) {
      scheduleNextSonarBeep();
    }
  });

  // StarDrive GoTo Bar & Setup Motor Controls
  if (dom['btn-motor-connect']) dom['btn-motor-connect'].addEventListener('click', triggerMotorConnect);
  if (dom['btn-motor-goto']) {
    dom['btn-motor-goto'].addEventListener('click', () => {
      unlockSonarOnFirstControlGesture();
      triggerMotorGotoStart();
    });
  }
  if (dom['btn-motor-stop']) dom['btn-motor-stop'].addEventListener('click', triggerMotorEmergencyStop);
  if (dom['btn-joy-stop']) dom['btn-joy-stop'].addEventListener('click', triggerMotorEmergencyStop);
  if (dom['btn-motor-track']) dom['btn-motor-track'].addEventListener('click', triggerMotorToggleTracking);
  if (dom['btn-motor-unlock']) dom['btn-motor-unlock'].addEventListener('click', triggerMotorToggleEnable);
  if (dom['btn-motor-cfg-read']) dom['btn-motor-cfg-read'].addEventListener('click', triggerMotorReadConfig);
  if (dom['btn-motor-cfg-save']) dom['btn-motor-cfg-save'].addEventListener('click', triggerMotorSaveConfig);
  if (dom['btn-motor-calibrate-steps']) {
    dom['btn-motor-calibrate-steps'].addEventListener('click', triggerMotorCalibrateSteps);
  }

  // 8-Way Joystick Speed Selector & Directional Pad
  document.querySelectorAll('.joy-speed-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const step = Number(btn.dataset.joyStep) || 1.0;
      const spd = Number(btn.dataset.joySpeed) || 2.0;
      const label = btn.dataset.joyLabel || `${step}°`;
      state.motor.joyStepDeg = step;
      state.motor.joySpeedDegS = spd;
      state.motor.joyStepLabel = label;
      document.querySelectorAll('.joy-speed-btn').forEach((b) => b.classList.toggle('active', b === btn));
      if (dom['joystick-step-badge']) dom['joystick-step-badge'].textContent = label;
    });
  });

  document.querySelectorAll('.joy-btn[data-daz]').forEach((btn) => {
    btn.addEventListener('click', () => {
      unlockSonarOnFirstControlGesture();
      const dirAz = Number(btn.dataset.daz || 0);
      const dirAlt = Number(btn.dataset.dalt || 0);
      triggerMotorJoystickMove(dirAz, dirAlt);
    });
  });

  // Test Sky Image Source Controls
  if (dom['slider-test-timeout']) {
    dom['slider-test-timeout'].addEventListener('input', () => {
      const val = clamp(Number(dom['slider-test-timeout'].value) || 12000, 1000, 15000);
      state.cameraSource.testSolveTimeoutMs = val;
      if (dom['val-test-timeout']) dom['val-test-timeout'].textContent = `${val} ms`;
      sendWsJson({ type: 'SET_CAMERA', test_solve_timeout_ms: val });
    });
  }
  if (dom['select-sample-sky']) {
    dom['select-sample-sky'].addEventListener('change', () => {
      const val = dom['select-sample-sky'].value;
      if (val === 'live' && state.cameraSource.source === 'test_image') {
        returnToLiveCapture({ auto: false });
      } else {
        renderCameraSourceUi();
      }
    });
  }
  if (dom['btn-load-sample-sky']) dom['btn-load-sample-sky'].addEventListener('click', loadSelectedSampleSky);
  if (dom['btn-camera-source-live']) {
    dom['btn-camera-source-live'].addEventListener('click', () => returnToLiveCapture({ auto: false }));
  }
  if (dom['btn-live-restore-camera']) {
    dom['btn-live-restore-camera'].addEventListener('click', () => returnToLiveCapture({ auto: false }));
  }
  if (dom['input-test-sky-file']) {
    dom['input-test-sky-file'].addEventListener('change', (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) {
        uploadTestSkyFile(file);
        e.target.value = '';
      }
    });
  }

  window.addEventListener('pagehide', () => {
    if (state.live.previewRequested) {
      setLivePreviewEnabled(false);
    }
  });
}

/* ==========================================================================
   StarDrive Motorized GoTo Controller & Closed-Loop Simulator (PWA)
   ========================================================================== */

function resetMotorDisconnected(reason = 'StarDrive non connesso') {
  stopSimulatedStarDrive();
  state.motor.connected = false;
  state.motor.state = 'DISCONNECTED';
  state.motor.firmware = null;
  state.motor.busy = false;
  state.motor.lastError = reason;
  state.motor.statusMessage = reason;
  state.motor.tracking.enabled = false;
  renderMotorUi();
  renderHeaderConnectionStatus();
}

function handleMotorStatusMessage(msg) {
  const m = state.motor;
  m.connected = Boolean(msg.connected && msg.state !== 'DISCONNECTED');
  if (typeof msg.aligned === 'boolean') m.aligned = msg.aligned;
  m.state = String(msg.state || 'DISCONNECTED');
  m.firmware = msg.firmware || m.firmware;
  if (typeof msg.motors_enabled === 'boolean') m.motorsEnabled = msg.motors_enabled;
  if (msg.status_message) m.statusMessage = String(msg.status_message);
  m.lastError = msg.last_error ? String(msg.last_error) : null;
  if (msg.target !== undefined) m.target = msg.target;
  if (msg.progress && typeof msg.progress === 'object') {
    m.progress = { ...m.progress, ...msg.progress };
  }
  if (msg.tracking && typeof msg.tracking === 'object') {
    m.tracking = { ...m.tracking, ...msg.tracking };
  }
  if (Number.isFinite(msg.tolerance_deg)) m.toleranceDeg = msg.tolerance_deg;
  if (msg.config && typeof msg.config === 'object') {
    m.config = { ...m.config, ...msg.config };
    hydrateMotorConfigInputs();
  }
  if (msg.transport) m.transport = msg.transport;
  m.busy = false;
  renderMotorUi();
  renderHeaderConnectionStatus();
}

function handleMotorAckMessage(msg) {
  if (msg.motor) {
    handleMotorStatusMessage(msg.motor);
  }
  const cmd = String(msg.for || '').toUpperCase();
  if (cmd === 'MOTOR_GET_CONFIG') {
    showMotorSetupFeedback('Configurazione letta correttamente da StarDrive ESP32.', false);
    if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'LETTO';
  } else if (cmd === 'MOTOR_SET_CONFIG') {
    showMotorSetupFeedback('Configurazione salvata a caldo su StarDrive ESP32.', false);
    if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'SALVATO';
  } else if (cmd === 'MOTOR_CALIBRATE_STEPS') {
    const rep = msg.motor && msg.motor.calibration_report;
    const detail = rep
      ? `Calibrazione completata: Az=${rep.steps_per_deg_override_az} step/°, Alt=${rep.steps_per_deg_override_alt} step/°.`
      : 'Calibrazione passo da cielo completata.';
    showMotorSetupFeedback(detail, false);
    if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'CALIBRATO';
  }
}

function handleMotorErrorMessage(msg) {
  const errText = String(msg.error || 'Errore sconosciuto da StarDrive');
  state.motor.busy = false;
  state.motor.lastError = errText;
  const cmd = String(msg.for || '').toUpperCase();
  if (cmd.startsWith('MOTOR_GET_CONFIG') || cmd.startsWith('MOTOR_SET_CONFIG') || cmd.startsWith('MOTOR_CALIBRATE')) {
    showMotorSetupFeedback(`Errore: ${errText}`, true);
    if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'ERRORE';
  }
  renderMotorUi();
  renderHeaderConnectionStatus();
}

function showMotorSetupFeedback(text, isError = false) {
  const el = dom['motor-setup-feedback'];
  if (!el) return;
  el.textContent = text;
  el.classList.remove('hidden', 'is-error');
  if (isError) el.classList.add('is-error');
}

function hydrateMotorConfigInputs() {
  const c = state.motor.config;
  if (!c) return;
  if (dom['input-steps-deg-az']) dom['input-steps-deg-az'].value = String(c.steps_per_deg_az ?? 88.8889);
  if (dom['input-steps-deg-alt']) dom['input-steps-deg-alt'].value = String(c.steps_per_deg_alt ?? 88.8889);
  if (dom['input-teeth-wheel-az']) dom['input-teeth-wheel-az'].value = String(c.teeth_wheel_az ?? 200);
  if (dom['input-teeth-motor-az']) dom['input-teeth-motor-az'].value = String(c.teeth_motor_az ?? 20);
  if (dom['input-teeth-wheel-alt']) dom['input-teeth-wheel-alt'].value = String(c.teeth_wheel_alt ?? 200);
  if (dom['input-teeth-motor-alt']) dom['input-teeth-motor-alt'].value = String(c.teeth_motor_alt ?? 20);
  if (dom['input-motor-microsteps']) dom['input-motor-microsteps'].value = String(c.microsteps ?? 16);
  if (dom['input-motor-max-speed']) dom['input-motor-max-speed'].value = String(c.max_speed_deg_s ?? 4.0);
  if (dom['input-motor-accel']) dom['input-motor-accel'].value = String(c.accel_deg_s2 ?? 8.0);
  if (dom['toggle-motor-inv-az']) dom['toggle-motor-inv-az'].checked = Boolean(c.invert_az ?? c.inv_az);
  if (dom['toggle-motor-inv-alt']) dom['toggle-motor-inv-alt'].checked = Boolean(c.invert_alt ?? c.inv_alt);
  if (dom['motor-override-info']) {
    if (c.steps_per_deg_override_az || c.steps_per_deg_override_alt) {
      dom['motor-override-info'].textContent =
        `Override passi/grado attivo: Az=${c.steps_per_deg_override_az ?? 'auto'} · Alt=${c.steps_per_deg_override_alt ?? 'auto'} step/°.`;
    } else {
      dom['motor-override-info'].textContent = 'Override passi/grado: automatico da denti pulegge.';
    }
  }
}

function updateMotorPortOptions(availablePorts = [], activePort = null) {
  const sel = dom['select-motor-port'];
  if (!sel) return;
  const current = sel.value || 'auto';
  const ports = Array.isArray(availablePorts) ? availablePorts.filter(Boolean) : [];
  const defaults = ['/dev/ttyACM0', '/dev/ttyUSB0'];
  const merged = [...new Set([...ports, ...defaults])];
  sel.innerHTML = '<option value="auto">Auto (/dev/ttyACM* / /dev/ttyUSB*)</option>';
  for (const p of merged) {
    const opt = document.createElement('option');
    opt.value = p;
    opt.textContent = ports.includes(p) ? `${p} (rilevata)` : p;
    sel.appendChild(opt);
  }
  if (activePort && merged.includes(activePort)) {
    sel.value = activePort;
  } else if (current === 'auto' || merged.includes(current)) {
    sel.value = current;
  }
}

async function refreshStarDriveStatus({ silent = false } = {}) {
  try {
    const data = await apiFetchJson('/api/stardrive/status', { method: 'GET' }, 6000);
    if (data && data.type === 'MOTOR_STATUS') {
      handleMotorStatusMessage(data);
    }
  } catch (err) {
    if (!silent) {
      showMotorSetupFeedback(`Impossibile leggere stato StarDrive: ${err.message}`, true);
    }
    renderMotorUi();
  }
}

async function triggerMotorConnect() {
  const sel = dom['select-motor-port'];
  const port = sel ? sel.value : 'auto';
  if (state.fsm === AppState.SIMULATING) {
    initSimulatedStarDrive();
    showMotorSetupFeedback('Connesso al simulatore StarDrive (ESP32-S3 virtuale).', false);
    return;
  }
  if (dom['btn-motor-connect']) dom['btn-motor-connect'].disabled = true;
  if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'CONN...';
  showMotorSetupFeedback(`Tentativo connessione StarDrive su ${port === 'auto' ? 'auto-scan USB' : port}...`, false);
  try {
    const resp = await fetch(`${getApiBaseUrl()}/api/stardrive/connect`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ port }),
    });
    const data = await resp.json();
    if (data.motor) {
      handleMotorStatusMessage(data.motor);
    }
    if (!resp.ok || !data.ok) {
      throw new Error(data.error || 'Dispositivo StarDrive non rilevato.');
    }
    showMotorSetupFeedback(`Connesso a ${data.motor.firmware || 'StarDrive'} (${data.motor.transport?.port || port}).`, false);
  } catch (err) {
    showMotorSetupFeedback(`Connessione fallita: ${err.message}`, true);
    renderMotorUi();
  } finally {
    if (dom['btn-motor-connect']) dom['btn-motor-connect'].disabled = false;
  }
}

function isSystemAligned() {
  const hasLiveSolve = hasLiveSessionAutoAlignment();
  const hasSimSolve = Boolean(state.fsm === AppState.SIMULATING && state.telemetry && state.telemetry.solved);
  const hasSync = Boolean(state.config.offset);
  const backendAligned = Boolean(state.motor.aligned);
  return hasLiveSolve || hasSimSolve || hasSync || backendAligned;
}

function renderMotorUi() {
  const m = state.motor;
  const isConnected = Boolean(m.connected && m.state !== 'DISCONNECTED');
  const st = isConnected ? m.state : 'DISCONNECTED';
  const isMoving = st === 'SLEWING' || st === 'SETTLING' || st === 'VERIFYING' || st === 'NUDGING';

  // Centralized fail-closed visibility gating (shown when motors connected OR ?debug=1)
  if (typeof document !== 'undefined' && document.body) {
    document.body.classList.toggle('motors-connected', isConnected);
    document.body.classList.toggle('debug-mode', Boolean(state.debugMode));
  }
  const showMotors = shouldShowFeature(isConnected);
  if (dom['motor-goto-card']) dom['motor-goto-card'].classList.toggle('hidden', !showMotors);
  if (dom['motor-joystick-card']) dom['motor-joystick-card'].classList.toggle('hidden', !showMotors);
  if (dom['card-motor-setup']) dom['card-motor-setup'].classList.toggle('hidden', !showMotors);

  const portLabel = m.transport && m.transport.port ? m.transport.port : 'USB';
  updateMotorPortOptions(m.transport && m.transport.available_ports, isConnected ? m.transport?.port : null);

  if (dom['motor-setup-badge']) {
    dom['motor-setup-badge'].textContent = isConnected ? `CONNESSO · ${portLabel}` : 'NON RILEVATO';
  }
  if (dom['motor-setup-sub']) {
    dom['motor-setup-sub'].textContent = isConnected
      ? `${m.firmware || 'StarDrive'} · ${portLabel} (115200 baud)`
      : 'ESP32-S3 + 2× TMC2209 via USB NDJSON (115200 baud)';
  }
  if (dom['btn-motor-cfg-read']) dom['btn-motor-cfg-read'].disabled = !isConnected;
  if (dom['btn-motor-cfg-save']) dom['btn-motor-cfg-save'].disabled = !isConnected;
  if (dom['btn-motor-calibrate-steps']) dom['btn-motor-calibrate-steps'].disabled = !isConnected || isMoving;

  if (dom['motor-fw-meta']) {
    dom['motor-fw-meta'].textContent = isConnected ? (m.firmware ? `${m.firmware} · ${portLabel}` : portLabel) : 'USB';
  }

  if (dom['motor-state-badge']) {
    const b = dom['motor-state-badge'];
    b.textContent = isConnected ? st : 'NON RILEVATO';
    b.className = 'mini-badge';
    if (st === 'ERROR') b.classList.add('motor-badge-error');
    else if (st === 'TRACKING') b.classList.add('motor-badge-tracking');
    else if (isMoving) b.classList.add('motor-badge-active');
    else b.classList.add('motor-badge-idle');
  }

  // Stepper highlight: Slew -> Verifica Ottica -> Micro-correzione X/3 -> In Target + Tracking
  const stepSlew = dom['motor-step-slew'];
  const stepVerify = dom['motor-step-verify'];
  const stepNudge = dom['motor-step-nudge'];
  const stepTrack = dom['motor-step-track'];
  const allSteps = [stepSlew, stepVerify, stepNudge, stepTrack];
  allSteps.forEach((el) => el && el.classList.remove('is-active', 'is-done'));

  const attempt = m.progress.nudge_attempt || 0;
  const maxAtt = m.progress.max_nudge_attempts || 3;
  if (stepNudge) {
    stepNudge.textContent = attempt > 0 ? `Micro-corr. ${attempt}/${maxAtt}` : 'Micro-corr.';
  }
  if (stepTrack) {
    stepTrack.textContent = st === 'TRACKING' ? 'In Target + Track' : 'In Target';
  }

  if (st === 'SLEWING') {
    stepSlew && stepSlew.classList.add('is-active');
  } else if (st === 'SETTLING' || st === 'VERIFYING') {
    stepSlew && stepSlew.classList.add('is-done');
    stepVerify && stepVerify.classList.add('is-active');
  } else if (st === 'NUDGING') {
    stepSlew && stepSlew.classList.add('is-done');
    stepVerify && stepVerify.classList.add('is-done');
    stepNudge && stepNudge.classList.add('is-active');
  } else if (st === 'TRACKING') {
    stepSlew && stepSlew.classList.add('is-done');
    stepVerify && stepVerify.classList.add('is-done');
    if (attempt > 0) stepNudge && stepNudge.classList.add('is-done');
    stepTrack && stepTrack.classList.add('is-active');
  }

  // Progress spinner & live status detail
  if (dom['motor-progress-spinner']) {
    dom['motor-progress-spinner'].classList.toggle('hidden', !(isMoving || m.busy));
  }
  if (dom['motor-status-text']) {
    dom['motor-status-text'].textContent = m.statusMessage || 'Pronto';
  }
  if (dom['motor-telemetry-detail']) {
    if (st === 'SLEWING' || st === 'NUDGING') {
      const remAz = Number(m.progress.rem_az || 0);
      const remAlt = Number(m.progress.rem_alt || 0);
      dom['motor-telemetry-detail'].textContent = `Residuo: ΔAz ${remAz >= 0 ? '+' : ''}${remAz.toFixed(2)}° · ΔAlt ${remAlt >= 0 ? '+' : ''}${remAlt.toFixed(2)}°`;
    } else if (st === 'TRACKING') {
      const rAz = Number(m.tracking.rate_az_arcsec || 0);
      const rAlt = Number(m.tracking.rate_alt_arcsec || 0);
      const resStr = Number.isFinite(m.progress.residual_error_deg)
        ? ` · Err ${m.progress.residual_error_deg.toFixed(3)}°`
        : '';
      dom['motor-telemetry-detail'].textContent = `Track Az ${rAz.toFixed(1)}"/s · Alt ${rAlt.toFixed(1)}"/s${resStr}`;
    } else if (!m.motorsEnabled) {
      dom['motor-telemetry-detail'].textContent = 'Motori SBLOCCATI (movimento manuale libero)';
    } else if (Number.isFinite(m.progress.residual_error_deg)) {
      dom['motor-telemetry-detail'].textContent = `Ultimo errore ottico: ${m.progress.residual_error_deg.toFixed(3)}° (soglia ${m.toleranceDeg.toFixed(2)}°)`;
    } else {
      dom['motor-telemetry-detail'].textContent = 'Motori pronti · Anello chiuso attivo';
    }
  }

  // Explicit error box
  if (dom['motor-error-box']) {
    if (m.lastError) {
      dom['motor-error-box'].textContent = m.lastError;
      dom['motor-error-box'].classList.remove('hidden');
    } else {
      dom['motor-error-box'].classList.add('hidden');
    }
  }

  // Alignment safety gate for DRIVE TO
  const aligned = isSystemAligned();
  if (dom['motor-align-lock-hint']) {
    dom['motor-align-lock-hint'].classList.toggle('hidden', aligned);
  }

  // Buttons state
  if (dom['btn-motor-goto']) {
    dom['btn-motor-goto'].disabled = !isConnected || !aligned || isMoving || !state.activeTarget;
    dom['btn-motor-goto'].title = !isConnected
      ? 'Collega prima StarDrive via USB dalla scheda Setup'
      : aligned
        ? 'Avvia puntamento automatico ad anello chiuso (DRIVE TO)'
        : 'Allinea prima il telescopio (Sync / Plate Solve) per abilitare DRIVE TO';
  }
  if (dom['btn-motor-stop']) dom['btn-motor-stop'].disabled = !isConnected;
  if (dom['btn-joy-stop']) dom['btn-joy-stop'].disabled = !isConnected;
  if (dom['btn-motor-unlock']) dom['btn-motor-unlock'].disabled = !isConnected;
  if (dom['motor-track-label']) {
    dom['motor-track-label'].textContent = m.tracking.enabled ? 'Inseguimento: ON' : 'Inseguimento: OFF';
  }
  if (dom['btn-motor-track']) {
    dom['btn-motor-track'].disabled = !isConnected || isMoving;
    dom['btn-motor-track'].classList.toggle('btn-primary', Boolean(m.tracking.enabled));
    dom['btn-motor-track'].classList.toggle('btn-secondary', !m.tracking.enabled);
  }
  if (dom['motor-unlock-label']) {
    dom['motor-unlock-label'].textContent = m.motorsEnabled ? 'Sblocca Motori' : 'Blocca Motori';
  }
  // 8-Way Joystick buttons: ALWAYS usable when connected & not actively moving (even before alignment)
  document.querySelectorAll('.joy-btn[data-daz]').forEach((btn) => {
    btn.disabled = !isConnected || isMoving;
  });
}

function triggerMotorJoystickMove(dirAz, dirAlt) {
  if (!state.motor.connected || state.motor.state === 'DISCONNECTED') {
    if (state.debugMode) {
      state.motor.lastError = 'StarDrive non collegato — modalità debug.';
      renderMotorUi();
    }
    return;
  }
  if (state.config.wakeLockEnabled) requestWakeLock();

  const step = Number(state.motor.joyStepDeg) || 1.0;
  const speedDegS = Number(state.motor.joySpeedDegS) || 2.0;
  const dAz = Number((dirAz * step).toFixed(4));
  const dAlt = Number((dirAlt * step).toFixed(4));
  if (Math.abs(dAz) < 1e-6 && Math.abs(dAlt) < 1e-6) return;

  if (state.fsm === AppState.SIMULATING) {
    runSimulatedJoystickMove(dAz, dAlt);
    return;
  }

  state.motor.busy = true;
  state.motor.lastError = null;
  state.motor.statusMessage = `Joystick (ΔAz ${dAz >= 0 ? '+' : ''}${dAz.toFixed(2)}°, ΔAlt ${dAlt >= 0 ? '+' : ''}${dAlt.toFixed(2)}°, ${speedDegS.toFixed(1)}°/s)`;
  renderMotorUi();

  const ok = sendWsJson({
    type: 'motor_move_rel',
    d_az: dAz,
    d_alt: dAlt,
    speed_deg_s: speedDegS,
    mode: 'nudge',
  });
  if (!ok) {
    state.motor.busy = false;
    state.motor.lastError = 'WebSocket non connesso: impossibile inviare comando joystick al Raspberry Pi.';
    renderMotorUi();
  }
}

async function runSimulatedJoystickMove(dAz, dAlt) {
  stopSimulatedStarDrive();
  stopSimAutoSlew();
  const token = ++state.motor.simAbortToken;
  state.motor.motorsEnabled = true;
  state.motor.tracking.enabled = false;
  state.motor.lastError = null;
  state.motor.state = 'SLEWING';
  state.motor.statusMessage = `Joystick SIM (ΔAz ${dAz >= 0 ? '+' : ''}${dAz.toFixed(2)}°, ΔAlt ${dAlt >= 0 ? '+' : ''}${dAlt.toFixed(2)}°)`;
  renderMotorUi();

  const steps = 4;
  for (let i = 1; i <= steps; i++) {
    await new Promise((r) => setTimeout(r, 55));
    if (token !== state.motor.simAbortToken) return;
    state.simScopeAz = normalizeDeg(state.simScopeAz + dAz / steps);
    state.simScopeAlt = clamp(state.simScopeAlt + dAlt / steps, -89, 89.5);
    const rem = 1 - i / steps;
    state.motor.progress.rem_az = Number((dAz * rem).toFixed(3));
    state.motor.progress.rem_alt = Number((dAlt * rem).toFixed(3));
    emitSimulatedTelemetry();
    renderMotorUi();
  }
  state.motor.state = 'IDLE';
  state.motor.progress.rem_az = 0;
  state.motor.progress.rem_alt = 0;
  state.motor.statusMessage = 'Movimento joystick completato';
  renderMotorUi();
  renderHeaderConnectionStatus();
}

function triggerMotorGotoStart() {
  if (state.config.wakeLockEnabled) requestWakeLock();
  if (!isSystemAligned()) {
    state.motor.lastError = 'Allinea prima il telescopio (Sync / Plate Solve) per abilitare DRIVE TO.';
    renderMotorUi();
    return;
  }
  if (!state.activeTarget) {
    state.motor.lastError = 'Seleziona prima un bersaglio dal Catalogo.';
    renderMotorUi();
    return;
  }
  const t = state.activeTarget;
  const off = state.config.offset || { dAz: 0, dAlt: 0 };

  if (state.fsm === AppState.SIMULATING) {
    runSimulatedClosedLoopGoto(t, off);
    return;
  }

  state.motor.busy = true;
  state.motor.lastError = null;
  state.motor.statusMessage = `Avvio Drive-To verso ${t.name}...`;
  renderMotorUi();

  const ok = sendWsJson({
    type: 'goto_start',
    ra: t.ra,
    dec: t.dec,
    name: `${t.name} · ${t.commonName}`,
    offset_az: Number(off.dAz || 0),
    offset_alt: Number(off.dAlt || 0),
  });
  if (!ok) {
    state.motor.busy = false;
    state.motor.lastError = 'WebSocket non connesso: impossibile inviare goto_start al Raspberry Pi.';
    renderMotorUi();
  }
}

function triggerMotorEmergencyStop() {
  if (state.fsm === AppState.SIMULATING) {
    stopSimulatedMotorMotion('Stop di emergenza attivato');
    return;
  }
  state.motor.statusMessage = 'Invio STOP di emergenza...';
  renderMotorUi();
  const ok = sendWsJson({ type: 'goto_stop', reason: 'Stop di emergenza da PWA' });
  if (!ok) {
    state.motor.lastError = 'WebSocket non connesso: impossibile inviare goto_stop.';
    renderMotorUi();
  }
}

function triggerMotorToggleTracking() {
  if (state.config.wakeLockEnabled) requestWakeLock();
  const nextEnabled = !state.motor.tracking.enabled;
  const t = state.activeTarget;
  if (state.fsm === AppState.SIMULATING) {
    if (nextEnabled) {
      if (!t) return;
      startSimulatedTracking(t);
    } else {
      stopSimulatedMotorMotion('Inseguimento siderale disattivato');
    }
    return;
  }
  state.motor.busy = true;
  state.motor.statusMessage = nextEnabled ? 'Attivazione inseguimento siderale...' : 'Arresto inseguimento...';
  renderMotorUi();
  const ok = sendWsJson({
    type: 'motor_track',
    enabled: nextEnabled,
    ra: t ? t.ra : null,
    dec: t ? t.dec : null,
    name: t ? `${t.name} · ${t.commonName}` : '',
  });
  if (!ok) {
    state.motor.busy = false;
    state.motor.lastError = 'WebSocket non connesso: impossibile cambiare stato inseguimento.';
    renderMotorUi();
  }
}

function triggerMotorToggleEnable() {
  const nextEnabled = !state.motor.motorsEnabled;
  if (state.fsm === AppState.SIMULATING) {
    if (!nextEnabled) stopSimulatedMotorMotion('Motori sbloccati (movimento manuale libero)');
    state.motor.motorsEnabled = nextEnabled;
    if (nextEnabled) state.motor.statusMessage = 'Motori bloccati e pronti';
    renderMotorUi();
    return;
  }
  state.motor.busy = true;
  state.motor.statusMessage = nextEnabled ? 'Riattivazione coppia motori...' : 'Sblocco motori (enable: false)...';
  renderMotorUi();
  const ok = sendWsJson({ type: 'motor_enable', enabled: nextEnabled });
  if (!ok) {
    state.motor.busy = false;
    state.motor.lastError = 'WebSocket non connesso: impossibile inviare comando enable.';
    renderMotorUi();
  }
}

function triggerMotorReadConfig() {
  if (state.fsm === AppState.SIMULATING) {
    hydrateMotorConfigInputs();
    showMotorSetupFeedback('Configurazione letta da StarDrive Simulatore.', false);
    if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'LETTO (SIM)';
    return;
  }
  showMotorSetupFeedback('Lettura configurazione da ESP32 in corso...', false);
  if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'LETTURA...';
  if (!sendWsJson({ type: 'motor_get_config' })) {
    showMotorSetupFeedback('Errore: WebSocket non connesso al Raspberry Pi.', true);
    if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'ERRORE';
  }
}

function triggerMotorSaveConfig() {
  const payload = {
    steps_per_deg_az: Number(dom['input-steps-deg-az'] ? dom['input-steps-deg-az'].value : 88.8889),
    steps_per_deg_alt: Number(dom['input-steps-deg-alt'] ? dom['input-steps-deg-alt'].value : 88.8889),
    teeth_wheel_az: Number(dom['input-teeth-wheel-az'].value),
    teeth_motor_az: Number(dom['input-teeth-motor-az'].value),
    teeth_wheel_alt: Number(dom['input-teeth-wheel-alt'].value),
    teeth_motor_alt: Number(dom['input-teeth-motor-alt'].value),
    microsteps: Number(dom['input-motor-microsteps'].value),
    max_speed_deg_s: Number(dom['input-motor-max-speed'].value),
    accel_deg_s2: Number(dom['input-motor-accel'].value),
    invert_az: Boolean(dom['toggle-motor-inv-az'].checked),
    invert_alt: Boolean(dom['toggle-motor-inv-alt'].checked),
    inv_az: Boolean(dom['toggle-motor-inv-az'].checked),
    inv_alt: Boolean(dom['toggle-motor-inv-alt'].checked),
  };

  if (state.fsm === AppState.SIMULATING) {
    state.motor.config = { ...state.motor.config, ...payload };
    hydrateMotorConfigInputs();
    showMotorSetupFeedback('Configurazione salvata sul simulatore StarDrive.', false);
    if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'SALVATO (SIM)';
    return;
  }

  showMotorSetupFeedback('Salvataggio configurazione su ESP32 in corso...', false);
  if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'INVIO...';
  if (!sendWsJson({ type: 'motor_set_config', ...payload })) {
    showMotorSetupFeedback('Errore: WebSocket non connesso al Raspberry Pi.', true);
    if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'ERRORE';
  }
}

async function triggerMotorCalibrateSteps() {
  if (state.fsm === AppState.SIMULATING) {
    showMotorSetupFeedback('Calibrazione passo da cielo in corso (spostamento test 5°)...', false);
    if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'CALIBR...';
    if (dom['btn-motor-calibrate-steps']) dom['btn-motor-calibrate-steps'].disabled = true;
    await new Promise((r) => setTimeout(r, 900));
    const c = state.motor.config;
    const baseAz = (200 * c.microsteps * c.teeth_wheel_az) / (360 * Math.max(1, c.teeth_motor_az));
    const baseAlt = (200 * c.microsteps * c.teeth_wheel_alt) / (360 * Math.max(1, c.teeth_motor_alt));
    c.steps_per_deg_override_az = Number((baseAz * 1.012).toFixed(3));
    c.steps_per_deg_override_alt = Number((baseAlt * 0.994).toFixed(3));
    hydrateMotorConfigInputs();
    showMotorSetupFeedback(
      `Calibrazione SIM completata: Az=${c.steps_per_deg_override_az} step/°, Alt=${c.steps_per_deg_override_alt} step/°.`,
      false
    );
    if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'CALIBRATO';
    if (dom['btn-motor-calibrate-steps']) dom['btn-motor-calibrate-steps'].disabled = false;
    return;
  }

  showMotorSetupFeedback('Calibrazione passo da cielo avviata: spostamento test e doppia verifica ottica...', false);
  if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'CALIBR...';
  if (!sendWsJson({ type: 'motor_calibrate_steps', test_deg_az: 5.0, test_deg_alt: 5.0 })) {
    showMotorSetupFeedback('Errore: WebSocket non connesso al Raspberry Pi.', true);
    if (dom['motor-setup-badge']) dom['motor-setup-badge'].textContent = 'ERRORE';
  }
}

/* ---------- Browser-side Closed-Loop StarDrive Simulator ---------- */

function initSimulatedStarDrive() {
  state.motor.connected = true;
  state.motor.state = 'IDLE';
  state.motor.firmware = 'StarDrive-Sim v0.1.0';
  state.motor.motorsEnabled = true;
  state.motor.lastError = null;
  state.motor.statusMessage = 'StarDrive Simulatore pronto (anello chiuso)';
  state.motor.transport = { transport: 'simulated', port: 'sim://stardrive-esp32' };
  hydrateMotorConfigInputs();
  renderMotorUi();
  renderHeaderConnectionStatus();
}

function stopSimulatedStarDrive() {
  state.motor.simAbortToken += 1;
  if (state.motor.simTrackTimer) {
    clearInterval(state.motor.simTrackTimer);
    state.motor.simTrackTimer = null;
  }
}

function stopSimulatedMotorMotion(reason) {
  stopSimulatedStarDrive();
  state.motor.state = 'IDLE';
  state.motor.tracking.enabled = false;
  state.motor.tracking.rate_az_arcsec = 0;
  state.motor.tracking.rate_alt_arcsec = 0;
  state.motor.progress.rem_az = 0;
  state.motor.progress.rem_alt = 0;
  state.motor.statusMessage = reason || 'Fermato';
  state.motor.lastError = null;
  renderMotorUi();
  renderHeaderConnectionStatus();
}

function computeSimTrackingRates(target) {
  const now = new Date();
  const prev = new Date(now.getTime() - 500);
  const next = new Date(now.getTime() + 500);
  const { lat, lon } = state.config.location;
  const p1 = raDecToAltAz(target.ra, target.dec, lat, lon, prev);
  const p2 = raDecToAltAz(target.ra, target.dec, lat, lon, next);
  return {
    rateAz: Number((deltaAz(p1.az, p2.az) * 3600).toFixed(2)),
    rateAlt: Number(((p2.alt - p1.alt) * 3600).toFixed(2)),
  };
}

function startSimulatedTracking(target) {
  stopSimulatedStarDrive();
  const updateRates = () => {
    const { rateAz, rateAlt } = computeSimTrackingRates(target);
    state.motor.tracking.enabled = true;
    state.motor.tracking.rate_az_arcsec = rateAz;
    state.motor.tracking.rate_alt_arcsec = rateAlt;
    state.motor.state = 'TRACKING';
    state.motor.statusMessage = `In Target + Tracking (${target.name})`;
    renderMotorUi();
  };
  updateRates();
  state.motor.simTrackTimer = setInterval(() => {
    if (state.fsm !== AppState.SIMULATING || state.motor.state !== 'TRACKING') {
      stopSimulatedStarDrive();
      return;
    }
    updateRates();
  }, 2000);
}

async function runSimulatedClosedLoopGoto(target, offset) {
  stopSimulatedStarDrive();
  stopSimAutoSlew();
  const token = ++state.motor.simAbortToken;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const { lat, lon } = state.config.location;

  const getResidual = () => {
    const tgt = raDecToAltAz(target.ra, target.dec, lat, lon, new Date());
    const effAz = normalizeDeg(state.simScopeAz + state.simMechanicalBiasAz + (offset.dAz || 0));
    const effAlt = clamp(state.simScopeAlt + state.simMechanicalBiasAlt + (offset.dAlt || 0), -89, 89);
    const errAz = deltaAz(effAz, tgt.az);
    const errAlt = deltaAlt(effAlt, tgt.alt);
    const total = angularSeparation(effAz, effAlt, tgt.az, tgt.alt);
    return { tgt, errAz, errAlt, total };
  };

  state.motor.motorsEnabled = true;
  state.motor.lastError = null;
  state.motor.tracking.enabled = false;
  state.motor.progress.nudge_attempt = 0;

  const initial = getResidual();
  if (initial.tgt.alt < -2) {
    state.motor.state = 'ERROR';
    state.motor.lastError = `Bersaglio sotto l'orizzonte (Alt ${initial.tgt.alt.toFixed(1)}°): GoTo annullato.`;
    state.motor.statusMessage = 'GoTo annullato';
    renderMotorUi();
    return;
  }

  // 1. Coarse Slew (with intentional ~4% gear inaccuracy so nudge runs)
  const slewAz = initial.errAz;
  const slewAlt = initial.errAlt;
  state.motor.state = 'SLEWING';
  state.motor.statusMessage = `Slew verso ${target.name} (ΔAz ${slewAz >= 0 ? '+' : ''}${slewAz.toFixed(1)}°, ΔAlt ${slewAlt >= 0 ? '+' : ''}${slewAlt.toFixed(1)}°)`;
  const steps = 12;
  const actualFrac = 0.96;
  for (let i = 1; i <= steps; i++) {
    await sleep(90);
    if (token !== state.motor.simAbortToken) return;
    state.simScopeAz = normalizeDeg(state.simScopeAz + (slewAz * actualFrac) / steps);
    state.simScopeAlt = clamp(state.simScopeAlt + (slewAlt * actualFrac) / steps, -89, 89.5);
    const rem = 1 - i / steps;
    state.motor.progress.rem_az = Number((slewAz * rem).toFixed(3));
    state.motor.progress.rem_alt = Number((slewAlt * rem).toFixed(3));
    emitSimulatedTelemetry();
    renderMotorUi();
  }

  // 2. Closed-loop Settle -> Verify -> Nudge (max 3)
  for (let attempt = 0; attempt <= 3; attempt++) {
    state.motor.state = 'SETTLING';
    state.motor.statusMessage = 'Assestamento vibrazioni...';
    renderMotorUi();
    await sleep(350);
    if (token !== state.motor.simAbortToken) return;

    state.motor.state = 'VERIFYING';
    state.motor.statusMessage = 'Verifica ottica (Plate Solve)...';
    renderMotorUi();
    await sleep(450);
    if (token !== state.motor.simAbortToken) return;

    const res = getResidual();
    state.motor.progress.residual_error_deg = Number(res.total.toFixed(4));
    emitSimulatedTelemetry();

    if (res.total <= state.motor.toleranceDeg) {
      startSimulatedTracking(target);
      return;
    }

    if (attempt >= 3) {
      state.motor.state = 'ERROR';
      state.motor.lastError = `Centramento non raggiunto dopo 3 micro-correzioni (errore ${res.total.toFixed(3)}°).`;
      state.motor.statusMessage = 'Errore centramento';
      renderMotorUi();
      return;
    }

    state.motor.progress.nudge_attempt = attempt + 1;
    state.motor.state = 'NUDGING';
    state.motor.statusMessage = `Micro-correzione ${attempt + 1}/3 (ΔAz ${res.errAz >= 0 ? '+' : ''}${res.errAz.toFixed(2)}°, ΔAlt ${res.errAlt >= 0 ? '+' : ''}${res.errAlt.toFixed(2)}°)`;
    const nSteps = 5;
    for (let j = 1; j <= nSteps; j++) {
      await sleep(80);
      if (token !== state.motor.simAbortToken) return;
      state.simScopeAz = normalizeDeg(state.simScopeAz + res.errAz / nSteps);
      state.simScopeAlt = clamp(state.simScopeAlt + res.errAlt / nSteps, -89, 89.5);
      const rem = 1 - j / nSteps;
      state.motor.progress.rem_az = Number((res.errAz * rem).toFixed(3));
      state.motor.progress.rem_alt = Number((res.errAlt * rem).toFixed(3));
      emitSimulatedTelemetry();
      renderMotorUi();
    }
  }
}

/* ==========================================================================
   Camera Source: Static Test Sky Image (Upload / tests/sample_sky)
   ========================================================================== */

function setTestImageFeedback(message, isError = false) {
  const el = dom['test-image-feedback'];
  if (!el) return;
  if (!message) {
    el.classList.add('hidden');
    el.classList.remove('is-error');
    el.textContent = '';
    return;
  }
  el.textContent = message;
  el.classList.remove('hidden');
  el.classList.toggle('is-error', Boolean(isError));
}

function renderCameraSourceUi() {
  const isTest = state.cameraSource.source === 'test_image';
  const name = state.cameraSource.testImageName || 'immagine di test';

  if (dom['camera-source-badge']) {
    dom['camera-source-badge'].textContent = state.cameraSource.busy
      ? 'RISOLUZIONE...'
      : isTest
        ? 'TEST IMMAGINE'
        : 'CAMERA LIVE';
  }
  if (dom['btn-camera-source-live']) {
    dom['btn-camera-source-live'].classList.toggle('hidden', !isTest);
    dom['btn-camera-source-live'].disabled = state.cameraSource.busy;
  }
  if (dom['btn-load-sample-sky']) {
    const selVal = dom['select-sample-sky'] ? dom['select-sample-sky'].value : 'live';
    dom['btn-load-sample-sky'].disabled = state.cameraSource.busy || !selVal || selVal === 'live';
  }
  if (dom['live-test-image-banner']) {
    dom['live-test-image-banner'].classList.toggle('hidden', !isTest);
  }
  if (dom['live-test-image-name']) {
    dom['live-test-image-name'].textContent = name;
  }
}

async function refreshSampleSkyImages({ silent = false } = {}) {
  const sel = dom['select-sample-sky'];
  if (!sel) return;
  try {
    const data = await apiFetchJson('/api/camera/test-images', { method: 'GET' }, 6000);
    state.cameraSource.samples = Array.isArray(data.images) ? data.images : [];
    if (data.source === 'camera' || data.source === 'test_image') {
      state.cameraSource.source = data.source;
      state.cameraSource.testImageName = data.test_image_name || null;
    }
    sel.innerHTML = '';
    const liveOpt = document.createElement('option');
    liveOpt.value = 'live';
    liveOpt.textContent = 'Real-Time Capture (Camera Live)';
    if (state.cameraSource.source !== 'test_image') liveOpt.selected = true;
    sel.appendChild(liveOpt);

    for (const item of state.cameraSource.samples) {
      const opt = document.createElement('option');
      opt.value = item.filename;
      const fovTxt = item.fov_deg ? ` · ${item.fov_deg}°` : '';
      opt.textContent = `${item.label || item.filename}${fovTxt}`;
      if (state.cameraSource.source === 'test_image' && item.filename === state.cameraSource.testImageName) {
        opt.selected = true;
      }
      sel.appendChild(opt);
    }
    renderCameraSourceUi();
  } catch (err) {
    if (!silent) {
      setTestImageFeedback(`Impossibile leggere tests/sample_sky/: ${err.message}`, true);
    }
    sel.innerHTML = '<option value="live" selected>Real-Time Capture (Camera Live)</option>';
    renderCameraSourceUi();
  }
}

// Isolated auto-restore for Test Image Mode (3s after solve/error -> back to live camera)
const TEST_IMAGE_AUTO_RESTORE_MS = 3000;

function cancelTestImageAutoRestore() {
  if (state.cameraSource.autoRestoreTimer) {
    clearTimeout(state.cameraSource.autoRestoreTimer);
    state.cameraSource.autoRestoreTimer = null;
  }
}

function scheduleTestImageAutoRestore() {
  cancelTestImageAutoRestore();
  state.cameraSource.autoRestoreTimer = setTimeout(() => {
    state.cameraSource.autoRestoreTimer = null;
    returnToLiveCapture({ auto: true });
  }, TEST_IMAGE_AUTO_RESTORE_MS);
}

function _applyTestImageResult(data) {
  if (data.camera_source) {
    state.cameraSource.source = data.camera_source.source || 'test_image';
    state.cameraSource.testImageName = data.camera_source.test_image_name || null;
  }
  const tel = data.telemetry;
  if (tel && tel.type === 'TELEMETRY') {
    handleTelemetryMessage(tel);
  }
  renderCameraSourceUi();
  if (tel && tel.solved) {
    const constTxt = tel.constellation ? ` · ${tel.constellation}` : '';
    const raTxt = formatRA(tel.ra);
    const decTxt = formatDec(tel.dec);
    setTestImageFeedback(
      `[TEST] Plate Solve riuscito (${tel.stars} stelle, ${tel.matches} match, ${tel.solve_ms} ms${constTxt}): RA ${raTxt} · Dec ${decTxt}. Ripristino Camera Live tra 3s...`,
      false
    );
  } else {
    const errReason = (tel && tel.error) || 'nessuna corrispondenza stellare (verifica FOV / DB caricato).';
    setTestImageFeedback(
      `[TEST] Immagine caricata (${state.cameraSource.testImageName}), ma Plate Solve non agganciato: ${errReason} Ripristino Camera Live tra 3s...`,
      true
    );
  }
  scheduleTestImageAutoRestore();
}

async function loadSelectedSampleSky() {
  const sel = dom['select-sample-sky'];
  const sample = sel ? sel.value : '';
  if (!sample || sample === 'live') {
    if (state.cameraSource.source === 'test_image') {
      await returnToLiveCapture({ auto: false });
    }
    return;
  }
  cancelTestImageAutoRestore();
  state.cameraSource.busy = true;
  renderCameraSourceUi();
  setTestImageFeedback(`Caricamento e Plate Solving di "${sample}" in corso...`, false);
  try {
    const timeoutMs = Number(state.cameraSource.testSolveTimeoutMs) || 12000;
    const data = await apiFetchJson(
      '/api/camera/test-image',
      { method: 'POST', body: JSON.stringify({ sample, solve_timeout_ms: timeoutMs }) },
      Math.max(24000, timeoutMs + 8000)
    );
    _applyTestImageResult(data);
  } catch (err) {
    setTestImageFeedback(`Errore caricamento immagine test: ${err.message}`, true);
    if (state.cameraSource.source === 'test_image') scheduleTestImageAutoRestore();
  } finally {
    state.cameraSource.busy = false;
    renderCameraSourceUi();
  }
}

async function uploadTestSkyFile(file) {
  cancelTestImageAutoRestore();
  state.cameraSource.busy = true;
  renderCameraSourceUi();
  setTestImageFeedback(`Upload e Plate Solving di "${file.name}" in corso...`, false);
  try {
    const timeoutMs = Number(state.cameraSource.testSolveTimeoutMs) || 12000;
    const form = new FormData();
    form.append('file', file, file.name);
    form.append('solve_timeout_ms', String(timeoutMs));
    const resp = await fetch(`${getApiBaseUrl()}/api/camera/test-image`, {
      method: 'POST',
      body: form,
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok) {
      throw new Error(data.error || `HTTP ${resp.status}`);
    }
    _applyTestImageResult(data);
  } catch (err) {
    setTestImageFeedback(`Errore upload immagine test: ${err.message}`, true);
    if (state.cameraSource.source === 'test_image') scheduleTestImageAutoRestore();
  } finally {
    state.cameraSource.busy = false;
    renderCameraSourceUi();
  }
}

async function returnToLiveCapture({ auto = false } = {}) {
  cancelTestImageAutoRestore();
  state.cameraSource.busy = true;
  state.cameraSource.source = 'camera';
  state.cameraSource.testImageName = null;

  // Reset dropdown to Real-Time Capture and clear test overlay/banner immediately
  if (dom['select-sample-sky']) dom['select-sample-sky'].value = 'live';
  if (dom['live-test-image-banner']) dom['live-test-image-banner'].classList.add('hidden');
  if (dom['live-solved-panel']) dom['live-solved-panel'].classList.add('hidden');
  state.live.lastDebug = null;
  state.live.lastFieldContext = null;
  drawLiveOverlay(null);
  renderCameraSourceUi();

  setTestImageFeedback(
    auto ? 'Fine anteprima test (3s): ripristino Real-Time Capture...' : 'Ripristino Real-Time Capture (Camera Live) in corso...',
    false
  );
  try {
    const data = await apiFetchJson(
      '/api/camera/source',
      { method: 'POST', body: JSON.stringify({ source: 'live', set_camera_mode: 'live', exit_test_mode: true }) },
      12000
    );
    state.cameraSource.source = 'camera';
    state.cameraSource.testImageName = null;
    if (dom['select-sample-sky']) dom['select-sample-sky'].value = 'live';
    if (data.telemetry && data.telemetry.type === 'TELEMETRY') {
      handleTelemetryMessage(data.telemetry);
    }
    setTestImageFeedback('Sorgente ripristinata su Real-Time Capture (Camera Live).', false);
  } catch (err) {
    setTestImageFeedback(`Impossibile ripristinare la camera live: ${err.message}`, true);
  } finally {
    state.cameraSource.busy = false;
    renderCameraSourceUi();
  }
}

const restoreLiveCameraSource = returnToLiveCapture;

/* ==========================================================================
   Service Worker & Initialization
   ========================================================================== */

function registerServiceWorker() {
  if ('serviceWorker' in navigator && window.isSecureContext) {
    window.addEventListener('load', () => {
      navigator.serviceWorker
        .register('./sw.js', { scope: './' })
        .then((reg) => console.info('[SW] Registrato:', reg.scope))
        .catch((err) => console.warn('SW registration failed:', err));
    });
  }
}

let deferredInstallPrompt = null;

function isRunningStandalone() {
  return Boolean(
    (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ||
      window.navigator.standalone === true
  );
}

function isInstallDismissed() {
  try {
    return Boolean(window.localStorage && window.localStorage.getItem('sf_pwa_install_dismissed') === '1');
  } catch (_err) {
    return false;
  }
}

function markInstallDismissed() {
  try {
    if (window.localStorage) {
      window.localStorage.setItem('sf_pwa_install_dismissed', '1');
    }
  } catch (_err) {
    // Ignore localStorage restrictions
  }
  deferredInstallPrompt = null;
  if (dom['pwa-install-banner']) {
    dom['pwa-install-banner'].classList.add('hidden');
  }
}

function isIosSafari() {
  const ua = navigator.userAgent || '';
  const isIos = /iPad|iPhone|iPod/i.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  if (!isIos) return false;
  return /Safari/i.test(ua) && !/CriOS|FxiOS|EdgiOS|OPiOS|DuckDuckGo/i.test(ua);
}

function setSetupInstallFeedback(text, kind = 'info') {
  const fb = dom['setup-install-feedback'];
  if (!fb) return;
  if (!text) {
    fb.textContent = '';
    fb.className = 'inline-feedback hidden';
    return;
  }
  fb.textContent = text;
  fb.className = `inline-feedback ${kind === 'error' ? 'is-error' : ''}`.trim();
}

function isIosDevice() {
  const ua = navigator.userAgent || '';
  return /iPad|iPhone|iPod/i.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
}

function initPwaInstallPrompt() {
  const installCard = dom['card-pwa-install'];
  const setupInstallBtn = dom['btn-setup-install-app'];
  const banner = dom['pwa-install-banner'];
  const spinner = dom['pwa-install-spinner'];
  const icon = dom['pwa-install-icon'];
  const titleEl = dom['pwa-install-title'];
  const descEl = dom['pwa-install-desc'];
  const actionsEl = dom['pwa-install-actions'];
  const installBtn = dom['btn-pwa-install'];
  const dismissBtn = dom['btn-pwa-dismiss'];

  const hideAllInstallUI = () => {
    if (banner) banner.classList.add('hidden');
    if (installCard) installCard.classList.add('hidden');
  };

  if (isRunningStandalone()) {
    hideAllInstallUI();
    return;
  }

  // Always show the in-app Setup "Installa App" card when not standalone
  if (installCard) {
    installCard.classList.remove('hidden');
  }

  if (setupInstallBtn && !setupInstallBtn.dataset.boundSetupInstall) {
    setupInstallBtn.dataset.boundSetupInstall = '1';
    setupInstallBtn.addEventListener('click', async () => {
      if (deferredInstallPrompt) {
        setupInstallBtn.disabled = true;
        setSetupInstallFeedback('Apertura richiesta di installazione...', 'info');
        try {
          await deferredInstallPrompt.prompt();
          const choice = await deferredInstallPrompt.userChoice;
          if (choice && choice.outcome === 'accepted') {
            markInstallDismissed();
            hideAllInstallUI();
          } else {
            setSetupInstallFeedback('Installazione annullata. Puoi riprovare quando vuoi.');
          }
        } catch (_err) {
          setSetupInstallFeedback('Apri il menu del browser (⋮) → Installa app (no incognito).');
        } finally {
          deferredInstallPrompt = null;
          setupInstallBtn.disabled = false;
        }
        return;
      }

      if (isIosDevice()) {
        setSetupInstallFeedback('Apri in Safari, tocca Condividi → Aggiungi alla schermata Home.');
      } else {
        setSetupInstallFeedback('Apri il menu del browser (⋮) → Installa app (no incognito).');
      }
    });
  }

  // Listen globally for beforeinstallprompt and appinstalled
  window.addEventListener('beforeinstallprompt', (e) => {
    if (isRunningStandalone()) return;
    e.preventDefault();
    deferredInstallPrompt = e;
    setSetupInstallFeedback('');
    if (installCard) installCard.classList.remove('hidden');

    if (!window.location || window.location.protocol !== 'https:') return;
    if (isInstallDismissed() || !banner) return;
    if (titleEl) titleEl.textContent = 'Installa StarFinder';
    if (descEl) descEl.textContent = 'Aggiungila alla schermata Home per aprirla subito a tutto schermo.';
    if (installBtn) {
      installBtn.textContent = 'Installa';
      installBtn.classList.remove('hidden');
    }
    if (dismissBtn) dismissBtn.textContent = 'Non ora';
    if (actionsEl) actionsEl.classList.remove('is-single');
    banner.classList.remove('hidden');
  });

  window.addEventListener('appinstalled', () => {
    markInstallDismissed();
    hideAllInstallUI();
  });

  if (!window.location || window.location.protocol !== 'https:') return;
  if (isInstallDismissed() || !banner) return;

  if (dismissBtn && !dismissBtn.dataset.boundPwaDismiss) {
    dismissBtn.dataset.boundPwaDismiss = '1';
    dismissBtn.addEventListener('click', () => {
      markInstallDismissed();
    });
  }

  if (installBtn && !installBtn.dataset.boundPwaInstall) {
    installBtn.dataset.boundPwaInstall = '1';
    installBtn.addEventListener('click', async () => {
      if (!deferredInstallPrompt) return;
      installBtn.disabled = true;
      if (spinner) spinner.classList.remove('hidden');
      if (icon) icon.classList.add('hidden');
      if (descEl) descEl.textContent = 'Apertura richiesta di installazione...';
      try {
        await deferredInstallPrompt.prompt();
        const choice = await deferredInstallPrompt.userChoice;
        if (choice && choice.outcome === 'accepted') {
          markInstallDismissed();
          hideAllInstallUI();
        } else {
          banner.classList.add('hidden');
        }
      } catch (_err) {
        banner.classList.add('hidden');
      } finally {
        deferredInstallPrompt = null;
        installBtn.disabled = false;
        if (spinner) spinner.classList.add('hidden');
        if (icon) icon.classList.remove('hidden');
      }
    });
  }

  if (isIosSafari()) {
    if (titleEl) titleEl.textContent = 'Installa StarFinder';
    if (descEl) descEl.textContent = "Tocca l'icona Condividi in basso, poi scegli «Aggiungi alla schermata Home».";
    if (installBtn) installBtn.classList.add('hidden');
    if (dismissBtn) dismissBtn.textContent = 'Ho capito';
    if (actionsEl) actionsEl.classList.add('is-single');
    banner.classList.remove('hidden');
  }
}

async function checkHttpsCertificateAndUpgrade() {
  if (!window.location || window.location.protocol !== 'http:') return;
  const path = window.location.pathname || '/';
  if (path === '/cert' || path.startsWith('/cert/')) return;

  try {
    if (window.sessionStorage && window.sessionStorage.getItem('sf_skip_https') === '1') {
      return;
    }
  } catch (_storageErr) {
    // Ignore sessionStorage restrictions
  }

  const banner = dom['cert-upgrade-banner'];
  const spinner = dom['cert-banner-spinner'];
  const icon = dom['cert-banner-icon'];
  const titleEl = dom['cert-banner-title'];
  const detailEl = dom['cert-banner-detail'];
  const actionsEl = dom['cert-banner-actions'];
  const skipBtn = dom['btn-cert-skip'];

  if (skipBtn && !skipBtn.dataset.boundCertSkip) {
    skipBtn.dataset.boundCertSkip = '1';
    skipBtn.addEventListener('click', () => {
      try {
        if (window.sessionStorage) {
          window.sessionStorage.setItem('sf_skip_https', '1');
        }
      } catch (_storageErr) {
        // Ignore sessionStorage restrictions
      }
      if (banner) banner.classList.add('hidden');
    });
  }

  if (banner) {
    if (spinner) spinner.classList.remove('hidden');
    if (icon) icon.classList.add('hidden');
    if (actionsEl) actionsEl.classList.add('hidden');
    if (titleEl) titleEl.textContent = 'Verifica certificato HTTPS...';
    if (detailEl) detailEl.textContent = 'Controllo presenza Root CA StarFinder (10 anni) per attivare GPS e HTTPS...';
    banner.classList.remove('hidden');
  }

  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  let timedOut = false;
  const timerId = setTimeout(() => {
    timedOut = true;
    if (controller) controller.abort();
  }, 1500);

  try {
    const checkUrl = `https://${window.location.hostname}/StarFinderCA.crt`;
    await fetch(checkUrl, {
      method: 'HEAD',
      mode: 'no-cors',
      cache: 'no-store',
      signal: controller ? controller.signal : undefined,
    });
    clearTimeout(timerId);
    if (titleEl) titleEl.textContent = 'Certificato verificato';
    if (detailEl) detailEl.textContent = 'Passaggio automatico a HTTPS...';
    const targetHttps = `https://${window.location.host}${window.location.pathname}${window.location.search}${window.location.hash}`;
    window.location.replace(targetHttps);
  } catch (_err) {
    clearTimeout(timerId);
    if (banner) {
      if (spinner) spinner.classList.add('hidden');
      if (icon) icon.classList.remove('hidden');
      if (actionsEl) actionsEl.classList.remove('hidden');
      if (titleEl) titleEl.textContent = 'Attivazione GPS / HTTPS non attiva';
      if (detailEl) {
        detailEl.textContent = timedOut
          ? 'Verifica HTTPS scaduta (timeout 1.5s): il certificato StarFinder Root CA non è attivo su questo dispositivo. Puoi attivare il GPS su /cert o continuare in HTTP.'
          : 'Il certificato StarFinder Root CA non è ancora installato su questo dispositivo (necessario per GPS e PWA offline).';
      }
      banner.classList.remove('hidden');
    }
  }
}

function hydrateSetupInputs() {
  if (dom['app-version-badge']) dom['app-version-badge'].textContent = APP_VERSION;
  try {
    applyUiMode(localStorage.getItem('starfinder_ui_mode') === 'tech' ? 'tech' : 'observer');
  } catch (_err) {
    applyUiMode('observer');
  }
  applyBrightness(state.config.brightness);
  try {
    const savedRedShift = localStorage.getItem('starfinder_red_shift');
    const rawShift = savedRedShift !== null && savedRedShift !== '' ? Number(savedRedShift) : 0;
    const normalizedShift =
      typeof window.normalizeNightVisionMix === 'function'
        ? window.normalizeNightVisionMix(rawShift)
        : Math.round(clamp(Number.isFinite(rawShift) ? rawShift : 0, 0, 100) / 50) * 50;
    if (savedRedShift !== null && String(normalizedShift) !== savedRedShift) {
      localStorage.setItem('starfinder_red_shift', String(normalizedShift));
    }
    if (typeof window.applyNightVisionMix === 'function') {
      window.applyNightVisionMix(normalizedShift);
    }
  } catch (_err) {
    if (typeof window.applyNightVisionMix === 'function') window.applyNightVisionMix(0);
  }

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

const DEBUG_SESSION_KEY = 'sf_debug_mode';

function initDebugMode() {
  try {
    const param = new URLSearchParams(window.location.search).get('debug');
    if (param === '1') {
      window.sessionStorage.setItem(DEBUG_SESSION_KEY, '1');
      state.debugMode = true;
    } else if (param === '0') {
      window.sessionStorage.removeItem(DEBUG_SESSION_KEY);
      state.debugMode = false;
    } else {
      state.debugMode = window.sessionStorage.getItem(DEBUG_SESSION_KEY) === '1';
    }
  } catch (_err) {
    state.debugMode = false;
  }
  if (typeof document !== 'undefined' && document.body) {
    document.body.classList.toggle('debug-mode', state.debugMode);
  }
  return state.debugMode;
}

function shouldShowFeature(featureFlag) {
  return Boolean(featureFlag === true || state.debugMode === true);
}

function init() {
  initDebugMode();
  cacheDom();
  hydrateSetupInputs();
  pickInitialTarget();
  bindEvents();
  checkHttpsCertificateAndUpgrade();
  registerServiceWorker();
  initPwaInstallPrompt();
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
  refreshSampleSkyImages({ silent: true });
  refreshStarDriveStatus({ silent: true });
  renderMotorUi();
  renderHeaderConnectionStatus();
  syncFixedHeaderOffset();
  window.addEventListener('resize', syncFixedHeaderOffset);
}

document.addEventListener('DOMContentLoaded', init);
