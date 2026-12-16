# StarFinder — Project Handoff

> **Ultimo aggiornamento:** 2026-12-16  
> **Repository:** `debartoloa/StarFinder` (`origin/main`)  
> **Versione applicativa attuale:** `v0.5.4` (tag `v0.5.4`)

---

## 1. Stato Attuale & Versione

- **Branch principale:** `main` (allineata con `origin/main`)
- **Versione:** `v0.5.4` (centralizzata in `VERSION`, allineata in `pi-server/build_db.py`, `pwa-client/js/app.js`, `pwa-client/index.html`, `pwa-client/sw.js`, `README.md`, `CHANGELOG.md`)
- **Licenza:** Proprietaria / Solo uso personale non commerciale (`All Rights Reserved`, `Copyright (c) 2026 debartoloa`) in `LICENSE`, con attribuzioni open-source integrali in `THIRD_PARTY_NOTICES.md`.
- **Architettura Hardware:**
  - **SBC:** Raspberry Pi 2 Model B (5V ≥ 2A Micro-USB)
  - **Ottica:** Camera CSI OV5647 (5 MP) — profili DB selezionabili a caldo: `fov30` (`15°–40°`), `fov60` (`50°–65°`), `fov77` (`66°–88°`)
  - **IMU:** GY-521 / MPU-6050 su I2C1 (`0x68`, solo `smbus2` MIT)
  - **Motori (opzionale):** modulo esterno **StarDrive** (ESP32-S3 + 2× TMC2209) via USB CDC NDJSON (`115200` baud, `/dev/ttyACM0` / `/dev/ttyUSB0`, `DTR=True`, `RTS=False`)
  - **Connettività:** Wi-Fi USB (`wlan0`, auto-switch tra 10 reti note e HotSpot `StarFinder-AP` `192.168.4.1`)
- **Struttura Software:**
  - `pi-server/`: `ws_server.py` (HTTP/WS :80 + HTTPS/WSS :443), `motor_transport.py`, `motor_controller.py`, `plate_solver.py`, `build_db.py`, `camera_capture.py`, `imu_mpu6050.py`, `network_manager.py`, `guider.py`.
  - `pwa-client/`: PWA 100% Vanilla HTML/CSS/JS tema OLED night-vision rosso (4 tab: `Push-To`, `Catalogo`, `Live`, `Setup`, Wake Lock, card StarDrive sempre visibili in `Setup` e `Push-To`, card `Informazioni & Licenza`).
  - `tests/`: suite diagnostica CLI (`run_all.sh`, `test_goto_closed_loop.py`, `test_plate_solve_images.py`, `test_dual_loop.py`, `test_network_manager.py`, `test_live_preview.py`, `test_pwa_assets_and_bootstrap.py`) + dataset `tests/sample_sky/`.
  - `hardware/`: enclosure `.3mf` e anteprime (`enclosure/`), schema pinout originale SVG (`wiring/img/raspberry-pi-2-model-b-pinout.svg`).
  - `docs/`: protocollo WS/REST (`PROTOCOLLO_WEBSOCKET.md`), manuale tascabile A6 12 pagine & booklet A4 (`docs/manual/`), logo (`docs/assets/starfinder_logo.jpg`).

---

## 2. Completato nell'Ultima Sessione

