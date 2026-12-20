# Manuale Tascabile StarFinder — Formato A6 (`105 × 148 mm`, numero libero di pagine)

Manuale d'uso tascabile pronto per la stampa commerciale e casalinga, realizzato in puro HTML5 + CSS Print (`@page`), con tipografia ad alto contrasto (**Space Grotesk**, **Inter**, **JetBrains Mono**), illustrazioni tecniche, screenshot reali della PWA, mockup vettoriali CA/UI e QR code vettoriali SVG.

Attualmente il manuale (`v0.5.27`) conta **18 pagine** (imposto in automatico su **5 fogli A4 fronte/retro = 20 pagine** con 2 pagine finali *Note di Osservazione* per chiudere la segnatura). Puoi aggiungere o rimuovere qualsiasi `<section class="page">` in `manual_a6.html` senza vincoli di multiplo di 4.

---

## Struttura della Cartella

```text
docs/manual/
├── manual_a6.html              # Manuale (18 pagine attuali, libero) in formato singolo A6 (105 × 148 mm)
├── manual_a6_booklet_a4.html   # Imposizione 4-up su A4 verticale (generata automaticamente)
├── manual_a6.css               # Foglio di stile print-ready (@page A6, colori #111827 / #B91C1C)
├── build_manual.py             # Generatore zero-dipendenze (QR SVG ISO/IEC 18004 + imposizione A4)
├── assets/
│   ├── cover_illustration.jpg  # Illustrazione tecnica di copertina (Pag. 1)
│   ├── assembly_exploded.jpg   # Vista esplosa montaggio 3D (Pag. 3)
│   ├── cert_ios.svg            # Mockup installazione Root CA iOS/iPadOS (Pag. 7)
│   ├── cert_android.svg        # Mockup installazione Root CA Android (Pag. 7)
│   ├── cert_windows.svg        # Mockup Importazione guidata certificati Windows (Pag. 8)
│   ├── cert_macos.svg          # Mockup Accesso Portachiavi macOS (Pag. 8)
│   ├── ui_header_modes.svg     # Schema header v0.5.27 (badge LAN/Wi-Fi + icone Occhio/Chiave, Pag. 9)
│   ├── pwa_pushto.png          # Screenshot mobile scheda Push-To (Pag. 10)
│   ├── pwa_catalogo.png        # Screenshot mobile scheda Catalogo (Pag. 11)
│   ├── pwa_live.png            # Screenshot mobile scheda Live (Pag. 12)
│   ├── pwa_setup.png           # Screenshot mobile scheda Setup (Pag. 14)
│   ├── qr_wifi.svg             # QR Code Wi-Fi StarFinder-AP aperto (no password, Pag. 6)
│   └── qr_pwa.svg              # QR Code PWA http://starfinder.local (Pag. 6)
└── README.md                   # Istruzioni di rigenerazione e stampa PDF
```

---

## Rigenerazione QR Code & Booklet A4

```bash
python docs/manual/build_manual.py
```

Lo script (zero dipendenze esterne):
- rigenera `assets/qr_wifi.svg` (`WIFI:T:nopass;S:StarFinder-AP;;` — rete aperta) e `assets/qr_pwa.svg` (`http://starfinder.local`);
- accetta **qualsiasi numero di pagine** `N ≥ 1` in `manual_a6.html` e ricostruisce `manual_a6_booklet_a4.html` completando automaticamente la segnatura al multiplo di 4 successivo con pagine *Note di Osservazione*.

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
3. Stampa i **5 fogli A4** fronte/retro (10 facciate totali, 20 pagine A6 con 2 pagine note finali ripetute in alto e in basso).
4. Esegui **un solo taglio orizzontale** lungo la linea tratteggiata centrale (`148.5 mm`): otterrai **2 libretti completi** pronti da piegare a metà e pinzare sul dorso!
