# StarFinder (`v0.5.28`)

Sistema open-source di puntamento astronomico **Push-To** basato su **plate solving offline**, progettato per funzionare su hardware compatto a basso costo (**Raspberry Pi 2 Model B** + camera **OV5647 NoIR** con supporto multi-ottica **FOV 60° Standard** e **FOV 77° Wide / LED IR smontabili**) e controllabile da qualsiasi smartphone o tablet tramite una **Progressive Web App (PWA)** ottimizzata per la visione notturna.

---

## Architettura Ibrida

StarFinder separa nettamente il calcolo ottico a bordo telescopio dall'interfaccia utente su smartphone, comunicando su rete Wi-Fi locale (`StarFinder-AP` in Modalità Campo oppure Wi-Fi domestico in Modalità Casa/Aggiorna) tramite **HTTP/WS (`:80`)** e **HTTPS/WSS (`:443`)**:

![Architettura Ibrida StarFinder](docs/images/architettura-starfinder.png)

---

## Funzionalità Principali — Interfaccia Utente (PWA)

- **Interfaccia Notturna Adattiva:** Palette nativa ambra/oro ad alta leggibilità sul campo con slider di transizione fluida (0% → 100%) verso il Rosso Astronomico Puro OLED per la massima preservazione dell'adattamento al buio.
- **Guida Direzionale Push-To Potenziata:** Doppie frecce direzionali ad alta visibilità (`▲▲`, `▼▼`, `◄◄`, `►►`) con indicatori di scostamento e reticolo di puntamento in tempo reale.
- **Joystick Manuale a 8 Settori:** Tastierino radiale ergonomico (`N`, `NE`, `E`, `SE`, `S`, `SW`, `W`, `NW`) posizionato subito sotto la Guida Direzionale Push-To per il controllo manuale immediato dei motori StarDrive con micro-step.
- **Sonar Acustico di Prossimità (Web Audio API):** Generatore sonoro sintetizzato (zero file audio esterni) con toggle rapido `Audio: ON/OFF`, beep proporzionali alla separazione angolare (`520–880 Hz`, `1200 → 100 ms`), tono grave (`300 Hz`) in allontanamento e doppio chime armonico (`880 + 1320 Hz`) al centramento (`< 0.15°`).
- **Anteprime Visive Reali per Tutti i 154 Oggetti del Catalogo:** Fotografie reali a colori (DSS2 Color per 110 Messier, 20 NGC/IC e 16 stelle; foto NASA/JPL per Luna e 7 pianeti) in `pwa-client/assets/catalog/*.webp` (`80×80 px`, cache `CacheFirst`), mostrate a colori reali allo `0%` e virate gradualmente al rosso monocromatico puro fino al `100%` tramite lo slider Visione Notturna.

---

## Struttura del Repository