- **`v0.3.0` — Integrazione opzionale StarDrive (Closed-Loop GoTo):** livello astratto `MotorTransport` (`UsbSerialTransport`, stub `WifiMotorTransport`, `SimulatedMotorTransport`), FSM `MotorController` (`SLEWING` → `SETTLING` → `VERIFYING` → `NUDGING` max 3× → `TRACKING`/`ERROR`), integrazione in `ws_server.py` e simulatore browser.
- **`v0.3.1` — OTA con versione semantica:** introdotto `VERSION`, endpoint `GET /api/update/check` (alias `/api/system/update/check`), messaggi PWA/backend basati su `v0.x.x` al posto dell'hash Git.
- **`v0.3.2` — Audit licenze e conformità:** creati `LICENSE` (proprietaria non commerciale) e `THIRD_PARTY_NOTICES.md` (testi integrali MIT, MIT-CMU, BSD-2/3-Clause, Apache-2.0); rimossi `python3-smbus` (GPL-2.0), `websockets` e mirror `brickbots/PiFinder`; sostituito il pinout JPG con schema vettoriale SVG originale; aggiornato manuale A6 e rigenerato booklet A4.
- **`v0.3.3` — Safety lock `DRIVE TO` & Joystick a 8 vie:** blocco di sicurezza `aligned == True` (Plate Solve o Sync 1-Stella via `SET_ALIGNMENT`) sia backend sia UI; pad joystick touch 3×3 con 4 direzioni cardinali + 4 diagonali simultanee (`move_rel` con `d_az` + `d_alt`), pulsante `STOP` centrale e Wake Lock automatico.
- **`v0.4.0` — Modalità Test Immagini Statiche del Cielo:** `CameraCapture` con `source = "camera" | "test_image"`, API `GET /api/camera/test-images`, `POST /api/camera/test-image` (upload PNG/JPG o sample) e `POST /api/camera/source`, dataset `tests/sample_sky/` (7 foto reali + 2 riferimenti sintetici 60°), banner `MODALITÀ TEST IMMAGINE` nella tab `Live`, test `tests/test_plate_solve_images.py`.
- **`v0.4.1` — Timeout 8000 ms, preprocessing & DB `fov30`:** timeout regolabile `1000–10000 ms` (default `8000 ms`) per immagini statiche, conversione 8-bit grayscale + resize max `1024 px` + sottrazione mediana locale 16×16, nuovo profilo `fov30` (`15°–40°`), visualizzazione range FOV in UI e ritaglio ~10° `ursa_major_crop_10deg.jpg`.
- **`v0.4.2` — Ottimizzazioni solver & completamento ESP32-S3 StarDrive:** priorità ai triangoli di stelle più brillanti, hot-reload DB immediato su immagini di test attive, ripristino garantito `fov60` in `test_plate_solve_images.py`, fix `DTR=True`/`RTS=False` per USB CDC ESP32-S3, NDJSON con `"id": N`, REST `/api/stardrive/*` e card **"Motori & GoTo (StarDrive)"** (`Setup`) e **"Controllo Motori StarDrive"** (`Push-To`) rese **sempre visibili**.
- **`v0.4.3` — Fix immagini panoramiche, filtro PSF & FOV asse maggiore:** mappatura overlay canvas su rettangolo reale `object-fit: contain` (`drawX`/`drawY`/`drawW`/`drawH` + redraw su `load`), filtro gaussiano PSF pure-NumPy (`sigma=1.1 px`) con rigetto 1-px/area `< 4 px`/eccentricità `> 0.92`, normalizzazione FOV sull'asse maggiore (`max(width, height)`), cache SW `starfinder-v0.4.3`.
- **`v0.4.4` — Set icone PWA opache night-vision (iOS/Android):** generatore Pillow `pwa-client/icons/generate_icons.py`, icone RGB opache `#0b0304` + mirino/stella `#ff3b30`/`#ff9500` in `pwa-client/icons/` (`180/192/512/maskable/32/ico`), sincronizzate in root `pwa-client/`, aggiornati `index.html`, `manifest.json`, `sw.js` (`starfinder-v0.4.4`), MIME `.ico` in `ws_server.py` e test asset PWA.
- **`v0.4.5` — Verifica completa dei 3 DB FOV (`fov30`, `fov60`, `fov77`):** aggiunti controllo/generazione automatica di `starfinder_fov30.npz` e riepilogo di tutti e 3 i database in `update.sh` e `install.sh` (corretto anche `${DB_FILE}` → `${DB_FILE_FOV60}` in `install.sh`), esteso `tests/test_pwa_connection.py` a tutti e 3 i profili.
- **`v0.4.6` — Feedback UI Wi-Fi & priorità automatica `50`:** spinner e disabilitazione su **Connetti al Wi-Fi** con polling su `/api/network/status`, banner esito verde (`Connesso a [SSID] (IP: ...)`) o rosso con errore `nmcli`, salvataggio profilo con `connection.autoconnect yes` e `connection.autoconnect-priority 50` in `network_manager.py`, verificati in `tests/test_network_manager.py`.
- **`v0.4.7` — Restyling UI notturno ambra scuro, croce Push-To & joystick radiale:** promosso il restyling definitivo in `index.html` e `style.css` con ambra scuro anti-abbagliamento (`#B87A32`/`#8F704B`/`#5E5044`), sfondo `#080A0F`, card `#11151E`, croce Push-To con doppie frecce SVG e joystick circolare radiale a 8 settori attorno a `STOP`.
- **`v0.4.8` — Filtro Visione Notturna (Rosso Puro) `0% → 100%`:** slider `#slider-red-shift` in **Setup** con interpolazione RGB in tempo reale (`applyNightVisionMix`), persistenza `localStorage` (`starfinder_red_shift`) pre-render anti-flash e copertura totale di UI e SVG (frecce Push-To, mirino, joystick radiale).
- **`v0.4.9` — Icona `apple-touch-icon` inline Base64 (`index.html`):** incorporata l'icona `180×180` RGB opaca come `data:image/png;base64,...` nel `<head>` per bypassare il blocco di download su iOS Safari con certificato HTTPS locale autofirmato.
- **`v0.4.10` — Ergonomia Push-To + Sonar Acustico Web Audio API:** spostata la card **Joystick Manuale (8 Direzioni)** subito sotto la **Guida Direzionale Push-To** e aggiunto feedback acustico sintetizzato di prossimità (`#btn-sonar-audio`, `AudioContext`, `520→880 Hz` in avvicinamento, `300 Hz` in allontanamento, doppio chime `880+1320 Hz` `< 0.15°`, pulizia timer su chiusura WS/tab nascosta).
- **`v0.5.0` — Anteprime Visive Ibride Offline (110 Messier WebP + SVG):** aggiunte 110 miniature reali DSS2 Red (`80×80` WebP, `180.6 KB` totali) in `pwa-client/assets/messier/`, helper `getCatalogThumbnailHTML()` con icone SVG astronomiche per NGC/pianeti/stelle e fallback `onerror`, miniature `42×42`/`36×36 px` nel Catalogo e in **TARGET ATTIVO** con filtro notturno dinamico `--thumb-filter` (`0%` ambra → `100%` rosso puro OLED), caching `CacheFirst` in `sw.js` e MIME `image/webp` in `ws_server.py`.
- **`v0.5.1` — Foto reali a colori per tutti i 154 oggetti & 0% colori naturali:** rimosse le icone SVG e `assets/messier/`, scaricate 154 foto reali a colori (`80×80` WebP) in `pwa-client/assets/catalog/` (DSS2 Color per 110 Messier + 20 NGC/IC + 16 stelle; foto NASA/JPL per Luna e 7 pianeti), `--thumb-filter: none` allo `0%` con viraggio graduale `1% → 100%` al rosso puro, cache `CacheFirst` `starfinder-catalog-v1` in `sw.js`.
- **`v0.5.2` — Miniature Wide-Field (22°) per tutte le 16 stelle:** rigenerate esclusivamente le 16 miniature `hip*.webp` con vista costellazione 22° FOV da `CDS/P/Mellinger/color` (contrasto + nitidezza), cache SW `starfinder-catalog-v2`.
- **`v0.5.3` — Fix permessi `sudo nmcli`, Ethernet `eth0` & Avahi mDNS:** rimosso `CapabilityBoundingSet=CAP_NET_BIND_SERVICE` / impostato `NoNewPrivileges=no` in `systemd`, `/etc/sudoers.d/starfinder-wifi` (`0440`), `deny-interfaces=wlan0` automatico in `/etc/avahi/avahi-daemon.conf` quando `eth0` è attivo, pulizia profili Wi-Fi duplicati + timeout `20s`, e stato simultaneo Ethernet + Hotspot in `network_manager.py` e Setup UI.
- **`v0.5.4` — Timeout Wi-Fi `30s` & verifica `wlan0:connected` su stessa subnet `eth0`:** portato il timeout connessione/DHCP a `30 s`, aggiunta `_check_wlan0_connected_to_ssid()` per considerare valida la connessione non appena `wlan0` è `connected` all'SSID target (evitando falsi ripristini di `StarFinder-AP`), verificato in `tests/test_network_manager.py`.
- **Test CLI verificati (tutti exit code 0):** `test_goto_closed_loop.py`, `test_pwa_assets_and_bootstrap.py`, `test_plate_solve_images.py` (inclusa `sky_real_07_wide_cygnus.jpg`), `test_dual_loop.py`, `test_live_preview.py`, `test_network_manager.py --unit-only`.

