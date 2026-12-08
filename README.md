# StarFinder (`v0.2.5`)

Sistema open-source di puntamento astronomico **Push-To** basato su **plate solving offline**, progettato per funzionare su hardware compatto a basso costo (**Raspberry Pi 2 Model B** + camera **OV5647 NoIR 60° FOV**) e controllabile da qualsiasi smartphone o tablet tramite una **Progressive Web App (PWA)** ottimizzata per la visione notturna.

---

## Architettura Ibrida

StarFinder separa nettamente il calcolo ottico a bordo telescopio dall'interfaccia utente su smartphone, comunicando su rete Wi-Fi locale (`StarFinder-AP`) tramite **HTTP + WebSocket JSON** sulla porta `8080`:

```text
┌─────────────────────────────────────────┐         Wi-Fi (StarFinder-AP)         ┌──────────────────────────────────────────┐
│     Raspberry Pi 2 Optical Unit         │ ◄────── WebSocket JSON (/ws) ───────► │     Smartphone Night-Vision PWA          │
│                                         │                                       │                                          │
│ • Camera OV5647 NoIR (4mm F2.0, FOV 60°)│   SET_LOCATION / SET_CAMERA           │ • Tema OLED Pure Black + Night Red       │
│ • Centroiding & Plate Solving (Tetra3)  │ ────────────────────────────────────► │ • GPS & Tempo Siderale Locale (LST)      │
│ • Server asyncio + aiohttp (:8080)      │ ◄──────────────────────────────────── │ • Conversione RA/Dec (J2000) ↔ Alt/Az    │
│ • (v0.2.0) Fusione IMU MPU6050 I2C      │   TELEMETRY (RA, Dec, Roll, Stars)    │ • Catalogo 110 Messier + NGC + Pianeti   │
└─────────────────────────────────────────┘                                       │ • Frecce Push-To & Sync 1-Stella         │
                                                                                  └──────────────────────────────────────────┘
```

---

## Struttura del Repository

```text
StarFinder/
├── pi-server/                  # Backend Python 3.11+ (Raspberry Pi 2 / Simulazione PC)
│   ├── camera_capture.py       # Acquisizione grayscale (picamera2 / OpenCV / simulatore sintetico)
│   ├── config.py               # Configurazione UART LX200 (/dev/serial0) e parametri Autoguida
│   ├── guider.py               # Autoguida asincrona non-bloccante (FSM + Meade LX200 + Watchdog)
│   ├── network_manager.py      # Gestione Wi-Fi (Hotspot Campo vs Client), scansione nmcli & OTA
│   ├── plate_solver.py         # Centroiding & plate solving offline (Tetra3 + fallback NumPy FOV 60°)
│   ├── ws_server.py            # Server asyncio + aiohttp (PWA statica :80/:8080 + WebSocket /ws + FSM)
│   ├── build_db.py             # Generatore database stellari .npz multi-ottica (FOV 60° & FOV 77°)
│   ├── test_solve.py           # Suite di test su campi stellari sintetici e immagini reali
│   ├── test_guider.py          # Suite di verifica FSM autoguida, LX200 UART e watchdog
│   ├── requirements.txt        # Dipendenze Python leggere
│   └── setup_pi.sh             # Wrapper retrocompatibile Hotspot Wi-Fi
│
├── pwa-client/                 # Frontend PWA Vanilla HTML5 / CSS3 / ES6+ JS (zero framework)
│   ├── index.html              # Interfaccia OLED Pure Black (#000000) + Night Red (#FF1E1E)
│   ├── manifest.json           # Manifest PWA store-ready (standalone, icone & screenshot)
│   ├── sw.js                   # Service Worker Network-First (starfinder-v0.2.5)
│   ├── css/style.css           # Stili Night Vision, dimmer globale e safe-area iOS Standalone
│   └── js/
│       ├── app.js              # Controller UI, FSM, WebSocket client, Wake Lock & Simulatore interno
│       ├── astro_math.js       # JD, GMST/LST, RA/Dec ↔ Alt/Az, Offset Sync 1-Stella
│       ├── catalog.js          # 110 Messier + 20 NGC/Caldwell + 16 stelle + effemeridi pianeti
│       └── storage.js          # Persistenza locale (posizione, calibrazione, preferenze)
│
├── hardware/
│   ├── wiring/                 # Distinta base (BOM) e schemi collegamenti GPIO / I2C / CSI
│   └── enclosure/              # Documentazione quote meccaniche e futuri file CAD/STL (v0.4.0)
│       ├── stl/                # File pronti per slicing (.stl / .3mf)
│       ├── cad/                # File sorgente CAD (.scad / .f3d / .step)
│       └── README.md           # Quote camera 25×24mm, Pi 2, slitta Vixen/Synta e parametri PETG
│
├── docs/                       # Guide tecniche dettagliate
│   ├── INSTALL_RASPBERRY_PI.md # Installazione passo-passo su Raspberry Pi OS Lite Bookworm
│   ├── CALIBRAZIONE_1_STELLA.md# Procedura sul campo di allineamento digitale 1-Stella
│   └── PROTOCOLLO_WEBSOCKET.md # Specifica completa messaggi JSON /ws e /api/status
│
├── install.sh                  # Script di installazione rapida one-line per Raspberry Pi OS
├── update.sh                   # Script di aggiornamento rapido (git, dipendenze, restart systemd)
├── tests/                      # Suite di test CLI diagnostici (PWA, MPU-6050, Camera, Live MJPEG)
│   ├── run_all.sh              # Runner automatico con tabella riepilogativa [PASS/FAIL/SKIP]
│   ├── test_pwa_connection.py  # Verifica HTTP (:80), HTTPS (:443) e WebSocket ws/wss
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
| **Camera** | Waveshare RPi Camera (F) OV5647 5MP NoIR (lente 4mm F2.0, FOV ~60°/67°) | CSI-2 15-pin |
| **Wi-Fi Dongle** | TP-Link TL-WN725N (Nano USB) | USB 2.0 (AP `StarFinder-AP`) |
| **IMU *(v0.2.0)*** | MPU6050 (modulo GY-521) | I2C1 (`GPIO2` SDA, `GPIO3` SCL, `3.3V`, `GND`) |

> Schema completo dei pin GPIO, verifica `i2cdetect` e dettagli meccanici in [hardware/wiring/README.md](hardware/wiring/README.md).

---

## Hardware & 3D Enclosure

La cartella [hardware/enclosure/](hardware/enclosure/) raccoglie le quote meccaniche di riferimento per il contenitore stampato in **PETG nero opaco** con attacco diretto a slitta cercatore **Vixen / Synta** (`25×24 mm` PCB camera OV5647, `85×56 mm` Raspberry Pi 2 Model B, paraluce M12 anti-riflesso). I file sorgenti OpenSCAD e gli STL pronti per la stampa saranno rilasciati nella milestone `v0.4.0`.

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

# 1. Rigenera il database stellare offline (FOV 60°, mag <= 6.0)
python build_db.py

# 2. Esegui la suite di verifica del plate solver
python test_solve.py

# 3. Avvia server HTTP + WebSocket in modalità simulazione
python ws_server.py --simulate --port 8080
```