```text
StarFinder/
├── pi-server/                  # Backend Python 3.11+ (Raspberry Pi 2 / Simulazione PC)
│   ├── camera_capture.py       # Acquisizione grayscale (picamera2 / OpenCV / simulatore sintetico)
│   ├── config.py               # Configurazione UART LX200 (/dev/serial0) e parametri Autoguida
│   ├── guider.py               # Autoguida asincrona non-bloccante (FSM + Meade LX200 + Watchdog)
│   ├── imu_mpu6050.py          # Driver live I2C MPU-6050 (0x68, 25 Hz) + filtro complementare Alt/Az
│   ├── network_manager.py      # Gestione Wi-Fi (Hotspot Campo vs Casa, boot auto-switch 15s, fallback 30s) & OTA
│   ├── plate_solver.py         # Centroiding & plate solving offline (Tetra3 + fallback NumPy FOV 60° / 77°)
│   ├── ws_server.py            # Server asyncio + aiohttp (HTTP :80 + HTTPS :443, /ws, REST /api/*, hot-reload FOV)
│   ├── build_db.py             # Generatore database stellari .npz multi-ottica (FOV 60° & FOV 77°)
│   ├── test_solve.py           # Suite di test su campi stellari sintetici e immagini reali
│   ├── test_guider.py          # Suite di verifica FSM autoguida, LX200 UART e watchdog
│   ├── requirements.txt        # Dipendenze Python leggere
│   └── setup_pi.sh             # Setup dipendenze (incl. python3-picamera2), SSL e Hotspot Wi-Fi
│
├── pwa-client/                 # Frontend PWA Vanilla HTML5 / CSS3 / ES6+ JS (zero framework)
│   ├── index.html              # Interfaccia Notturna Adattiva (Ambra → Rosso Puro OLED) + filtro anti-flash
│   ├── manifest.json           # Manifest PWA store-ready (standalone, icone & screenshot)
│   ├── sw.js                   # Service Worker Network-First + CacheFirst Catalogo (starfinder-v0.5.28)
│   ├── assets/catalog/         # 154 foto reali a colori (DSS2 Color + NASA Pianeti/Luna, 80×80 WebP)
│   ├── icons/                  # Set icone PWA opache night-vision (180/192/512/maskable/32/ico)
│   ├── css/style.css           # Stili Night Vision adattivi, croce Push-To, joystick radiale 8 settori e safe-area iOS
│   └── js/
│       ├── app.js              # Controller UI, FSM, WebSocket client, Wake Lock & Simulatore interno
│       ├── astro_math.js       # JD, GMST/LST, RA/Dec ↔ Alt/Az, Offset Sync 1-Stella
│       ├── catalog.js          # 110 Messier + 20 NGC/Caldwell + 16 stelle + effemeridi pianeti
│       └── storage.js          # Persistenza locale (posizione, calibrazione, preferenze)
│
├── hardware/
│   ├── wiring/                 # Distinta base (BOM), pinout Raspberry Pi 2 e schemi GPIO / I2C / CSI / UART
│   │   ├── img/
│   │   │   └── raspberry-pi-2-model-b-pinout.jpg  # Diagramma pinout 40-pin e connettori RPi 2 Model B
│   │   └── README.md           # Guida collegamenti MPU-6050, camera CSI OV5647 e UART Meade LX200
│   └── enclosure/              # Documentazione quote meccaniche e futuri file CAD/STL (v0.4.0)
│       ├── stl/                # File pronti per slicing (.stl / .3mf)
│       ├── cad/                # File sorgente CAD (.scad / .f3d / .step)
│       └── README.md           # Quote camera 25×24mm, Pi 2, slitta Vixen/Synta e parametri PETG
│
├── docs/                       # Guide tecniche dettagliate
│   ├── MANUAL_NOTES.md         # Appunti vivi per aggiornamenti al manuale utente
│   ├── INSTALL_RASPBERRY_PI.md # Installazione passo-passo su Raspberry Pi OS Lite Bookworm
│   ├── CALIBRAZIONE_1_STELLA.md# Procedura sul campo di allineamento digitale 1-Stella
│   └── PROTOCOLLO_WEBSOCKET.md # Specifica completa messaggi JSON /ws e /api/status
│
├── AGENTS.md                   # Regole operative di progetto (manuale, HTTP first-access, sicurezza CA)
│
├── install.sh                  # Script di installazione rapida one-line per Raspberry Pi OS
├── check_version.sh            # Verifica versione locale installata e online su GitHub
├── update.sh                   # Script di aggiornamento rapido (git, dipendenze, restart systemd)
├── tests/                      # Suite di test CLI diagnostici (PWA, MPU-6050, Camera, Live MJPEG)
│   ├── run_all.sh              # Runner automatico con tabella riepilogativa [PASS/FAIL/SKIP]
│   ├── test_pwa_connection.py  # Verifica DB FOV 60°/77°, /api/camera/profile, HTTP (:80), HTTPS (:443) e WS/WSS
│   ├── test_network_manager.py # Verifica memoria 10 reti Wi-Fi, supervisore 3 fasi e /api/network/status (sicuro su SSH)
│   ├── test_dual_loop.py       # Verifica doppio loop notturno (1 FPS, 800ms/8x) e filtro anti-mosso > 3.0 °/s
│   ├── test_live_preview.py    # Verifica toggle WebSocket set_preview e telemetria solver_debug (Tab Live)
│   ├── test_mpu6050.py         # Lettura I2C MPU-6050 (0x68) su 5 campioni
│   ├── test_mpu_orientation.py # Test guidato orientamento assi Alt/Az sul telescopio
│   ├── test_camera.py          # Scatto foto reale OV5647 in tests/output/
│   └── test_camera_live.py     # Streaming MJPEG live (:8888) con parametri reali StarFinder
├── README.md                   # Panoramica e guida rapida
├── CHANGELOG.md                # Storico rilasci (Keep a Changelog)
├── ROADMAP.md                  # Piano evolutivo (v0.2.0 → v1.0.0)
└── .gitignore                  # Esclusioni Git (venv, cache, DB .npz rigenerabili)
```

