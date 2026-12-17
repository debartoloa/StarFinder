# StarFinder — Project Handoff

> **Ultimo aggiornamento:** 2026-12-17  
> **Repository:** `debartoloa/StarFinder` (`origin/main`)  
> **Versione applicativa attuale:** `v0.5.13` (tag `v0.5.13`)

---

## 1. Stato Attuale & Versione

- **Branch principale:** `main` (allineata con `origin/main`, ultimo tag `v0.5.13`)
- **Versione:** `v0.5.13` (centralizzata in `VERSION`, allineata in `pi-server/build_db.py`, `pwa-client/js/app.js`, `pwa-client/index.html`, `pwa-client/sw.js`, `README.md`, `CHANGELOG.md`)
- **Licenza:** Proprietaria / Solo uso personale non commerciale (`All Rights Reserved`, `Copyright (c) 2026 debartoloa`) in `LICENSE`, con attribuzioni open-source integrali in `THIRD_PARTY_NOTICES.md`.
- **Architettura Hardware:**
  - **SBC:** Raspberry Pi 2 Model B (5V ≥ 2A Micro-USB)
  - **Ottica:** Camera CSI OV5647 (5 MP) — profili DB selezionabili a caldo: `fov30` (`15°–40°`), `fov60` (`50°–65°`), `fov77` (`66°–88°`)
  - **IMU:** GY-521 / MPU-6050 su I2C1 (`0x68`, solo `smbus2` MIT)
  - **Motori (opzionale):** modulo esterno **StarDrive** (ESP32-S3 + 2× TMC2209) via USB CDC NDJSON (`115200` baud, `/dev/ttyACM0` / `/dev/ttyUSB0`, `DTR=True`, `RTS=False`)
  - **Connettività:** Wi-Fi USB (`wlan0`, auto-switch tra 10 reti note e HotSpot `StarFinder-AP` `192.168.4.1`) + Ethernet `eth0`
- **Struttura Software:**
  - `pi-server/`: `ws_server.py` (HTTP/WS :80 + HTTPS/WSS :443), `sky_context.py` (88 costellazioni IAU + 154 oggetti catalogo + asterismi), `plate_solver.py` (`min_inliers=5`, `max_stars=22`, `12000 ms`), `motor_transport.py`, `motor_controller.py`, `build_db.py`, `camera_capture.py`, `imu_mpu6050.py`, `network_manager.py`, `guider.py`.
  - `pwa-client/`: PWA 100% Vanilla HTML/CSS/JS tema notturno ambra → rosso puro OLED (`0%–100%`), header fisso (`position: fixed`) a riga singola con icona rete SVG dinamica e selettore globale **`Osservatore` / `Tecnico`**, 4 tab (`Push-To`, `Catalogo`, `Live`, `Setup`), 154 foto reali WebP, Wake Lock, Sonar Web Audio.
  - `tests/`: suite diagnostica CLI (`run_all.sh`, `test_goto_closed_loop.py`, `test_plate_solve_images.py`, `test_dual_loop.py`, `test_network_manager.py`, `test_live_preview.py`, `test_pwa_assets_and_bootstrap.py`) + dataset `tests/sample_sky/`.
  - `hardware/` & `docs/`: enclosure `.3mf`, schema pinout SVG originale, protocollo WS/REST, manuale tascabile A6 & booklet A4.

---

## 2. Completato nell'Ultima Sessione (`v0.5.4` → `v0.5.13`)