Apri il browser su **`http://localhost:8080`**. In alternativa, puoi usare il **Simulatore Interno** integrato nella PWA dalla scheda *Camera & Setup*.

---

## Installazione su Raspberry Pi (3 Semplici Passi)

Tutto il sistema (dipendenze OS, ESA Tetra3, database stellare FOV 60°, servizio `systemd` sulla porta `80`, Captive Portal e Hotspot Wi-Fi `StarFinder-AP`) si installa con un **unico comando**:

1. **Lancia l'installer one-line** sul tuo Raspberry Pi (Bookworm / Trixie 32-bit):
   ```bash
   curl -sSL https://raw.githubusercontent.com/debartoloa/StarFinder/main/install.sh | bash
   ```
2. **Collegati dal telefono al Wi-Fi `StarFinder-AP`** (password: **`starfinder123`**).
   *(Se hai installato il Pi tramite Wi-Fi domestico, riavvia il Pi o portalo sul campo affinché l'Hotspot si attivi senza interrompere la tua sessione SSH).*
3. **Apri [`https://192.168.4.1/`](https://192.168.4.1/)** (oppure **`https://starfinder.local/`** / `https://<ip>/`; resta disponibile anche HTTP sulla porta `80`) sul browser dello smartphone e aggiungilo alla schermata Home come PWA offline.
   - **Sblocco GPS (HTTPS autofirmato):** alla prima apertura in `https://` accetta l'avviso del certificato locale (*Avanzate → Procedi*) oppure scarica il profilo da **`http://<ip>/starfinder.crt`** (su iPhone: *Impostazioni → Generali → VPN e gestione dispositivi → Installa*, poi *Generali → Info → Attendibilità certificati → Attiva*). Questo abilita `navigator.geolocation` (**Acquisisci GPS**) e le connessioni `wss://` anche dalla demo GitHub Pages.

> Consulta [docs/INSTALL_RASPBERRY_PI.md](docs/INSTALL_RASPBERRY_PI.md) per i dettagli su `systemd`, HTTPS/certificati, driver Wi-Fi `rtl8xxxu`, diagnostica alimentazione (`vcgencmd get_throttled`) e Captive Portal.

---

## Aggiornamento Rapido

Per aggiornare StarFinder all'ultima versione disponibile, collega il Raspberry Pi alla rete di casa (cavo LAN o Wi-Fi) ed esegui:

```bash
~/StarFinder/update.sh
```

Lo script scarica automaticamente le novità da GitHub (preservando database stellare `.npz` e virtualenv), aggiorna eventuali dipendenze Python modificate e riavvia `starfinder.service`. In alternativa puoi rilanciare direttamente l'installer one-line:

```bash
curl -sSL https://raw.githubusercontent.com/debartoloa/StarFinder/main/install.sh | bash
```

---

## Test CLI sul Raspberry Pi (`tests/`)

Per verificare rapidamente rete/PWA, MPU-6050 e camera OV5647 direttamente dal terminale del Raspberry Pi:

```bash
# Suite automatica (PWA 80/443 + WS/WSS, MPU-6050 I2C, scatto camera)
~/StarFinder/tests/run_all.sh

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

Progetto open-source rilasciato sotto licenza **MIT**.