---

## Distinta Base Hardware (BOM) & Collegamenti Rapidi

| Componente | Modello Consigliato | Interfaccia |
| :--- | :--- | :--- |
| **SBC** | Raspberry Pi 2 Model B (1 GB RAM) | Micro-USB 5V / 2A |
| **Camera (Standard 60°)** | Waveshare RPi Camera (F) OV5647 5MP NoIR (lente 4mm F2.0, **FOV ~60°**) | CSI-2 15-pin |
| **Camera (Wide 77°)** | Modulo OV5647 NoIR grandangolare con LED IR smontabili (**FOV ~77°**) | CSI-2 15-pin |
| **Wi-Fi Dongle** | TP-Link TL-WN725N (Nano USB) | USB 2.0 (AP `StarFinder-AP` / Client Wi-Fi) |
| **IMU (Live I2C)** | MPU-6050 (modulo GY-521, indirizzo `0x68`) | I2C1 (`Pin 03` GPIO2 SDA, `Pin 05` GPIO3 SCL, `3.3V`, `GND`) |

> Schema completo dei pin GPIO con **diagramma pinout del Raspberry Pi 2 Model B** ([`raspberry-pi-2-model-b-pinout.jpg`](hardware/wiring/img/raspberry-pi-2-model-b-pinout.jpg)), collegamenti MPU-6050 / CSI / UART LX200 e verifiche `i2cdetect` in **[hardware/wiring/README.md](hardware/wiring/README.md)**.

---

## Ottiche Camera Multi-FOV (`60°` / `77°`) & Modalità Rete dalla PWA

- **Switch Ottica a Caldo (`Ottica Camera (FOV)` nella scheda Setup):**
  - Supporta tre profili pre-calibrati con database dedicati (`pi-server/data/starfinder_fov30.npz`, `starfinder_fov60.npz` e `starfinder_fov77.npz`):
    - **`60° · OV5647 Standard`** (default)
    - **`77° · OV5647 Wide (LED smontabili)`**
  - La selezione dalla PWA (`GET`/`POST /api/camera/profile`) salva la preferenza in `pi-server/data/camera_profile.json` e ricarica a caldo il database nel plate solver aggiornando `fov_deg` nella telemetria WebSocket **senza riavviare il servizio**.
- **Modalità Rete `CAMPO (Hotspot)` vs `CASA / AGGIORNA (Wi-Fi)`:**
  - **Pillola persistente nell'header** sempre visibile (`CAMPO · Hotspot` in rosso notturno oppure `CASA · <SSID>` in ambra evidenziato) con accesso diretto alla card Rete.
  - **Auto-switch al boot (15s) & Fallback di sicurezza (30s):** all'avvio il Pi attende fino a 15 secondi la connessione a un Wi-Fi noto (es. router di casa); sul campo attiva automaticamente l'hotspot `StarFinder-AP` (`192.168.4.1`). Se un tentativo manuale di connessione a un nuovo Wi-Fi fallisce, torna automaticamente in Hotspot entro 30 secondi.
  - **Aggiornamento OTA da smartphone:** quando il Pi ha accesso a Internet, nella scheda **CASA / AGGIORNA** compare il pulsante **Aggiorna StarFinder** (`POST /api/system/update`, verifica versione semantica `v0.x.x` da `VERSION` / `origin/main` anche via `GET /api/update/check`).

---

## Hardware & 3D Enclosure

