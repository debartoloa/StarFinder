# Protocollo WebSocket JSON — StarFinder

Il backend (`pi-server/ws_server.py`) espone sulla porta **`8080`** sia i file statici della PWA (`/`) sia l'endpoint WebSocket **`/ws`**.

---

## 1. Messaggi Client → Server (PWA → Raspberry Pi)

### `SET_LOCATION`
Inviato all'apertura della connessione e ogni volta che l'utente aggiorna GPS o coordinate manuali.

```json
{
  "type": "SET_LOCATION",
  "lat": 39.81,
  "lon": 16.20,
  "utc": "2026-12-01T21:30:00Z"
}
```

### `SET_CAMERA`
Inviato (con debounce) quando l'utente regola esposizione, gain analogico o soglia stelle dalla scheda *Camera & Setup*.

```json
{
  "type": "SET_CAMERA",
  "exposure_ms": 600,
  "gain": 4.0,
  "threshold_sigma": 6.0
}
```
- `exposure_ms`: clamped tra `200` e `2000` ms.
- `gain`: clamped tra `1.0` e `16.0`.
- `threshold_sigma`: clamped tra `3.0` e `15.0`.

### Comandi Opzionali di Simulazione (`--simulate`)
- `{"type":"SIM_SLEW","ra":83.822,"dec":-5.391,"roll":12.4}` — sposta istantaneamente il cielo sintetico del backend.
- `{"type":"SIM_DRIFT","enabled":true}` — attiva/disattiva una deriva siderale/manuale simulata.

---

## 2. Messaggi Server → Client (Raspberry Pi → PWA)

### `TELEMETRY`
Emesso al termine di ogni ciclo di acquisizione + plate solving:

```json
{
  "type": "TELEMETRY",
  "solved": true,
  "ra": 83.822,
  "dec": -5.391,
  "roll": 12.4,
  "stars": 16,
  "matches": 14,
  "fov": 60.01,
  "solve_ms": 45,
  "exposure_ms": 600,
  "gain": 4.0,
  "threshold_sigma": 6.0,
  "mode": "live",
  "state": "LIVE",
  "version": "v0.1.0"
}
```

Quando il plate solving non trova abbastanza corrispondenze (es. cielo coperto, movimento rapido o troppo poche stelle):

```json
{
  "type": "TELEMETRY",
  "solved": false,
  "ra": null,
  "dec": null,
  "roll": null,
  "stars": 3,
  "matches": 0,
  "fov": null,
  "solve_ms": 12,
  "exposure_ms": 600,
  "gain": 4.0,
  "mode": "live",
  "state": "LIVE",
  "version": "v0.1.0"
}
```

---

## 3. Endpoint HTTP Diagnostici & Controllo Guida

- **`GET /api/status`**: restituisce in JSON lo stato della Macchina a Stati Finiti (`ServerState`), modalità (`live` / `simulate`), versione, telemetria e stato completo dell'autoguida (`guide`).
- **`GET /api/guide/status`**: restituisce lo stato corrente del modulo `Autoguider` (`GUIDE_STATUS`).
- **`POST /api/guide/command`**: esegue un comando guida via HTTP JSON (es. `{"type":"GUIDE_START"}`, `{"type":"GUIDE_STOP"}`, `{"type":"GUIDE_CONFIG","deadband":5.0,"max_pulse_ms":1500}`).

---

## 4. Comandi Autoguida & Protocollo Meade LX200 (`v0.2.0`)

