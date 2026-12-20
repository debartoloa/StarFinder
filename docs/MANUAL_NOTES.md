# Appunti per il Manuale Utente (`docs/MANUAL_NOTES.md`)

> File vivo di appunti sintetici per aggiornare il manuale tascabile ([`docs/manual/manual_a6.html`](manual/manual_a6.html)) e la documentazione utente.
> **Regola (vedi `AGENTS.md`):** ad ogni commit che modifica UI, installazione, rete o funzionalità visibili all'utente finale, annotare qui cosa aggiungere/correggere e gli eventuali screenshot necessari.

---

## Stato Manuale (`v0.5.18`)

- **Manuale A6 (`docs/manual/manual_a6.html` + `manual_a6_booklet_a4.html`):** riscritto e rigenerato integralmente su **16 pagine** allineate alla `v0.5.18` (Sicurezza, Componenti, Installazione essenziale + Indice, Accensione & Rete, Primo Avvio HTTP + QR `http://starfinder.local`, Guide CA iOS/Android/Windows/macOS con mockup SVG, Header `Osservatore`/`Tecnico`, Push-To, Catalogo, Live, Calibrazione 1-Stella Pag. 13, Setup `0%/50%/100%`, Risoluzione Problemi, Specifiche commerciali senza BOM/chip interni).

## Da aggiornare nel Manuale (in coda)

- *(Opzionale)* Aggiornare gli screenshot PNG reali della PWA (`docs/manual/assets/pwa_pushto.png`, `pwa_live.png`, `pwa_catalogo.png`, `pwa_setup.png`) con catture aggiornate alla UI `v0.5.18` (pulsanti discreti `0%/50%/100%` e banner installazione PWA).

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

### 4. Installabilità PWA guidata dopo attivazione HTTPS
- **Cosa aggiornare (`manual_a6.html` Pag. 6 — Primo Accesso & Installazione App):**
  - Annotare che, dopo la prima attivazione della Root CA e il passaggio automatico a **`https://starfinder.local/`**, la PWA propone automaticamente un banner discreto in basso (**"Installa StarFinder"**) per aggiungerla alla schermata Home:
    - **Android / Chrome / Edge:** pulsante nativo **"Installa"** (+ **"Non ora"** che salva `sf_pwa_install_dismissed`).
    - **iPhone / iPad (iOS Safari):** guida rapida *"Tocca l'icona Condividi in basso, poi scegli «Aggiungi alla schermata Home»"* con pulsante **"Ho capito"**.
    - Il banner non appare in `http://`, né quando l'app è già avviata in modalità standalone.

### 5. Selettore modalità header compatto a icone SVG (`v0.5.19`)
- **Cosa aggiornare (`manual_a6.html` Pag. 7 — Header & Modalità d'uso, `docs/manual/assets/ui_header_modes.svg`):**
  - Sostituire i riferimenti testuali *"Osservatore / Tecnico"* nel selettore pillola in alto a destra con le due **icone SVG**:
    - **Occhio** = Modalità **Osservatore** (vista pulita senza controlli diagnostici).
    - **Chiave inglese** = Modalità **Tecnico** (mostra badge versione, metriche e parametri avanzati; distinta dall'ingranaggio della scheda *Setup* in basso).
- **Screenshot / asset da aggiornare:**
  - Aggiornare il mockup SVG `docs/manual/assets/ui_header_modes.svg` e, quando si rigenerano le catture, gli screenshot `pwa_*.png` con il nuovo toggle a icone.

### 6. Hotspot `StarFinder-AP` APERTO e avvio sempre in modalità Hotspot (`v0.5.20`)
- **Cosa aggiornare (`manual_a6.html` Pag. 5 & Pag. 10 — Accensione, Rete & Setup):**
  - Rimuovere ogni riferimento alla password WPA (`starfinder123`): `StarFinder-AP` è ora una **rete aperta (nessuna password)** con connessione in un tocco.
  - Chiarire che all'accensione StarFinder avvia **sempre** in modalità **Hotspot (`StarFinder-AP`)** senza tentare l'aggancio automatico a reti Wi-Fi esterne.
  - Documentare il pulsante rapido **`Torna ad Hotspot (StarFinder-AP)`** presente sia nel tab **CAMPO** sia nel tab **CASA / AGGIORNA (Wi-Fi)** e il fallback automatico ad AP in caso di errore o timeout durante il cambio rete.

### 7. Stati espliciti di caricamento/errore nella scheda Live (`v0.5.21`)
- **Cosa aggiornare (`manual_a6.html` Pag. 9 — Live & Risoluzione Problemi):**
  - Segnalare che in assenza di fotogrammi entro `10s`, o in caso di errore camera/WebSocket, la scheda **Live** mostra la causa specifica e il pulsante **`Riprova`**.

### 8. Audit rete: feedback di attesa/errore, Avahi `starfinder.local` e ripristino AP (`v0.5.23`)
- **Cosa aggiornare (`manual_a6.html` Pag. 5 & Pag. 10–11):**
  - Confermare che **`StarFinder-AP`** è sempre aperto (nessuna password) anche dopo aggiornamenti o cambi chiavetta Wi-Fi USB, e che `starfinder.local` resta attivo su Hotspot anche dopo aver usato Ethernet.
  - Il pulsante **`Torna ad Hotspot (StarFinder-AP)`** mostra indicatore di attesa, conferma di attivazione o errore esplicito (e indica sempre `http://starfinder.local/`).

### 9. Riepilogo separato LAN (`eth0`) e Wi-Fi (`wlan0`) in Setup (`v0.5.25`)
- **Cosa aggiornare (`manual_a6.html` Pag. 10 — Setup):**
  - Indicare il nuovo pannello a due riquadri in testa alla card *Modalità Rete & Aggiornamenti* che mostra separatamente stato e IP di **LAN (`eth0`)** e modalità (`AP` / `CLIENT` / `DISCONNESSO`), SSID e IP di **Wi-Fi (`wlan0`)** (più nome driver in modalità Tecnico).

### 10. Controlli motori StarDrive nascosti se scollegati & `?debug=1` (`v0.5.26`)
- **Cosa aggiornare (`manual_a6.html` Pag. 7 & Pag. 10):**
  - Chiarire che senza modulo **StarDrive** collegato via USB, joystick e pannelli motori sono nascosti automaticamente per mantenere la UI pulita; compaiono automaticamente appena StarDrive viene rilevato.
  - Per uso diagnostico/sviluppo è disponibile il parametro URL **`?debug=1`** (badge **`DEBUG`** nell'header; `?debug=0` per uscire).

### 11. Due indicatori di rete separati nell'header: LAN (`eth0`) e Wi-Fi (`wlan0`) (`v0.5.27`)
- **Cosa aggiornare (`manual_a6.html` Pag. 7 — Header & `docs/manual/assets/ui_header_modes.svg`):**
  - Descrivere i due badge compatti affiancati nell'header: **LAN (`eth0`)** (acceso se cavo collegato con IP, spento/discreto se scollegato) e **Wi-Fi (`wlan0`)** (icona Hotspot `AP`, `CLIENT` o `DISCONNECTED`/`ERROR`). Un tocco porta subito alla card rete in **Setup**.

---

## Roadmap / Da fare (Sviluppi futuri)

- Eventuali future guide video / onboarding interattivo per la calibrazione ottica notturna.