La cartella [hardware/enclosure/](hardware/enclosure/) raccoglie i file pronti per lo slicing in [`stl/`](hardware/enclosure/stl/) (`star_finder_box_base.3mf`, `star_finder_box_cap.3mf`, `star_finder_cam_box.3mf`, `star_finder_cam_cap.3mf`, slitta maschio `VIXEN_M.3mf` e base femmina `VIXEN_F.3mf`) e le quote meccaniche di riferimento per la stampa in **PETG nero opaco** (`25×24 mm` PCB camera OV5647, `85×56 mm` Raspberry Pi 2 Model B, attacco cercatore **Vixen / Synta**).

---

## Demo Online della PWA (GitHub Pages)

Il repository include il workflow automatico [`.github/workflows/pages.yml`](.github/workflows/pages.yml) che pubblica la cartella `pwa-client/` su GitHub Pages ad ogni push su `main` (senza modificare la struttura del progetto né il funzionamento locale sul Raspberry Pi).

Per attivare la demo online su GitHub:
1. Vai in **Settings → Pages** nel repository `debartoloa/StarFinder`.
2. Imposta **Source: GitHub Actions**.
3. Al termine del workflow la PWA sarà raggiungibile su **`https://debartoloa.github.io/StarFinder/`** (utilizzabile subito attivando il **Simulatore Interno** nella scheda *Camera & Setup*).

---

## Avvio Rapido in Modalità Simulazione (PC Windows / Linux / macOS)

Puoi provare l'intero sistema senza Raspberry Pi né camera fisica:

```bash
cd pi-server
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
# Linux / macOS
# source .venv/bin/activate

pip install -r requirements.txt

# 1. Genera entrambi i database stellari offline (FOV 60° e FOV 77°, mag <= 6.0)
python build_db.py --profile all

# 2. Esegui la suite di verifica del plate solver
python test_solve.py

# 3. Avvia server HTTP + WebSocket in modalità simulazione
python ws_server.py --simulate --port 8080
```

Apri il browser su **`http://localhost:8080`**. In alternativa, puoi usare il **Simulatore Interno** integrato nella PWA dalla scheda *Camera & Setup*.

---

## Installazione su Raspberry Pi (3 Semplici Passi)

Tutto il sistema (dipendenze OS, `python3-picamera2`, ESA Tetra3, **entrambi i database stellari `FOV 60°` & `FOV 77°`**, certificato SSL autofirmato, servizio `systemd` sulle porte **`80` (HTTP/WS) e `443` (HTTPS/WSS)**, Captive Portal e Hotspot Wi-Fi `StarFinder-AP`) si installa con un **unico comando**:

1. **Lancia l'installer one-line** sul tuo Raspberry Pi (Bookworm / Trixie 32-bit):
   ```bash
   curl -sSL https://raw.githubusercontent.com/debartoloa/StarFinder/main/install.sh | bash
   ```
