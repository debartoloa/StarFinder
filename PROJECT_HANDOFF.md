# StarFinder — Project Handoff

> **Ultimo aggiornamento:** 2026-12-13  
> **Repository:** `debartoloa/StarFinder` (`origin/main`)  
> **Versione applicativa attuale:** `v0.3.2` (pre-release in sviluppo attivo; licenza proprietaria non commerciale & conformità terze parti)

Questo documento riassume lo stato completo del progetto **StarFinder** (cercatore elettronico Push-To & Plate Solver per telescopi Dobson/manuali) per consentire una ripresa immediata in qualsiasi nuova sessione di sviluppo o test sul campo.

---

## 1. Stato Repository & Sincronizzazione Raspberry Pi

- **Branch principale:** `main` (allineata con `origin/main`)
- **Ultimo tag rilasciato:** `v0.3.2`
- **Ultimi commit rilevanti su `origin/main`:**
  - `449233e` — Manuale tascabile A6 12 pagine print-ready, QR SVG & booklet A4 4-up (`docs/manual/`)
  - `fabff2b` — Tab `Live` nella PWA con preview camera on-demand e overlay grafico del plate solver (`v0.2.9`)
  - `35fa30a` — Anteprime isometriche 3D, vista esplosa e tabella `.3mf` in `hardware/enclosure/`
  - `6e38e36` — Auto-bootstrap `venv` in `tests/`, Screen Wake Lock nella PWA, icone HD night-vision (`v0.2.8`)
  - `e109606` — Sanity check gravità (15°), anti-teletrasporto (>10°) e `min_inliers >= 6` nel solver
  - `466f3ae` — Matematica 3D IMU con proiezione gravità su Azimut, wrap-around Roll ±180° e `imu_mount.json`
  - `0d69332` — Aggiunta dei 6 file `.3mf` del box e delle slitte Vixen in `hardware/enclosure/stl/`
  - `1681e17` — Doppio loop notturno 1 FPS (`800 ms` / gain `8.0`) e filtro anti-mosso giroscopico `> 3.0 °/s` (`v0.2.7`)
  - `9b3b212` — Gestore rete resiliente a 3 fasi con memoria delle ultime 10 reti Wi-Fi note (`v0.2.6`)

> **Nota sync Raspberry Pi 2 (`192.168.8.90`, utente `pi`):** i commit da `466f3ae` in poi (inclusi fix IMU 3D, sanity check solver, Wake Lock/icone `v0.2.8`, tab `Live` `v0.2.9`, anteprime 3D e manuale A6) sono stati lavorati esclusivamente sul repository locale e pushati su `origin/main`. Alla prossima accensione del Raspberry Pi 2, eseguire `~/StarFinder/update.sh` per allineare `/home/pi/StarFinder` e riavviare `starfinder.service`.

---

## 2. Architettura Hardware

| Componente | Modello / Specifica | Interfaccia / Note |
| :--- | :--- | :--- |
| **SBC** | Raspberry Pi 2 Model B (Raspberry Pi OS) | Alimentazione 5V stabilizzata via Micro-USB (`≥ 2A`) |
| **Sensore Ottico** | Camera CSI OV5647 (5 MP) con obiettivo M12 | Due profili ottici supportati a caldo: **Standard (~60° FOV)** e **Wide / LED IR smontabili (~77° FOV)** |
| **Sensore Inerziale (IMU)** | GY-521 / MPU-6050 (Accel + Gyro 6-DoF) | Bus I2C1 (`/dev/i2c-1`, indirizzo `0x68`); supporta qualsiasi orientamento meccanico nel box (anche capovolto con `Roll ≈ ±180°`) |
| **Connettività** | Wi-Fi USB (`wlan0`, NetworkManager / `nmcli`) | Switch automatico tra le ultime 10 reti note (Modalità Casa) e HotSpot `StarFinder-AP` (`192.168.4.1`, Modalità Campo) |
| **Montaggio Meccanico** | Slitta Vixen Maschio (`VIXEN_M`) su basetta Femmina (`VIXEN_F`) | Contenitore 3D modulare in PETG fissato sul tubo del telescopio Dobson |

