# StarFinder — Project Handoff

> **Ultimo aggiornamento:** 2026-12-18  
> **Repository:** `debartoloa/StarFinder` (`origin/main`)  
> **Versione applicativa attuale:** `v0.5.18` (tag `v0.5.18`, ultimo commit `ea690a9`)

---

## 1. Stato Attuale & Versione

- **Branch principale:** `main` (allineata con `origin/main`, ultimo tag `v0.5.18`)
- **Versione:** `v0.5.18` (centralizzata in `VERSION`, allineata in `pi-server/build_db.py`, `pwa-client/js/app.js`, `pwa-client/index.html`, `pwa-client/sw.js`, `README.md`, `CHANGELOG.md`)
- **Licenza:** Proprietaria / Solo uso personale non commerciale (`All Rights Reserved`, `Copyright (c) 2026 debartoloa`) in `LICENSE`, con attribuzioni open-source integrali in `THIRD_PARTY_NOTICES.md`.
- **Architettura Hardware & Rete/SSL:**
  - **SBC:** Raspberry Pi 2 Model B (5V ≥ 2A Micro-USB)
  - **Ottica:** Camera CSI OV5647 (5 MP) — profili DB selezionabili a caldo: `fov30` (`15°–40°`), `fov60` (`50°–65°`), `fov77` (`66°–88°`)
  - **IMU:** GY-521 / MPU-6050 su I2C1 (`0x68`, solo `smbus2` MIT)
  - **Motori (opzionale):** modulo esterno **StarDrive** (ESP32-S3 + 2× TMC2209) via USB CDC NDJSON (`115200` baud)
  - **Connettività & SSL:** Wi-Fi USB (`wlan0`, auto-switch tra 10 reti note e Hotspot `StarFinder-AP` `192.168.4.1`) + Ethernet `eth0`; **Root CA privata (10 anni)** in `/etc/ssl/starfinder-ca/` + `/var/www/starfinder-cert/` (`/cert` e `/StarFinderCA.crt`), Nginx reverse proxy su `:80`/`:443` verso backend interno `127.0.0.1:8080`.
- **Struttura Principale:**
  - `pi-server/`: `ws_server.py`, `sky_context.py`, `plate_solver.py`, `motor_transport.py`, `motor_controller.py`, `build_db.py`, `camera_capture.py`, `imu_mpu6050.py`, `network_manager.py`, `guider.py`.
  - `pwa-client/`: PWA 100% Vanilla HTML/CSS/JS tema notturno ambra → rosso puro OLED (`0% / 50% / 100%` discreti), header fisso con icona rete SVG e toggle **`Osservatore` / `Tecnico`**, 4 tab (`Push-To`, `Catalogo`, `Live`, `Setup`), rilevamento automatico Root CA (HTTP→HTTPS), banner installazione PWA (solo HTTPS), Wake Lock, Sonar Web Audio.
  - `docs/`: `MANUAL_NOTES.md`, `INSTALL_RASPBERRY_PI.md`, `PROTOCOLLO_WEBSOCKET.md`, **Manuale Tascabile A6 16 pagine** (`docs/manual/manual_a6.html`) e **Booklet A4 8 facciate** (`docs/manual/manual_a6_booklet_a4.html`).
  - `AGENTS.md`: regole di progetto (aggiornamento `docs/MANUAL_NOTES.md`, QR/link primo accesso sempre `http://`, divieto commit file certificati/chiavi).

---

## 2. Completato nell'Ultima Sessione (`v0.5.14` → `v0.5.18` + Manuale)

- **Boot pulito allineamento & gating LIVE-only (`v0.5.14`):** rimosso il falso ancoraggio IMU al boot in `pi-server/ws_server.py`; inizializzazione esplicita (`aligned=false`, `auto_aligned=false`, `last_auto_align_ts=null`, `solve_source=null`, `constellation=null`, `center_object=null`) su backend e `pwa-client/js/app.js`; impedito il ripristino di vecchi offset/stati di allineamento da `localStorage`; i badge **"Posizione sincronizzata"** e **"AUTO-ALLINEATO"** compaiono esclusivamente dopo un vero solve `live`.
- **Filtro Rosso / Visione Notturna a 3 step discreti (`v0.5.15`):** sostituito lo slider continuo in Setup con 3 pulsanti segmentati (`0% Spento`, `50% Intermedio`, `100% Rosso Puro`) e normalizzazione automatica `normalizeNightVisionMix()` di eventuali vecchi valori in `localStorage`.
- **Passaggio a Root CA privata (10 anni) & pulizia ZeroSSL/Dynu (`v0.5.16`–`v0.5.17`):**
  - Blindato `.gitignore` (`*.crt`, `*.key`, `*.pem`, `*.csr`, `*.p12`, `*.pfx`, `san.ext`, `certs/`, `ssl/`, `starfinder-ca/`).
  - Rimosso lo script obsoleto ZeroSSL `pi-server/setup_ssl_nginx.sh`, aggiornato `update.sh` e rimossi tutti i riferimenti a `starfinder.accesscam.org`, ZeroSSL e Dynu da `pwa-client/`.
  - Implementato `checkHttpsCertificateAndUpgrade()` in `pwa-client/js/app.js`: su `http:` (escluso `/cert` e saltato se `sessionStorage.sf_skip_https === '1'`), controlla `https://<host>/StarFinderCA.crt` (`HEAD`, `no-cors`, `no-store`, timeout `1500 ms`); se presente passa automaticamente a `https://`, altrimenti mostra il banner discreto `#cert-upgrade-banner` (*"Attiva GPS (consigliato)"* → `/cert` | *"Continua senza GPS"*).
