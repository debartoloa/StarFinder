# Appunti per il Manuale Utente (`docs/MANUAL_NOTES.md`)

> File vivo di appunti sintetici per aggiornare il manuale tascabile ([`docs/manual/manual_a6.html`](manual/manual_a6.html)) e la documentazione utente.
> **Regola (vedi `AGENTS.md`):** ad ogni commit che modifica UI, installazione, rete o funzionalità visibili all'utente finale, annotare qui cosa aggiungere/correggere e gli eventuali screenshot necessari.

---

## Da aggiornare nel Manuale (in coda)

### 1. Primo accesso sempre in HTTP & attivazione Root CA privata (10 anni) via `/cert`
- **Cosa aggiornare (`manual_a6.html` Pag. 6 & Pag. 11/Troubleshooting, `INSTALL_RASPBERRY_PI.md`):**
  - Il QR code e il link di primo accesso devono puntare **sempre** a **`http://starfinder.local/`** (o `http://starfinder.local/cert`), **MAI** a `https://`, per evitare avvisi rossi del browser prima dell'installazione della CA e attivare il rilevamento automatico.
  - Descrivere il banner discreto iniziale: se la Root CA non è ancora installata, compare **"Attivazione GPS / HTTPS non attiva"** con **"Attiva GPS (consigliato)"** (`/cert`) e **"Continua senza GPS"** (`sf_skip_https`).
  - Se la Root CA è già installata, la PWA passa automaticamente a `https://starfinder.local/`.
- **Screenshot / immagini necessarie:**
  - **Windows (importazione certificato `StarFinderCA.crt`):** finestra *"Importazione guidata certificati"* con l'opzione selezionata **"Colloca tutti i certificati nel seguente archivio → Autorità di certificazione radice attendibili"**.
  - **iOS / iPadOS:** *Impostazioni → Generali → VPN e gestione dispositivi → Installa profilo*, poi *Generali → Info → Attendibilità certificati → Attiva*.
  - **Android:** *Impostazioni → Sicurezza / Crittografia e credenziali → Installa certificato → Certificato CA*.

### 2. Controllo Visione Notturna a 3 posizioni discrete (`0%` / `50%` / `100%`)
- **Cosa aggiornare (`manual_a6.html` Pag. 10 — Setup):**
  - Sostituire i riferimenti al vecchio slider continuo con i **3 pulsanti segmentati** nella scheda **Setup → Visione Notturna & Schermo**: **`0%` (Spento)**, **`50%` (Intermedio)**, **`100%` (Rosso Puro)**.
- **Screenshot necessari:**
  - Nuovo screenshot della scheda **Setup** (`pwa_setup.png`) aggiornato con i 3 pulsanti segmentati.

### 3. Stato neutro all'avvio & `Real-Time Capture (Camera Live)`
- **Cosa aggiornare (`manual_a6.html` Pag. 7–9 — Push-To & Live):**
  - All'avvio la scheda **Push-To** mostra `In attesa di allineamento...` / `Non ancora allineato` (nessun badge `AUTO-ALLINEATO` o `Posizione sincronizzata` finché la camera live non risolve un campo reale).
  - La modalità **Setup → Sorgente Immagini** parte su `Real-Time Capture (Camera Live)` e torna automaticamente alla camera live dopo `3s` dal test con sample statici.

---

## Roadmap / Da fare (Sviluppi futuri)

- **Installabilità PWA guidata post-certificato:** subito dopo la prima installazione del certificato Root CA (`/cert`) e il passaggio riuscito a **`https://starfinder.local/`**, la PWA proporrà un pulsante/prompt guidato per **"Installare StarFinder come app"** (creazione rapida della scorciatoia sulla schermata Home su Android / iOS / Desktop).
