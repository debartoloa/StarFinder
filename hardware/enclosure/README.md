# Enclosure 3D, Vista Esplosa & Guida Stampa — StarFinder

Questa directory ospita i file 3D pronti per lo slicing (`.3mf`), le anteprime isometriche generate direttamente dalle mesh e le istruzioni di montaggio per il contenitore compatto **StarFinder** (Raspberry Pi 2 Model B + IMU MPU-6050 + Camera OV5647 NoIR) con attacco rapido a coda di rondine **Vixen / Synta**.

---

## Struttura della Cartella

```text
hardware/enclosure/
├── stl/                    # File pronti per lo slicing e stampa 3D (.3mf / .stl)
│   ├── starfinder.3mf      # Assieme completo parametrico (export OpenSCAD)
│   ├── starfinder.stl      # Assieme completo parametrico (.stl)
│   ├── VIXEN_M.3mf
│   ├── VIXEN_F.3mf
│   ├── star_finder_box_base.3mf
│   ├── star_finder_box_cap.3mf
│   ├── star_finder_cam_box.3mf
│   └── star_finder_cam_cap.3mf
├── previews/               # Anteprime isometriche e render assemblato (.png / .jpg)
│   ├── starfinder_assembled.jpg
│   └── starfinder_assembled_front.jpg
├── cad/                    # File sorgente CAD modificabili (.scad / .f3d / .step)
│   └── starfinder.scad     # Sorgente parametrico OpenSCAD (guscio RPi 2B+ + torretta cam)
├── assembly_exploded.jpg   # Schema di montaggio in vista esplosa
└── README.md               # Guida assemblaggio, tabella parti e parametri di stampa
```

---

## Render Assieme Completo & Sorgente Parametrico OpenSCAD

![Render assemblato StarFinder — vista porte LAN/USB](./previews/starfinder_assembled.jpg)

![Render assemblato StarFinder — vista frontale obiettivo](./previews/starfinder_assembled_front.jpg)

- **Sorgente modificabile:** [`cad/starfinder.scad`](./cad/starfinder.scad) (OpenSCAD — guscio Raspberry Pi 2B+ `91.0 × 62.0 × 24.0 mm` con lip & groove, aperture LAN/4×USB/Micro-USB e torretta ottica chiusa; toggle `mostra_raspberry`/`mostra_obiettivo` da impostare su `false` per esportare le sole parti stampabili).
- **Esportazioni assieme:** [`stl/starfinder.stl`](./stl/starfinder.stl) e [`stl/starfinder.3mf`](./stl/starfinder.3mf).

---

## Schema di Montaggio (Vista Esplosa)

![Schema di montaggio esploso StarFinder](./assembly_exploded.jpg)

### Ordine di assemblaggio (dal basso verso l'alto)

1. **`VIXEN_F` (Basetta femmina sul tubo ottico):** fissala stabilmente al tubo del telescopio (o alla piastra porta-cercatore) tramite le 4 asole inferiori e inserisci le viti di bloccaggio laterali nei fori filettati/passanti.
2. **`VIXEN_M` (Barra Vixen maschio) → `BOX_BASE`:** fissa la barra a coda di rondine `VIXEN_M` sotto il fondo di `star_finder_box_base` usando 2 viti M3/M4 nei fori svasati centrali.
3. **Elettronica in `BOX_BASE`:** inserisci il **Raspberry Pi 2 Model B** allineando le porte USB, Ethernet e Micro-USB alle aperture laterali del guscio, e collega la schedina **MPU-6050 (GY-521)** sull'header I2C1 (`Pin 1/3/5/6`).
4. **`BOX_CAP` (Coperchio superiore):** fai passare il cavo flat CSI-2 a 15 pin della camera attraverso la feritoia rettangolare del coperchio, fissa la schedina MPU-6050 nell'alloggiamento dedicato sotto al coperchio (se presente) e chiudi il box a scatto su `BOX_BASE`.
5. **`CAM_BOX` + `CAM_CAP` (Torretta ottica OV5647):** fissa il modulo camera **OV5647 NoIR** sulle colonnine interne di `star_finder_cam_box`, chiudi frontalmente con `star_finder_cam_cap` centrando l'obiettivo M12 nel foro circolare e aggancia i due dentini inferiori a scatto nella feritoia di `BOX_CAP`.
6. **Innesto sul telescopio:** fai scorrere l'intero gruppo montato (`VIXEN_M` + box + camera) dentro la sede `VIXEN_F` sul tubo del telescopio e serra le viti di bloccaggio laterali.

---

## Tabella Dettagliata dei 6 File `.3mf`

Le dimensioni `X × Y × Z` sono estratte direttamente dalle geometrie reali dei file `.3mf` in [`stl/`](./stl/).