- **Banner discreto installazione PWA (`v0.5.18`):** aggiunto `#pwa-install-banner` attivo solo su `https:`, non in standalone e non chiuso (`localStorage.sf_pwa_install_dismissed === '1'`), con supporto `beforeinstallprompt`/`appinstalled` (Android/Chrome/Edge) e guida dedicata iOS Safari. Aggiornati `id`, `start_url`, `scope` a `"/"` in `manifest.json`.
- **Regole di progetto & Manuale Utente A6 16 pagine (`ea690a9`):**
  - Creati `AGENTS.md` e `docs/MANUAL_NOTES.md`.
  - Riscritto integralmente `docs/manual/manual_a6.html` su **16 pagine A6** (preservando copertina, Sicurezza e Componenti; riducendo Installazione al solo *Allineamento Grossolano al Tubo* + rimando *Calibrazione 1-Stella* a Pag. 13), con QR Code rigorosamente **`http://starfinder.local`**, 5 nuovi mockup SVG (`cert_ios.svg`, `cert_android.svg`, `cert_windows.svg`, `cert_macos.svg`, `ui_header_modes.svg`), `build_manual.py` generalizzato e booklet A4 a 8 facciate.
  - Pagina **15 · Specifiche** (`16 / 16`) e testi residui convertiti in stile scheda tecnica commerciale (rimossi riferimenti a chip, librerie e indirizzi hardware interni).
- **Test verificati:** `node --check` (`app.js`, `storage.js`, `sw.js`), `py_compile`, `test_pwa_assets_and_bootstrap.py`, `test_dual_loop.py`, `test_network_manager.py --unit-only`, `test_plate_solve_images.py`, `test_goto_closed_loop.py`, `test_live_preview.py`, `build_manual.py` e verifica automatica consistenza manuale/commercializzazione (zero file `.crt`/`.key`/`.pem`/`.csr` tracciati).

---

## 3. Problemi Noti / Attenzioni Operative

- **Nessun accesso SSH diretto al Raspberry Pi:** l'aggiornamento sul Pi viene eseguito manualmente tramite `~/StarFinder/update.sh`.
- **Cache Service Worker PWA:** al primo aggiornamento su smartphone/browser, ricaricare la pagina per attivare `starfinder-v0.5.18`.
- **Screenshot PNG reali nel manuale:** i 4 screenshot mobile `docs/manual/assets/pwa_*.png` sono ancora quelli precedenti; se desiderato si possono sostituire in futuro con catture reali della `v0.5.18`.
- **Versioning:** restare in pre-release `v0.x.x` fino a conferma esplicita post-test notturno sul campo prima di promuovere a `v1.0.0`.

---

## 4. Prossimi Passi Prioritari

1. Eseguire `~/StarFinder/update.sh` sul Raspberry Pi 2 per allineare a `v0.5.18` e verificare sul campo il flusso completo: `http://starfinder.local` → rilevamento Root CA / `/cert` → passaggio automatico a `https://starfinder.local` → banner installazione PWA, pulsanti Filtro Rosso `0% / 50% / 100%` e boot neutro Push-To.
2. Stampare/controllare il nuovo manuale A6 ([`docs/manual/manual_a6.html`](docs/manual/manual_a6.html)) o il booklet A4 ([`docs/manual/manual_a6_booklet_a4.html`](docs/manual/manual_a6_booklet_a4.html)) e, se opportuno, aggiornare i 4 screenshot reali `docs/manual/assets/pwa_*.png`.
3. Testare sul dispositivo fisico **StarDrive** il blocco di sicurezza `DRIVE TO`, il joystick radiale a 8 direzioni, NVS (`set_config`) ed eseguire `~/StarFinder/tests/run_all.sh`.
4. Eseguire calibrazione e test notturno sul campo prima di valutare la rimozione della Modalità Test Immagine e la promozione a `v1.0.0`.
