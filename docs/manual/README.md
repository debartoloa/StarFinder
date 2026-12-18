# Manuale Tascabile StarFinder — Formato A6 (`105 × 148 mm`, 12 Pagine)

Manuale d'uso tascabile pronto per la stampa commerciale e casalinga, realizzato in puro HTML5 + CSS Print (`@page`), con tipografia ad alto contrasto (**Space Grotesk**, **Inter**, **JetBrains Mono**), illustrazioni tecniche, 4 screenshot reali della PWA e QR code vettoriali SVG.

---

## Struttura della Cartella

```text
docs/manual/
├── manual_a6.html              # Manuale 12 pagine in formato singolo A6 (105 × 148 mm)
├── manual_a6_booklet_a4.html   # Imposizione 4-up su A4 verticale (3 fogli fronte/retro -> 2 libretti)
├── manual_a6.css               # Foglio di stile print-ready (@page A6, colori #111827 / #B91C1C)
├── build_manual.py             # Generatore zero-dipendenze (QR SVG ISO/IEC 18004 + imposizione A4)
├── assets/
│   ├── cover_illustration.jpg  # Illustrazione tecnica di copertina (Pag. 1)
│   ├── assembly_exploded.jpg   # Vista esplosa montaggio 3D (Pag. 3)
│   ├── pwa_pushto.png          # Screenshot mobile reale scheda Push-To (Pag. 9)
│   ├── pwa_live.png            # Screenshot mobile reale scheda Live + overlay solver (Pag. 7)
│   ├── pwa_catalogo.png        # Screenshot mobile reale scheda Catalogo (Pag. 10)
│   ├── pwa_setup.png           # Screenshot mobile reale scheda Setup (Pag. 10)
│   ├── qr_wifi.svg             # QR Code Wi-Fi StarFinder-AP (Pag. 6)
│   └── qr_pwa.svg              # QR Code PWA http://starfinder.local/ (Pag. 6)
└── README.md                   # Istruzioni di rigenerazione e stampa PDF
```

---

## Rigenerazione QR Code & Booklet A4

```bash
python docs/manual/build_manual.py
```

Lo script (zero dipendenze esterne) rigenera `assets/qr_wifi.svg`, `assets/qr_pwa.svg` e ricostruisce automaticamente `manual_a6_booklet_a4.html` a partire dalle 12 pagine di `manual_a6.html`.

---

## Istruzioni di Stampa PDF

### Opzione A — Esportazione PDF A6 Singolo (Tipografia / Digitale)
1. Apri **`docs/manual/manual_a6.html`** in Google Chrome o Microsoft Edge.
2. Premi **`Ctrl + P`** → Destinazione: **Salva come PDF**.
3. Imposta:
   - **Formato carta:** `A6` (o personalizzato `105 × 148 mm`)
   - **Margini:** `Nessuno` (i margini `7mm / 9mm` sono già gestiti dal CSS)
   - **Grafica in background:** **Attiva**

### Opzione B — Stampa Libretto 4-Up su A4 Fronte/Retro (Stampante di casa o copisteria)
1. Apri **`docs/manual/manual_a6_booklet_a4.html`** in Chrome/Edge.
2. Premi **`Ctrl + P`**:
   - **Formato carta:** `A4` (**Verticale / Portrait**)
   - **Margini:** `Nessuno` · **Scala:** `100%`
   - **Grafica in background:** **Attiva**
   - **Stampa fronte/retro:** attiva **Capovolgi sul lato corto** (*Flip on Short Edge*)
3. Stampa i **3 fogli A4** fronte/retro (6 facciate totali: `[12|1]`, `[2|11]`, `[10|3]`, `[4|9]`, `[8|5]`, `[6|7]` ripetuti in alto e in basso).
4. Esegui **un solo taglio orizzontale** lungo la linea tratteggiata centrale (`148.5 mm`): otterrai **2 libretti completi** da 12 pagine A6 pronti da piegare a metà e pinzare sul dorso!
