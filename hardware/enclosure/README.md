# Enclosure 3D & Quote Meccaniche — StarFinder

Questa directory ospita i file meccanici del contenitore compatto per l'unità ottica **StarFinder**, progettato per il montaggio diretto sulla slitta cercatore standard **Vixen / Synta** del telescopio.

## Struttura della Cartella

```text
hardware/enclosure/
├── stl/        # File pronti per lo slicing e stampa 3D (.stl / .3mf)
├── cad/        # File sorgente CAD parametrici modificabili (.scad / .f3d / .step)
└── README.md   # Quote meccaniche di riferimento e parametri di stampa
```

> Nota: i file `.stl`, `.3mf` e `.scad` verranno rilasciati nella milestone **`v0.4.0`** (vedi [ROADMAP.md](../../ROADMAP.md)).

---

## Quote Meccaniche di Riferimento

### 1. Modulo Camera Waveshare RPi Camera (F) OV5647
- **Dimensioni PCB:** `25.0 mm × 24.0 mm`
- **Fori di fissaggio:** 4× Ø `2.0 mm` (M2), passo `21.0 mm` (orizzontale) × `12.5 mm` (verticale)
- **Altezza ottica M12 (lente 4mm F2.0):** ~`22 mm` dal PCB (prevedere paraluce/baffle frontale anti-luce parassita)

### 2. Raspberry Pi 2 Model B
- **Dimensioni PCB:** `85.0 mm × 56.0 mm`
- **Fori di fissaggio:** 4× M2.5, passo `58.0 mm × 49.0 mm` (offset `3.5 mm` dai bordi)
- **Ingombro porte laterali:** Ethernet + 4× USB-A (incluso dongle Wi-Fi nano TP-Link TL-WN725N), Micro-USB power, HDMI

### 3. Sensore IMU MPU6050 (GY-521)
- **Dimensioni PCB:** `21.0 mm × 16.0 mm`
- **Montaggio:** alloggiamento rigido parallelo al piano ottico per ridurre vibrazioni e derive angolari

### 4. Attacco Slitta Cercatore (Vixen / Synta Finder Shoe)
- **Profilo coda di rondine (dovetail):** base inferiore ~`32.5 mm`, rastremazione `~60°`, altezza ~`10 mm`
- **Fissaggio consigliato:** vite di serraggio zigrinata M4/M5 laterale sulla basetta del tubo ottico

---

## Parametri di Stampa 3D Consigliati

- **Materiale:** **PETG Nero Opaco** (resistente a umidità notturna, escursioni termiche e con riflessi interni minimi; evitare PLA chiaro)
- **Altezza layer:** `0.20 mm`
- **Pareti / Perimetri:** `3–4` perimetri (per rigidità della slitta dovetail)
- **Riempimento (Infill):** `25% – 35%` Gyroid o Grid
- **Supporti:** minimi/solo su sbalzi > 55° (orientare la piastra frontale camera verso il piatto)