2. **Collegati dal telefono al Wi-Fi `StarFinder-AP`** (password: **`starfinder123`**).
   *(Se hai installato il Pi tramite Wi-Fi domestico, riavvia il Pi o portalo sul campo affinché l'Hotspot si attivi senza interrompere la tua sessione SSH).*
3. **Apri [`http://starfinder.local/`](http://starfinder.local/)** (mai `https://` al primo accesso: la PWA verifica automaticamente la Root CA e ti guida su **`http://starfinder.local/cert`** se non è ancora installata).
   - **Sblocco GPS (Root CA 10 anni + Certificato server 180 giorni):** installa `StarFinderCA.crt` seguendo la pagina guidata **`http://starfinder.local/cert`** (su iPhone: *Impostazioni → Generali → VPN e gestione dispositivi → Installa*, poi *Generali → Info → Attendibilità certificati → Attiva*; su Windows: *Colloca tutti i certificati nel seguente archivio → Autorità di certificazione radice attendibili*). Una volta installata la CA, `http://starfinder.local/` passerà automaticamente a **`https://starfinder.local/`** abilitando GPS e PWA offline senza avvisi. Per compatibilità con i browser moderni (`ERR_CERT_VALIDITY_TOO_LONG`), la Root CA resta decennale invariata mentre il certificato server (`starfinder.local`) ha validità **180 giorni** ed è rinnovato automaticamente tramite `scripts/renew_server_cert.sh` e il timer systemd settimanale `starfinder-cert-renew.timer`.

> Consulta [docs/INSTALL_RASPBERRY_PI.md](docs/INSTALL_RASPBERRY_PI.md) per i dettagli su `systemd`, HTTPS/certificati, diagnostica alimentazione (`vcgencmd get_throttled`) e Captive Portal.  
> Per la chiavetta **TP-Link TL-WN725N (`0bda:8179`, RTL8188EUS)** in modalità AP su kernel Linux `6.18`, vedi [docs/RTL8188EUS_KERNEL_6_18_DKMS.md](docs/RTL8188EUS_KERNEL_6_18_DKMS.md).

---

## Aggiornamento Rapido

Puoi aggiornare StarFinder direttamente dallo smartphone nella scheda **Setup → CASA / AGGIORNA (Wi-Fi) → Aggiorna StarFinder**, oppure via SSH collegando il Raspberry Pi a Internet ed eseguendo:

```bash
~/StarFinder/check_version.sh
~/StarFinder/pi_health_check.sh [--json]
sudo ~/StarFinder/scripts/renew_server_cert.sh [--check|--force|--install-timer]
~/StarFinder/update.sh
```

Lo script scarica automaticamente le novità da GitHub (preservando i database stellari `.npz`, la preferenza ottica `camera_profile.json`, il virtualenv e la `StarFinder Root CA` decennale), genera eventuali database FOV mancanti (`60°` / `77°`), verifica/rinnova il certificato SSL server a **180 giorni** installando il timer settimanale `starfinder-cert-renew.timer`, aggiorna le dipendenze Python modificate, verifica `/etc/sudoers.d/starfinder-net` e riavvia `starfinder.service` su porte `80` e `443`. In alternativa puoi rilanciare direttamente l'installer one-line:

```bash
curl -sSL https://raw.githubusercontent.com/debartoloa/StarFinder/main/install.sh | bash
```

---

## Test CLI sul Raspberry Pi (`tests/`)

Per verificare rapidamente rete/PWA, MPU-6050, camera OV5647 e **StarDrive** (REST `/api/stardrive/*`, NDJSON `115200` baud su `/dev/ttyACM*` / `/dev/ttyUSB*`, `DTR=True`) direttamente dal terminale del Raspberry Pi:

```bash
# Suite automatica (PWA 80/443 + WS/WSS, MPU-6050 I2C, scatto camera)
~/StarFinder/tests/run_all.sh

# Plate solving offline su tutte le immagini di test in tests/sample_sky/
python ~/StarFinder/tests/test_plate_solve_images.py

# Include anche il test interattivo di orientamento fisico MPU-6050
~/StarFinder/tests/run_all.sh --interactive

# Streaming MJPEG live della camera (:8888) — richiede servizio fermo
sudo systemctl stop starfinder
~/StarFinder/pi-server/venv/bin/python ~/StarFinder/tests/test_camera_live.py
```

> Tutti i dettagli sui singoli script in [tests/README.md](tests/README.md).

---

## Allineamento Digitale a 1 Stella (Sul Campo)

1. Imposta la posizione GPS nella scheda **Camera & Setup** (o inserisci manualmente latitudine/longitudine).
2. Scegli una stella brillante dal **Catalogo** (es. *Vega*, *Sirio*, *Polare*, *Arturo*) e portala esattamente al centro dell'oculare del telescopio.
3. Premi **Allinea (1-Stella)** nella schermata **Push-To**: il sistema calcola e memorizza l'offset `(ΔAz, ΔAlt)` tra camera e oculare applicandolo a tutti i puntamenti successivi.

> Approfondimento in [docs/CALIBRAZIONE_1_STELLA.md](docs/CALIBRAZIONE_1_STELLA.md).

---

## Licenza

**Proprietaria — Uso Personale Non Commerciale (`All Rights Reserved`, `Copyright (c) 2026 debartoloa`).**

Il codice sorgente, la documentazione, gli schemi hardware e i file CAD/3D del contenitore sono di proprietà esclusiva dell'autore. L'uso è consentito solo per scopi personali, didattici e hobbistici non commerciali; è vietata qualsiasi riproduzione, distribuzione, modifica o sfruttamento commerciale senza autorizzazione scritta.

- Testo completo della licenza: [LICENSE](./LICENSE)
- Componenti open-source di terze parti e attribuzioni scientifiche: [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)
