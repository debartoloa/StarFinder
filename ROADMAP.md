# Roadmap di Sviluppo — StarFinder

Pianificazione evolutiva di **StarFinder** dalla prima release funzionante (`v0.1.0`) fino alla versione stabile (`v1.0.0`).

---

## `v0.1.0` — Fondamenta & Simulazione (Attuale)
- Server HTTP/WebSocket `asyncio` + `aiohttp` disaccoppiato dalla PWA.
- Plate solver offline FOV 60° (`tetra3` + fallback geometrico NumPy) con modalità `--simulate`.
- PWA Night Vision (`#000000` / `#FF1E1E`) con matematica `RA/Dec ↔ Alt/Az`, catalogo 110 Messier + NGC + pianeti, calibrazione 1-stella e simulatore interno.

---

## `v0.2.0` — Ottimizzazione Hardware & Field Test
- **Fusione Inerziale IMU `MPU6050` (GY-521):** integrazione delle letture ad alta frequenza di giroscopio e accelerometro su bus I2C del Raspberry Pi 2 per interpolare in modo fluido il puntamento tra un plate solve e l'altro durante lo spostamento manuale del telescopio.
- **Auto-Dimming Intelligente:** attenuazione automatica progressiva della luminosità dello schermo quando il telescopio rimane stazionario su un oggetto, per preservare al massimo l'adattamento al buio.
- **Persistenza & UX *One-Star Alignment*:** perfezionamento del flusso rapido di allineamento a 1 stella con salvataggio persistente dell'offset ottico camera-oculare in `localStorage` e profilo multi-oculare.

---

## `v0.3.0` — Esperienza Osservativa Avanzata
- **Anteprima Oculare Orientata (FOV Simulator):** vista visiva dell'oggetto selezionato orientata e scalata come appare realmente nell'oculare in base a focale/diametro del telescopio e focale/AFOV dell'oculare impostati (es. Newton Bresser + oculari `25mm` / `15mm`).
- **Diario Osservativo (*Observation Log*):** registrazione rapida di note osservative, seeing, oculare utilizzato ed esportazione delle sessioni in formato **CSV / JSON**.
- **Bridge Protocollo LX200 / TCP:** server TCP compatibile con il protocollo Meade LX200 per collegare al puntamento di StarFinder anche planetari esterni come **SkySafari** o **Stellarium**.

---

## `v0.4.0` — Enclosure 3D & Second Display Opzionale
- **Enclosure Parametrico OpenSCAD & STL:** rilascio dei file `.scad`, `.stl` e `.3mf` del box compatto in PETG nero opaco con attacco integrato per slitta cercatore **Vixen / Synta** e paraluce M12 per la camera OV5647.
- **Telecomando / Display Secondario ESP32-S3:** bridge opzionale per utilizzare una scheda **Freenove ESP32-S3 2.8" Touch** come unità portatile dedicata connessa allo stesso WebSocket di StarFinder.

---

## `v1.0.0` — Release Stabile
- **Auto-Calibrazione Esposizione / Gain:** regolazione automatica dinamica dei parametri della camera OV5647 in base alla luminosità del fondo cielo (scala Bortle).
- **Aggiornamento OTA del Server:** sistema di aggiornamento Over-The-Air del backend Raspberry Pi direttamente dall'interfaccia PWA.
- **Packaging & Validazione Completa:** test estensivi sul campo, documentazione definitiva e pacchetto pronto per la distribuzione.