| Anteprima 3D | File & Nome Tecnico | Dimensioni Reali (`X × Y × Z`) | Orientamento sul Piatto | Parametri & Note di Stampa |
| :---: | :--- | :---: | :--- | :--- |
| ![VIXEN_M](./previews/VIXEN_M.png) | **[`VIXEN_M.3mf`](./stl/VIXEN_M.3mf)**<br>**Barra a coda di rondine Vixen Maschio**<br>Slitta maschio con 2 fori svasati di fissaggio al fondo del box. | `33.5 × 44.0 × 12.4 mm` | Base inferiore piatta appoggiata sul piatto (fori svasati verso l'alto). | **PETG**, layer `0.20 mm`, **4 perimetri**, infill `30%`, **nessun supporto**. |
| ![VIXEN_F](./previews/VIXEN_F.png) | **[`VIXEN_F.3mf`](./stl/VIXEN_F.3mf)**<br>**Morsetto / Basetta Vixen Femmina**<br>Sede a coda di rondine con 4 asole di fissaggio al tubo e sedi viti laterali di serraggio. | `44.0 × 39.0 × 21.7 mm` | Lato inferiore (con le asole) rivolto sul piatto; valutare stampa di fianco lungo la guida per massima resistenza al taglio. | **PETG**, layer `0.20 mm`, **4 perimetri**, infill `30%`, supporti **solo** nei fori laterali se stampata in piano. |
| ![BOX_BASE](./previews/star_finder_box_base.png) | **[`star_finder_box_base.3mf`](./stl/star_finder_box_base.3mf)**<br>**Guscio inferiore Raspberry Pi (`BOX_BASE`)**<br>Corpo principale con aperture laterali per USB, Ethernet e Micro-USB + fori inferiori per `VIXEN_M`. | `94.6 × 67.0 × 25.0 mm` | Fondo esterno piatto appoggiato sul piatto (pareti verso l'alto). | **PETG nero opaco**, layer `0.20 mm`, `3` perimetri, infill `20–25%`, **nessun supporto** (ponti brevi sulle porte). |
| ![BOX_CAP](./previews/star_finder_box_cap.png) | **[`star_finder_box_cap.3mf`](./stl/star_finder_box_cap.3mf)**<br>**Coperchio superiore (`BOX_CAP`)**<br>Coperchio ad incastro con feritoia rettangolare per cavo flat CSI-2 e incastro `CAM_BOX`. | `94.6 × 67.0 × 8.0 mm` | Faccia superiore esterna rivolta verso il piatto per finitura liscia e zero supporti sul labbro di incastro. | **PETG nero opaco**, layer `0.20 mm`, `3` perimetri, infill `20–25%`, **nessun supporto**. |
| ![CAM_BOX](./previews/star_finder_cam_box.png) | **[`star_finder_cam_box.3mf`](./stl/star_finder_cam_box.3mf)**<br>**Alloggiamento Camera (`CAM_BOX`)**<br>Corpo porta-sensore OV5647 con colonnine interne di fissaggio e 2 ganci a scatto inferiori per `BOX_CAP`. | `23.0 × 29.8 × 43.0 mm` | Appoggiato sulla parete posteriore piana (colonnine rivolte verso l'alto). | **PETG nero opaco**, layer `0.20 mm`, `3` perimetri, infill `25%`, supporti leggeri **solo** sotto eventuali sbalzi dei ganci se orientato in verticale. |
| ![CAM_CAP](./previews/star_finder_cam_cap.png) | **[`star_finder_cam_cap.3mf`](./stl/star_finder_cam_cap.3mf)**<br>**Coperchio Camera (`CAM_CAP`)**<br>Mascherina di chiusura con apertura circolare per lente M12 OV5647 e battuta perimetrale. | `3.6 × 29.0 × 35.0 mm` | Faccia esterna piatta appoggiata sul piatto (gradino di incastro verso l'alto). | **PETG nero opaco**, layer `0.20 mm`, `3` perimetri, infill `20–25%`, **nessun supporto**. |

---

## Parametri di Stampa 3D Consigliati

- **Filamento:** **PETG Nero Opaco** (resistente a umidità notturna, condensa e sbalzi termici; riduce al minimo i riflessi parassiti vicino all'ottica).
- **Altezza layer:** `0.20 mm` (ugello `0.4 mm`).
- **Pareti / Perimetri:** `3` per il box/camera, **`4` perimetri** per `VIXEN_M` e `VIXEN_F` per garantire rigidità meccanica senza flessioni sul tubo ottico.
- **Riempimento (Infill):** `20% – 30%` Gyroid o Grid (`30%` consigliato per le parti Vixen).
- **Supporti:** disattivati di default; abilitare *Solo dal piatto di stampa* esclusivamente se necessario su `VIXEN_F` o sui ganci inferiori di `CAM_BOX`.

---

## Quote Hardware di Riferimento

- **Raspberry Pi 2 Model B:** PCB `85.0 × 56.0 mm` (fori M2.5, passo `58.0 × 49.0 mm`).
- **Camera OV5647 NoIR (60° Standard / 77° Wide):** PCB `25.0 × 24.0 mm` (4× fori M2, passo `21.0 × 12.5 mm`).
- **IMU MPU-6050 (GY-521):** PCB `21.0 × 16.0 mm`.