### Comandi WebSocket Client → Server
- `{"type":"GUIDE_START","ra":83.822,"dec":-5.391}` — avvia la guida bloccando le coordinate (opzionali: usa l'ultimo solve valido) ed emette `:RG#` su UART.
- `{"type":"GUIDE_PAUSE","reason":"..."}` / `{"type":"GUIDE_RESUME"}` / `{"type":"GUIDE_STOP"}` — pausa, ripresa o arresto con invio immediato di `:Q#`.
- `{"type":"GUIDE_CALIBRATE","pulse_ms":300}` — esegue una sequenza di impulsi di calibrazione sui 4 punti cardinali.
- `{"type":"GUIDE_CONFIG","deadband":5.0,"gain_ra":15.0,"gain_dec":15.0,"max_pulse_ms":1500,"min_correction_interval_ms":500,"max_missed_frames":5}` — aggiorna i parametri di guida a caldo.
- `{"type":"GUIDE_PULSE","direction":"e","duration_ms":250}` — impulso manuale protetto dal watchdog (`max_pulse_ms`).

### Messaggio `GUIDE_STATUS` (Server → Client)
```json
{
  "type": "GUIDE_STATUS",
  "state": "GUIDING",
  "lock_ra": 83.822,
  "lock_dec": -5.391,
  "error_ra_arcsec": 2.4,
  "error_dec_arcsec": -1.1,
  "total_error_arcsec": 2.64,
  "last_pulse": {"direction": "e", "axis": "ra", "duration_ms": 180, "aborted": false},
  "missed_frames": 0,
  "max_missed_frames": 5,
  "stop_reason": null,
  "last_error": null,
  "uart": {"connected": true, "mock": false, "port": "/dev/serial0", "baudrate": 9600, "tx_count": 12, "rx_count": 1, "error_count": 0},
  "config": {"deadband_arcsec": 5.0, "gain_ra": 15.0, "gain_dec": 15.0, "max_pulse_ms": 1500, "min_correction_interval_ms": 500}
}
```

### Comandi Seriali Meade LX200 (UART `/dev/serial0`, 8N1)
- **Uscita verso DobsonPilot:** `:RG#` (avvio guida), `:Mn#`/`:Ms#`/`:Me#`/`:Mw#` seguiti da `:Qn#`/`:Qs#`/`:Qe#`/`:Qw#`, `:Q#` (arresto immediato / watchdog / safety stop).
- **Ingresso da controller esterno:** `:GVP#` → `StarFinder#`, `:Q#` → arresto immediato guida, `:DPGSTAT#` → stato sintetico `STATE,RA=...,DEC=...,MISS=...,UERR=...#`.

---

## 5. Modulo Motori Esterno StarDrive & Closed-Loop GoTo (`v0.3.0`)

### Comandi WebSocket Client → Server
- `{"type":"goto_start","ra":83.822,"dec":-5.391,"name":"M42","offset_az":0.0,"offset_alt":0.0,"tolerance_deg":0.08}` (alias `drive_to`, `slew`) — avvia la sequenza chiusa **Slew → Verifica Ottica → Micro-correzioni (max 3) → Inseguimento siderale**. Richiede `aligned == true` (Plate Solve valido o Sync 1-Stella), altrimenti viene rifiutato per sicurezza.
- `{"type":"motor_move_rel","d_az":-1.0,"d_alt":1.0,"mode":"nudge"}` (alias `motor_joystick`, `move_rel`) — movimento manuale relativo su uno o entrambi gli assi simultaneamente (supporta le 8 direzioni del joystick, sempre consentito anche prima dell'allineamento).
- `{"type":"SET_ALIGNMENT","aligned":true,"offset_az":0.0,"offset_alt":0.0,"star_name":"Vega"}` — sincronizza lo stato di allineamento manuale 1-Stella tra PWA e server.
- `{"type":"goto_stop","reason":"..."}` — stop di emergenza immediato (`{"cmd":"stop","emergency":true}` verso ESP32).
- `{"type":"motor_track","enabled":true,"ra":83.822,"dec":-5.391}` — attiva/disattiva manualmente l'inseguimento siderale Alt-Az.
- `{"type":"motor_enable","enabled":false}` — blocca o sblocca i motori stepper (movimento manuale libero).
- `{"type":"motor_get_config"}` / `{"type":"motor_set_config","teeth_wheel_az":200,...}` — legge o aggiorna a caldo i parametri su StarDrive ESP32.
- `{"type":"motor_calibrate_steps","test_deg_az":5.0,"test_deg_alt":5.0}` — esegue spostamento di test + doppio Plate Solve e applica `steps_per_deg_override`.

### Messaggio `MOTOR_STATUS` (Server → Client)
Emesso alla connessione e ad ogni cambio stato FSM (`DISCONNECTED`, `IDLE`, `SLEWING`, `SETTLING`, `VERIFYING`, `NUDGING`, `TRACKING`, `ERROR`) o evento `progress`:
```json
{
  "type": "MOTOR_STATUS",
  "connected": true,
  "state": "SLEWING",
  "firmware": "StarDrive v0.1.0",
  "motors_enabled": true,
  "solver_suspended": true,
  "status_message": "Slew verso M42 (ΔAz +10.00°, ΔAlt +6.00°)",
  "last_error": null,
  "progress": {"rem_az": 4.2, "rem_alt": 2.1, "mode": "slew", "nudge_attempt": 0, "max_nudge_attempts": 3, "residual_error_deg": null},
  "tracking": {"enabled": false, "rate_az_arcsec": 0.0, "rate_alt_arcsec": 0.0},
  "tolerance_deg": 0.08
}
```

### Endpoint REST Motori
- `GET /api/motor/status` — stato corrente `MOTOR_STATUS`.
- `GET /api/motor/config` / `POST /api/motor/config` — lettura/scrittura configurazione pulegge e motori ESP32.
- `POST /api/motor/command` — esecuzione comandi `GOTO_START`, `GOTO_STOP`, `MOTOR_TRACK`, `MOTOR_ENABLE`, `MOTOR_CALIBRATE_STEPS`.