- **Fix falso timeout Wi-Fi PWA (`v0.5.4`–`v0.5.5`):** normalizzazione lowercase di `st.state`, verifica esplicita `wifi_mode === 'client'` + `wifi_ssid` / `wifi_ip` quando `eth0` è attivo, controllo finale autorevole prima del timeout; `update.sh` ora mostra `Versione : vx.x.x -> vy.y.y` invece degli hash Git.
- **Ottimizzazione Plate Solver per Raspberry Pi 2 (`v0.5.5`–`v0.5.6`):** soglia `min_inliers = 5` con residuo angolare `five_inlier_max_rmse_deg = 0.30°`, controllo stabilità IMU, early-exit immediato, cap a `22` stelle più luminose (`max_stars = 22`), eliminato cap `3500 ms` e portato timeout a `>= 12000 ms`.
- **Ordine DB FOV preset-only, Contesto Cielo IAU & "Campo Risolto" (`v0.5.7`):** rimossa forzatura `fov77` dal nome file (`wide`); nuovo modulo offline `pi-server/sky_context.py` (88 costellazioni IAU in italiano, proiezione nel FOV di tutti i 154 oggetti StarFinder con `(px_x, px_y)`, `center_object` e linee asterismi); riquadro **"Campo Risolto"** in **Live** con badge cliccabili verso Push-To e overlay costellazioni/oggetti; polling retry 20 s su porte `:80`/`:443` in `update.sh`.
- **Header fisso a riga singola, Icona Rete SVG & Modalità `Osservatore` / `Tecnico` (`v0.5.8`, `v0.5.11`):** `.app-header` con `position: fixed; top: 0; left: 0; right: 0; z-index: 1000;` e compensazione dinamica `--header-offset`; 4 icone SVG inline dinamiche (Wi-Fi / Hotspot / Ethernet / Wi-Fi barrato + badge rosso `ERROR`, rimosso `"OK"`); controlli luminosità/Wake Lock/rete dettagliata spostati in **Setup**; toggle globale `Osservatore` (default) / `Tecnico` persistito in `localStorage` (`starfinder_ui_mode`) con `.mode-observer .tech-only { display: none !important; }`.
- **Auto-allineamento Push-To, separazione Target vs Posizione & pulsazione mirino (`v0.5.9`–`v0.5.10`):** `auto_aligned` e `last_auto_align_ts` dal backend con ri-ancoraggio IMU automatico; barra **"Stai inquadrando:"** + `"Posizione sincronizzata"` distinta da **"OBIETTIVO (TARGET)"** (avvio neutro senza target preselezionato, invito cliccabile verso Catalogo, pulsante `Azzera`); pulsazione singola `@keyframes reticle-align-pulse` (~700 ms) + `"Allineato"` (~1.5 s) con cooldown anti-lampeggio di 3 s e vibrazione aptica opzionale (`25 ms`).
- **`Real-Time Capture (Camera Live)` & auto-ripristino 3 s Modalità Test Immagine (`v0.5.12`–`v0.5.13`):** prima voce predefinita `"live"` nel selettore sorgente, funzione unica `returnToLiveCapture()` richiamata dal timer `3000 ms` e dai pulsanti `Torna a Camera` (pulisce banner/overlay e invia `source: "live"` / `exit_test_mode: true`), isolamento totale dell'allineamento reale sia backend sia Push-To durante `test_image`.
- **Test verificati (tutti exit code 0):** `py_compile`, `node --check` (`app.js`, `sw.js`), `test_pwa_assets_and_bootstrap.py`, `test_network_manager.py --unit-only`, `test_dual_loop.py`, `test_plate_solve_images.py`.

---

## 3. Problemi Noti / Attenzioni Operative

- **Nessun accesso diretto al Raspberry Pi:** l'aggiornamento sul Pi viene eseguito manualmente dall'utente tramite `~/StarFinder/update.sh` (ora con riepilogo versione semantica e retry 20 s su porte `:80`/`:443`).
- **Cache Service Worker PWA:** al primo aggiornamento su smartphone/browser, ricaricare la pagina una seconda volta se il vecchio SW era ancora attivo per attivare `starfinder-v0.5.13`.
- **Versioning:** restare in pre-release `v0.x.x` fino a conferma esplicita post-test notturno sul campo prima di promuovere a `v1.0.0`.

---

## 4. Prossimi Passi Prioritari

1. Eseguire `~/StarFinder/update.sh` sul Raspberry Pi 2 per allineare a `v0.5.13` e verificare: header fisso durante lo scorrimento, icona rete SVG, toggle `Osservatore`/`Tecnico`, stato neutro Push-To senza target, `Real-Time Capture (Camera Live)` di default e ritorno automatico dopo 3 s dai sample test.
2. Testare sul dispositivo fisico **StarDrive** il blocco di sicurezza `DRIVE TO`, il joystick radiale a 8 direzioni, lettura/salvataggio NVS (`set_config`) ed eseguire `~/StarFinder/tests/run_all.sh`.
3. Eseguire calibrazione e test notturno sul campo: fuoco infinito OV5647, auto-allineamento Push-To con identificazione costellazione/oggetto e pulsazione mirino, Sync 1-Stella e GoTo closed-loop.
4. Valutare la rimozione definitiva della Modalità Test Immagine (ora isolata in `app.js`) e la promozione a `v1.0.0` dopo conferma post-test sul campo.