---

## 3. Architettura Software

### 3.1 Backend Python (`pi-server/`)
Gestito dal servizio systemd `starfinder.service` con ambiente virtuale `pi-server/venv` (`--system-site-packages` per `python3-picamera2`).

- **`ws_server.py`**:
  - Doppio listener simultaneo nello stesso event loop `aiohttp`: **HTTP/WS (porta `80`)** e **HTTPS/WSS (porta `443`)** con certificato autofirmato (`/etc/starfinder/ssl/cert.pem`, scaricabile da `/cert` o `/starfinder.crt`).
  - **Architettura a doppio loop asincrono**:
    - *Loop IMU ad alta frequenza* (parallelo e non bloccante): legge sempre l'MPU-6050 reale su `0x68` se presente (anche in `--simulate`), garantendo fluidità del mirino Push-To.
    - *Loop Camera + Plate Solver notturno* a `1.0 FPS` fisso (`800 ms`, `AnalogueGain = 8.0`) con filtro anti-mosso giroscopico (`slewing: true` se velocità angolare `> 3.0 °/s`).
  - **Live Preview on-demand**: comando WebSocket `{"type": "set_preview", "enabled": true|false}` (default `false`); quando attivo invia `preview_frame` JPEG base64 (`≤ 480×360`, q=65) e `solver_debug` (`detected_stars`, `matched_stars`, `matched_asterisms`, `reasoning_steps`).
  - **API REST principali**: `/api/network/status`, `/api/wifi/scan`, `/api/wifi/connect`, `/api/network/hotspot`, `/api/system/update`, `/api/camera/profile` (`GET`/`POST` per switch a caldo tra `fov60` e `fov77`).
- **`imu_mpu6050.py`**:
  - Azimut calcolato tramite proiezione scalare del vettore giroscopico sul versore gravità $\hat{g}$, wrap-around angolare sul Roll per sensore capovolto, deadband anti-deriva e calibrazione opzionale `pi-server/data/imu_mount.json`.
- **`plate_solver.py` & database (`pi-server/data/`)**:
  - Cataloghi asterismi precompilati `starfinder_fov60.npz` e `starfinder_fov77.npz` (generati da `build_db.py`).
  - Filtri anti-falsi-positivi: sanity check Altitudine rispetto all'accelerometro (scarto se $|\Delta\text{Alt}| > 15^\circ$ o $\text{Alt} < -5^\circ$), filtro anti-teletrasporto (`> 10°` a telescopio fermo) e soglia `min_inliers >= 6`.
- **`network_manager.py`**:
  - Supervisore resiliente a 3 fasi: attesa 15s al boot per aggancio a una delle ultime 10 reti note → attivazione automatica HotSpot `StarFinder` (`192.168.4.1`) → monitoraggio client (`iw dev wlan0 station dump`, mai interrotto con utenti connessi; dopo 3 minuti senza client scansiona e riconnette solo se vede un SSID noto) + fallback a 20–30s su perdita segnale o password errata.
- **`motor_transport.py` & `motor_controller.py` (Modulo opzionale StarDrive `v0.3.0`):**
  - Trasporto astratto `MotorTransport` con `UsbSerialTransport` (115200 baud NDJSON, auto-scan `/dev/starfinder_motors` / `/dev/ttyACM*` / `/dev/ttyUSB*`, DTR/RTS safe, hot-plug reconnect), stub `WifiMotorTransport` e `SimulatedMotorTransport`.
  - FSM GoTo ad anello chiuso (`DISCONNECTED` → `IDLE` → `SLEWING` → `SETTLING` → `VERIFYING` → `NUDGING` max 3× → `TRACKING` / `ERROR`), soglia `0.08°`, aggiornamento tracking Alt-Az ogni 2s e calibrazione passo da cielo.
