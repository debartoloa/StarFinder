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

## 3. Endpoint HTTP Diagnostico

- **`GET /api/status`**: restituisce in JSON lo stato della Macchina a Stati Finiti (`ServerState`), modalità (`live` / `simulate`), versione (`v0.1.0`) e parametri correnti della camera.
