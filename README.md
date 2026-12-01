# StarFinder (`v0.1.2`)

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
│   ├── plate_solver.py         # Centroiding & plate solving offline (Tetra3 + fallback NumPy FOV 60°)
│   ├── ws_server.py            # Server asyncio + aiohttp (PWA statica :8080 + WebSocket /ws + FSM)
│   ├── build_db.py             # Generatore database stellare .npz tarato a FOV 60° (mag ≤ 6.0)
│   ├── test_solve.py           # Suite di test su campi stellari sintetici e immagini reali
│   ├── requirements.txt        # Dipendenze Python leggere
│   └── setup_pi.sh             # Provisioning Raspberry Pi OS Bookworm 32-bit, AP e systemd
│
├── pwa-client/                 # Frontend PWA Vanilla HTML5 / CSS3 / ES6+ JS (zero framework)
│   ├── index.html              # Interfaccia OLED Pure Black (#000000) + Night Red (#FF1E1E)
│   ├── manifest.json           # Manifest PWA store-ready (standalone, icone & screenshot)
│   ├── sw.js                   # Service Worker Network-First (starfinder-v0.1.0)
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

## Installazione su Raspberry Pi (Bookworm / Trixie 32-bit)

### Installazione Rapida a Riga Singola (Consigliata)

Apri il terminale SSH sul tuo Raspberry Pi (es. **Raspberry Pi 2 Model B**) ed esegui:

```bash
curl -sSL https://raw.githubusercontent.com/debartoloa/StarFinder/main/install.sh | bash
```

Lo script [`install.sh`](install.sh) installa automaticamente le dipendenze di sistema (`python3-opencv`, `python3-numpy`, `python3-scipy`, `python3-smbus`, `i2c-tools`, `libopenblas-dev`), abilita I2C, clona/aggiorna il repository in `~/StarFinder`, crea l'ambiente virtuale Python con `--system-site-packages`, installa **ESA Tetra3** (`Pillow`, `tqdm`, `aiohttp`, `websockets`), scarica automaticamente il catalogo **Hipparcos** (`hip_main.dat`) e genera in modo idempotente il database `pi-server/data/starfinder_fov60.npz` (`min_fov=50`, `max_fov=65`, `mag ≤ 6.0`, attivando temporaneamente 1 GB di swap anti-OOM se la RAM è < 1.5 GB), configurando e avviando infine il servizio `systemd` (`starfinder.service`). Al termine stampa l'URL `http://<IP>:8080` su cui aprire la PWA.

### Configurazione Avanzata Hotspot (`StarFinder-AP`)

Se desideri configurare anche l'hotspot Wi-Fi dedicato `StarFinder-AP` (`192.168.4.1`) per l'uso completamente offline sul campo:

```bash
cd ~/StarFinder/pi-server
chmod +x setup_pi.sh
sudo ./setup_pi.sh
```

Al termine dell'installazione e al riavvio:
1. Connetti lo smartphone alla rete Wi-Fi locale (o a **`StarFinder-AP`**).
2. Apri **`http://<IP-DEL-PI>:8080`** (oppure `http://192.168.4.1:8080` con hotspot) e aggiungi la pagina alla schermata Home per usarla offline come PWA.

> Consulta [docs/INSTALL_RASPBERRY_PI.md](docs/INSTALL_RASPBERRY_PI.md) per i dettagli completi su `systemd` e diagnostica.

---

## Allineamento Digitale a 1 Stella (Sul Campo)

1. Imposta la posizione GPS nella scheda **Camera & Setup** (o inserisci manualmente latitudine/longitudine).
2. Scegli una stella brillante dal **Catalogo** (es. *Vega*, *Sirio*, *Polare*, *Arturo*) e portala esattamente al centro dell'oculare del telescopio.
3. Premi **Allinea (1-Stella)** nella schermata **Push-To**: il sistema calcola e memorizza l'offset `(ΔAz, ΔAlt)` tra camera e oculare applicandolo a tutti i puntamenti successivi.

> Approfondimento in [docs/CALIBRAZIONE_1_STELLA.md](docs/CALIBRAZIONE_1_STELLA.md).

---

## Licenza

Progetto open-source rilasciato sotto licenza **MIT**.