- **`camera_capture.py`**: acquisizione tramite `picamera2` (primario) con fallback e modalità `--simulate`.
- **`setup_pi.sh` / `install.sh` / `update.sh`**: provisioning idempotente (dipendenze `apt` incluso `python3-picamera2`, certificato SSL SAN 10 anni, riavvio automatico `starfinder.service` e verifica porte `80`/`443`).

### 3.2 Frontend PWA (`pwa-client/`)
Stack **100% Vanilla HTML5 / CSS3 / JS ES6+** (zero build step, zero framework), tema notturno rosso astronomico, installabile su iOS/Android (`manifest.json`, `sw.js`, `.well-known/assetlinks.json`, icone HD `icon-192.png`, `icon-512.png`, `icon-512-maskable.png`, `apple-touch-icon.png`, `favicon.svg`).

- **Header persistente**: stato connessione WS/WSS, pillola cliccabile stato rete (**`CAMPO · Hotspot`** vs **`CASA · <SSID>`**), pillola **Screen Wake Lock** (schermo sempre acceso con re-acquire su `visibilitychange`).
- **4 Schede nella barra inferiore**:
  1. **`Push-To`**: mirino astronomico night-vision, frecce direzionali Alt/Az, fusione IMU + Plate Solver, calibrazione 1-Stella.
  2. **`Live`**: preview camera on-demand con `<canvas>` overlay (stelle rilevate, inliers confermati, asterismi/triangoli, nomi stelle) e pannello testuale *"Ragionamento Plate Solver"* + pausa/controlli esposizione/gain.
  3. **`Catalogo`**: ricerca Messier/NGC/Stelle con filtro *"Solo sopra l'orizzonte"*.
  4. **`Setup`**: selettore **Ottica Camera (FOV 60° / 77°)**, segmented control **Connettività (`CAMPO` vs `CASA / AGGIORNA`)** con scansione Wi-Fi e pulsante OTA, acquisizione GPS HTTPS con persistenza `localStorage`.

### 3.3 Suite Diagnostica CLI (`tests/`)
Tutti gli script Python importano `tests/_venv_bootstrap.py` per auto-attivare trasparentemente `pi-server/venv/bin/python3` anche se lanciati con `python3` di sistema.

- `tests/run_all.sh` — orchestratore automatico (avvia `starfinder.service` per test rete, poi lo ferma per test hardware esclusivi e ripristina lo stato iniziale via `trap EXIT`; supporta `--interactive` / `--orientation` e `--axes`).
- `tests/test_pwa_connection.py` — HTTP 80, HTTPS 443, WebSocket WS/WSS, `/api/camera/profile`, presenza `.npz`.
- `tests/test_mpu6050.py`, `tests/test_mpu_orientation.py`, `tests/test_imu_axes.py` — diagnostica bus I2C `0x68`, orientamento 3D e test guidati Altitudine (`≥ 45°`) e Azimut (`≥ 90°`).
- `tests/test_camera.py`, `tests/test_camera_live.py` — scatto test + streaming MJPEG live su porta `8888` con `--fps` CLI e controllo FPS a caldo (`POST /api/fps`).
- `tests/test_dual_loop.py`, `tests/test_live_preview.py`, `tests/test_network_manager.py`, `tests/test_pwa_assets_and_bootstrap.py` — test unitari e di integrazione backend/PWA.

---

## 4. Enclosure 3D (`hardware/enclosure/`)

Tutti i modelli meccanici pronti allo slicing sono versionati in `hardware/enclosure/stl/` con relative anteprime isometriche in `hardware/enclosure/previews/` e vista esplosa in `hardware/enclosure/assembly_exploded.jpg`:

