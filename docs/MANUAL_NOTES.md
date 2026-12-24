# Appunti per il Manuale Utente (`docs/MANUAL_NOTES.md`)

> File vivo di appunti sintetici per aggiornare il manuale tascabile ([`docs/manual/manual_a6.html`](manual/manual_a6.html)) e la documentazione utente.
> **Regola (vedi `AGENTS.md`):** ad ogni commit che modifica UI, installazione, rete o funzionalità visibili all'utente finale, annotare qui cosa aggiungere/correggere e gli eventuali screenshot necessari.

---

## Stato Manuale (`v0.5.27`)

- **Manuale A6 (`docs/manual/manual_a6.html` + `manual_a6_booklet_a4.html`):** aggiornato e rigenerato integralmente alla **`v0.5.27`** con **numero libero di pagine** (attualmente **18 pagine** A6; `build_manual.py` adatta automaticamente qualsiasi numero `N ≥ 1` al multiplo di 4 successivo per la stampa 4-up A4 aggiungendo pagine *Note di Osservazione* — ora **10 facciate A4 / 5 fogli fronte-retro**).
- **Novità integrate nel manuale `v0.5.27`:**
  - QR code Wi-Fi rigenerato come **rete aperta** (`WIFI:T:nopass;S:StarFinder-AP;;`) e QR PWA mantenuto in HTTP (`http://starfinder.local`).
  - Avvio sempre in Hotspot `StarFinder-AP` (nessuna password), Ethernet `eth0` indipendente e watchdog anti-isolamento `30s`.
  - Banner HTTP→HTTPS `/cert` e installazione guidata PWA su Android/iOS dopo il passaggio a HTTPS.
  - Mockup `docs/manual/assets/ui_header_modes.svg` aggiornato con **due badge rete separati** (`LAN eth0` / `Wi-Fi wlan0`) e toggle compatto a icone SVG (**Occhio** / **Chiave inglese**).
  - Feature gating automatico dei controlli **StarDrive** se scollegati e parametro `?debug=1` (`DEBUG` badge).
  - Scheda **Live**: timeout `10s`, diagnosi esplicita + pulsante `Riprova`, azzeramento costellazione residua su `NO SOLVE`.
  - Nuova **Pag. 15** dedicata a **Setup: Rete Dual-Interface & Aggiornamenti** (riepilogo separato `LAN eth0` / `Wi-Fi wlan0` + `Torna ad Hotspot (StarFinder-AP)` in entrambi i tab).
  - Nuova **Pag. 18** stampabile **Note di Osservazione**.

## Da aggiornare nel Manuale (in coda)

- **Pulsante in-app "Installa App" (`v0.5.28`):**
  - Aggiornare Pag. 6 e Pag. 14: in **Setup** è ora presente la card dedicata **"Installa App"** (nascosta automaticamente se la PWA è già avviata in modalità `standalone`) con istruzioni integrate per Safari iOS e altri browser se il prompt nativo non è disponibile.
- **Memoria persistente modalità Wi-Fi (`AP` / `CLIENT`) al riavvio:**
  - Aggiornare Pag. 5 e Pag. 15: StarFinder ricorda l'ultima modalità Wi-Fi scelta dall'utente (`AP` o `CLIENT`) in `pi-server/data/wifi_mode_state.json` e la ripristina automaticamente al riavvio (senza toccare `eth0`). Se la rete `CLIENT` salvata non è raggiungibile fuori casa, attiva in sicurezza l'Hotspot `StarFinder-AP` mostrando *"Rete '<SSID>' non trovata all'avvio: attivato Hotspot StarFinder-AP"*, senza cancellare la preferenza per il prossimo riavvio a casa. Durante il bootstrap la PWA mostra lo stato di caricamento (`AVVIO WI-FI...`).
- **Certificato SSL server 180 giorni (anti-`ERR_CERT_VALIDITY_TOO_LONG`):**
  - Chiarire (Pag. 6 / Pag. 17) che la **`StarFinder Root CA`** installata sui dispositivi resta valida **10 anni** (non va mai reinstallata), mentre il **certificato server** (`starfinder.local`) ha validità **180 giorni** ed è rinnovato automaticamente sul Raspberry Pi dal timer systemd settimanale `starfinder-cert-renew.timer` (`scripts/renew_server_cert.sh`).
  - La diagnostica `pi_health_check.sh` ora mostra anche la sezione **6. Certificato SSL Server** con giorni residui e warning se `> 200` giorni o `<= 120` giorni.
- *(Opzionale)* Aggiornare gli screenshot PNG reali della PWA (`docs/manual/assets/pwa_pushto.png`, `pwa_live.png`, `pwa_catalogo.png`, `pwa_setup.png`) con catture aggiornate alla UI `v0.5.27` (header con due badge rete, icone Occhio/Chiave, pulsanti discreti `0%/50%/100%` e card rete dual-interface).

---

## Roadmap / Da fare (Sviluppi futuri)

- Eventuali future guide video / onboarding interattivo per la calibrazione ottica notturna.