---

## 3. Problemi Noti / Attenzioni Operative

- **Nessun accesso diretto al Raspberry Pi:** l'aggiornamento sul Pi viene eseguito manualmente dall'utente tramite `~/StarFinder/update.sh`.
- **Database FOV stretti (~10°):** i frame reali a campo stretto (`~10° FOV`) in `tests/sample_sky/` mostrano correttamente l'estrazione stelle ma richiedono un database dedicato a quel FOV per il match astrometrico (attualmente disponibili `fov30` `15°–40°`, `fov60` `50°–65°`, `fov77` `66°–88°`).
- **Versioning:** restare in pre-release `v0.x.x` fino a conferma esplicita post-test sul campo prima di promuovere a `v1.0.0`.

---

## 4. Prossimi Passi Prioritari

1. Eseguire `~/StarFinder/update.sh` sul Raspberry Pi 2 per allineare `/home/pi/StarFinder` a `v0.5.4` (applica `NoNewPrivileges=no`, `/etc/sudoers.d/starfinder-wifi`, Avahi `deny-interfaces=wlan0` e mostra `eth0`/`wlan0`/`mDNS`), poi verificare `systemctl status starfinder* --no-pager`, `avahi-resolve -n starfinder.local` e la connessione Wi-Fi dalla scheda **Setup**.
2. Testare sul dispositivo fisico **StarDrive** il blocco di sicurezza `DRIVE TO` (prima/dopo `Plate Solve` o `SYNC`), il joystick a 8 direzioni (incluso diagonale simultaneo), lettura/salvataggio parametri NVS (`set_config`) ed eseguire `~/StarFinder/tests/run_all.sh`.
3. Eseguire calibrazione e test notturno sul campo: fuoco infinito OV5647 dalla tab `Live`, tasso di aggancio plate solver sui profili `fov60`/`fov77`/`fov30`, Sync 1-Stella e GoTo ad anello chiuso con inseguimento siderale.
4. Stampare e verificare `docs/manual/manual_a6_booklet_a4.html` (A4 fronte-retro) e valutare la promozione a `v1.0.0` solo dopo conferma post-test.