| File `.3mf` | Componente | Anteprima |
| :--- | :--- | :--- |
| `stl/VIXEN_F.3mf` | Basetta / Morsetto a coda di rondine Vixen Femmina (su telescopio) | `previews/VIXEN_F.png` |
| `stl/VIXEN_M.3mf` | Barra a coda di rondine Vixen Maschio (sotto il box) | `previews/VIXEN_M.png` |
| `stl/star_finder_box_base.3mf` | Guscio inferiore Raspberry Pi 2 + MPU-6050 | `previews/star_finder_box_base.png` |
| `stl/star_finder_box_cap.3mf` | Coperchio superiore con feritoia cavo flat CSI | `previews/star_finder_box_cap.png` |
| `stl/star_finder_cam_box.3mf` | Alloggiamento camera OV5647 | `previews/star_finder_cam_box.png` |
| `stl/star_finder_cam_cap.3mf` | Coperchio posteriore camera | `previews/star_finder_cam_cap.png` |

Dettagli su dimensioni reali (`X × Y × Z` mm), orientamento sul piatto e parametri di stampa (PETG, layer 0.2 mm, infill 20–30%) sono documentati in `hardware/enclosure/README.md`. La cartella `hardware/enclosure/cad/` è predisposta per eventuali sorgenti `.f3d` / `.step`.

---

## 5. Manuale d'Uso Tascabile A6 (`docs/manual/`)

Manuale completo pronto per la stampa commerciale (**A6 verticale `105mm × 148mm`, 12 pagine**):

- `docs/manual/manual_a6.html` + `docs/manual/manual_a6.css` — sorgente HTML/CSS print-ready (verificato a 12 pagine esatte senza overflow).
- `docs/manual/manual_a6_booklet_a4.html` — imposizione **4-up su 3 fogli A4 fronte-retro** (6 facciate → 2 libretti A6 completi per stampa).
- `docs/manual/build_manual.py` — script zero-dipendenze che rigenera i QR Code SVG (`assets/qr_wifi.svg`, `assets/qr_pwa.svg`) e l'imposizione A4.
- `docs/manual/assets/` — illustrazioni tecniche (`cover_illustration.jpg`, `assembly_exploded.jpg`), 4 screenshot mobile reali della PWA (`pwa_pushto.png`, `pwa_live.png`, `pwa_catalogo.png`, `pwa_setup.png`) e i 2 QR SVG.
- `docs/manual/README.md` — istruzioni di rigenerazione e stampa PDF.

---

## 6. Prossimi Passi Aperti

1. **Sincronizzazione sul Raspberry Pi 2 (`192.168.8.90`):**
   - Eseguire `~/StarFinder/update.sh` per portare sul Pi le modifiche `v0.2.8` e `v0.2.9` (fix IMU 3D, sanity check solver, Wake Lock, icone e tab `Live`).
   - Eseguire `~/StarFinder/tests/run_all.sh` e `~/StarFinder/tests/run_all.sh --axes` per validare sul dispositivo fisico l'orientamento 3D dell'MPU-6050 nel box definitivo.
2. **Calibrazione & Test sul Campo (Notturno):**
   - Eseguire la messa a fuoco fine all'infinito della ghiera M12 della OV5647 utilizzando la nuova tab **`Live`** (o `test_camera_live.py --fps 10`).
   - Verificare sotto cielo stellato reale il tasso di aggancio del plate solver con entrambi gli obiettivi (`60°` e `77°`), confermando le soglie (`800 ms`, gain `8.0`, `min_inliers >= 6`, sanity check `15°`, slew `3.0 °/s`).
   - Calibrare eventuale `pitch_offset_deg` / `yaw_sign` in `pi-server/data/imu_mount.json` sul tubo Dobson.
3. **Stampa & Verifica Manuale A6:**
   - Stampare una copia di prova da `docs/manual/manual_a6_booklet_a4.html` (A4 fronte-retro lato lungo) per verificare margini, piegatura e leggibilità dei QR Code su smartphone iOS/Android.
4. **Rilascio Stabile `v1.0.0` (solo dopo test sul campo):**
   - Eventuale aggiunta dei sorgenti CAD (`.f3d`/`.step`) in `hardware/enclosure/cad/`.
   - Solo dopo conferma esplicita post-test notturno sul campo, promuovere `APP_VERSION`, `CHANGELOG.md` e tag Git da `v0.2.x` a `v1.0.0`.
