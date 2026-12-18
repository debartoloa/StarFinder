# StarFinder — Regole di Progetto (`AGENTS.md`)

Queste regole integrano le linee guida globali e valgono per ogni modifica o commit sul repository **StarFinder**.

## 1. Appunti Automatici per il Manuale (`docs/MANUAL_NOTES.md`)
- Ad **ogni commit** che modifica l'interfaccia utente (`pwa-client/`), la procedura di installazione (`install.sh`, `update.sh`, `pi-server/setup_*.sh`), la configurazione di rete/certificati o funzionalità visibili all'utente finale, **aggiorna sempre [`docs/MANUAL_NOTES.md`](docs/MANUAL_NOTES.md)**.
- Annota in modo sintetico cosa andrà aggiunto o corretto nel manuale utente e indica gli eventuali screenshot da acquisire o aggiornare (es. schermata Windows *"Colloca tutti i certificati nel seguente archivio → Autorità di certificazione radice attendibili"*).

## 2. QR Code e Link di Primo Accesso Sempre in HTTP
- Ogni QR code generato per il manuale (`docs/manual/build_manual.py`, `docs/manual/assets/qr_pwa.svg`) e ogni link di primo accesso nella documentazione utente (`README.md`, `docs/`) **deve puntare a `http://starfinder.local` (o `http://starfinder.local/cert`)**, **MAI a `https://`**.
- Motivo: al primo avvio su un dispositivo nuovo la Root CA privata non è ancora installata; partire da `http://` evita l'avviso rosso di sicurezza del browser e attiva il rilevamento automatico della CA con passaggio trasparente a `https://starfinder.local` (o guida verso `/cert`).

## 3. Sicurezza Certificati & Chiavi Private
- Non committare né tracciare mai file `*.crt`, `*.key`, `*.pem`, `*.csr`, `*.p12`, `*.pfx`, `san.ext` o cartelle `starfinder-ca/`, `certs/`, `ssl/`.
- Le chiavi private e i certificati restano esclusivamente sul dispositivo (`/etc/ssl/starfinder-ca/`, `/etc/ssl/starfinder/`) o fuori dal repository Git.
