# Changelog

Tutte le modifiche rilevanti a **StarFinder** sono documentate in questo file secondo il formato [Keep a Changelog](https://keepachangelog.com/it/1.1.0/) e il [Semantic Versioning](https://semver.org/lang/it/).

## [Unreleased]

## [v0.5.28] - 2026-12-24

### Changed
- **Conformità PWA GitHub Pages & Installabilità Garantita (`pwa-client/`):**
  - Isolati `id`, `start_url` e `scope` in `pwa-client/manifest.json` su `"/StarFinder/"` per evitare conflitti tra PWA pubblicate su GitHub Pages (`<link rel="manifest" href="./manifest.json">`).
  - Rimosso l'icona SVG dal manifest mantenendo esclusivamente icone PNG reali (`192x192` `any`, `512x512` `any`, `512x512` `maskable`).
  - Aggiunto `<meta name="mobile-web-app-capable" content="yes">` accanto a `apple-mobile-web-app-capable` in `pwa-client/index.html` (mantenendo `status-bar-style="black"`).
  - Aggiornata la registrazione del Service Worker con scope esplicito `navigator.serviceWorker.register('./sw.js', { scope: './' })` e logging `console.warn('SW registration failed:', err)`.
  - Aggiunta la card/pulsante in-app **"Installa App"** in **Setup** (`#card-pwa-install`, `#btn-setup-install-app`), con gestione `beforeinstallprompt` / `appinstalled`, nascondimento automatico in modalità `standalone` e istruzioni esplicite per iOS Safari e altri browser.
  - Allineata la versione a `v0.5.28` (`VERSION`, `build_db.py`, `index.html`, `app.js`, `sw.js` `starfinder-v0.5.28`, `README.md`, `CHANGELOG.md`).

## [v0.5.27] - 2026-12-20

### Added
- **Header con due indicatori di rete separati LAN (`eth0`) e Wi-Fi (`wlan0`) (`pi-server/network_manager.py`, `pwa-client/`):**
  - Esteso `/api/network/status` con gli oggetti indipendenti `lan: { connected, iface, ip }` e `wifi: { mode, iface, ssid, ip, error }` (`mode: AP | CLIENT | DISCONNECTED | ERROR`), mantenendo retrocompatibilità con le chiavi esistenti e senza toccare `eth0` né i moduli DKMS.
  - Sostituita l'unica icona di rete nell'header con due badge compatti affiancati: **`#header-lan-status`** (attivo con IP / discreto quando scollegata) e **`#header-wifi-status`** (`AP` / `CLIENT` / `DISCONNECTED` / `ERROR` con tooltip dettagliato e badge `ERR`).
  - Aggiunto **debounce di 3 fallimenti consecutivi** su `/api/network/status` prima di mostrare `ERROR` nell'header, ed entrambi i badge aprono direttamente la sezione rete in **Setup**.
  - Aggiornata la cache del Service Worker (`starfinder-v0.5.27`), `docs/MANUAL_NOTES.md` e `tests/test_network_manager.py`.

## [v0.5.26] - 2026-12-20

### Added
- **Visibilità dinamica StarDrive/motori & Modalità Debug centralizzata `?debug=1` (`pwa-client/`):**
  - Nascosti dinamicamente per default (fail-closed, `motorsConnected === false`) tutti i pannelli/controlli motori **StarDrive** (`#motor-joystick-card`, `#motor-goto-card`, `#card-motor-setup`) tramite attributo `data-requires-motors` e regole CSS centralizzate; nessun codice StarDrive rimosso: ricollegando i motori ricompaiono automaticamente.
  - Introdotto il flag globale `state.debugMode` attivabile via `?debug=1` (persistito in `sessionStorage.sf_debug_mode`, disattivabile con `?debug=0`) con helper `shouldShowFeature(featureFlag)`.
  - Supportati `data-requires-motors` e `data-debug-only`, con badge discreto **`DEBUG`** nell'header quando attivo e messaggio esplicito `"StarDrive non collegato — modalità debug."` se si tenta un comando motori senza hardware.
  - Aggiornata la cache del Service Worker (`starfinder-v0.5.26`), `docs/MANUAL_NOTES.md` e `tests/test_pwa_assets_and_bootstrap.py`.

## [v0.5.25] - 2026-12-20

### Added
- **Gestione consolidata dual-interface LAN (`eth0`) + Wi-Fi (`wlan0`) e lock anti-race (`pi-server/network_manager.py`, `ws_server.py`, `pwa-client/`):**
  - Aggiunto `self._switch_lock` (`asyncio.Lock`) per serializzare tutte le transizioni Wi-Fi (`AP ↔ Client`, `Client A → Client B`) evitando sovrapposizioni; le richieste concorrenti ricevono `HTTP 409` (`status: "busy"`) con messaggio esplicito.
  - Arricchito `/api/network/status` (mantenendo retrocompatibilità con tutte le chiavi piatte) con `wifi_driver` e l'oggetto strutturato `interfaces.eth0` (`connected`/`disconnected`, IP, connection) e `interfaces.wlan0` (`AP`/`CLIENT`/`DISCONNECTED`, SSID, IP, driver attivo).
  - Rilevamento driver completamente agnostico (`/sys/class/net/<iface>/device/driver` con fallback `ethtool -i`), compatibile con `8188eu`, `ath9k_htc`, `mt7601u` senza toccare i moduli DKMS.
  - **Transizioni pulite e sanitizzazione profilo:** `Client A → Client B` abbatte sempre `Client A` prima di `flush`/MTU `1500`; `Client → AP` abbatte sempre il client attivo e fa `flush` prima di attivare `StarFinder-AP`; aggiunto `_sanitize_client_profile_ipv4()` per rimuovere eventuali IP/gateway statici residui dai profili client.
  - **Watchdog anti-isolamento (`30s`):** `run_network_supervisor()` riattiva automaticamente `StarFinder-AP` se `wlan0` resta `disconnected` per `>= 30s` senza uno switch manuale in corso.
  - **UI Setup (`pwa-client/`):** aggiunto il riepilogo compatto separato **LAN (`eth0`)** e **Wi-Fi (`wlan0`)** (con driver in modalità Tecnico) e aggiornata la cache del Service Worker (`starfinder-v0.5.25`).
  - Aggiunti test unitari dedicati in `tests/test_network_manager.py`.

## [v0.5.24] - 2026-12-19

### Fixed
- **Transizione AP → STA sicura per `8188eu` e timeout DHCP completo (`pi-server/network_manager.py`, `update.sh`, `pwa-client/`):**
  - Portato il timeout di connessione Wi-Fi client da `30s` a **`55s`** (con `nmcli --wait 50`), evitando il taglio prematuro della transazione DHCP di NetworkManager (`45s`).
  - Aggiunto `_reset_wifi_interface_for_sta()`: dopo lo spegnimento dell'Hotspot esegue `ip addr flush dev <iface>` e `ip link set dev <iface> mtu 1500` per eliminare IP residui (`192.168.4.1/24`) e l'MTU `2312` lasciato dal driver `8188eu`.
  - Aggiunti in `/etc/sudoers.d/starfinder-wifi` (`update.sh`) i permessi minimi `ip addr flush dev *` e `ip link set dev * mtu 1500`.
  - Migliorata la diagnosi esplicita per errori DHCP (`ip-config-unavailable`) in `_format_nmcli_connect_error()` e aggiornato il fallback timeout default nella PWA (`55s`) e cache Service Worker (`starfinder-v0.5.24`).

## [v0.5.23] - 2026-12-19

### Fixed
- **Audit completo Wi-Fi / Hotspot / Avahi (`pi-server/network_manager.py`, `install.sh`, `update.sh`, `pi-server/setup_pi.sh`, `pwa-client/`):**
  - **Bug critico `autoconnect=yes`:** corretto `enforce_known_wifi_limit()` in `network_manager.py`, che dopo ogni connessione Wi-Fi client reimpostava `connection.autoconnect yes` annullando `autoconnect=no`. Ora imposta `connection.autoconnect no` e `connection.autoconnect-priority 0`.
  - **Rilevamento dinamico interfacce:** aggiunto `_detect_interfaces()` in `network_manager.py` per rimuovere i riferimenti hardcodati a `wlan0`/`eth0` in `get_status()`, `count_hotspot_clients()`, `_check_wlan0_connected_to_ssid()` e `_connect_with_fallback()`.
  - **Profilo `StarFinder-AP` garantito aperto e slegato dal MAC:** aggiunto `_ensure_open_ap_profile()` prima di attivare l'Hotspot (rimuove sempre `802-11-wireless-security`, azzera `interface-name`/`mac-address`, imposta `powersave=2` e `autoconnect-priority=100`).
  - **Switch AP↔STA e hotplug:** aggiunta attesa e `rescan` nel passaggio AP→STA, pulizia profili duplicati/rotti anche su fallimento, fallback scansione cache (`--rescan no`) su chiavette USB in modalità AP, attesa USB al boot (`ensure_boot_connectivity()`) e auto-attivazione AP in caso di hotplug/stato `disconnected`.
  - **Race condition `request_hotspot_mode()`:** imposta `NetworkState.CONNECTING` prima dello switch e propaga `NetworkState.ERROR` con causa esplicita in caso di fallimento.
  - **Bug Avahi mDNS (`deny-interfaces=wlan0`):** rimosso da `install.sh` e `update.sh` l'inserimento di `deny-interfaces=wlan0` (che bloccava `starfinder.local` in campo dopo l'uso con `eth0`); i due script ora ripuliscono eventuali righe residue.
  - **Bug parsing `nmcli` con `:` nei nomi SSID:** corretto l'ordine dei campi in `UUID,TYPE,NAME` in `install.sh`, `update.sh` e `pi-server/setup_pi.sh`, disabilitato `autoconnect` anche sui profili AP legacy duplicati (`StarFinder-Hotspot`, `StarFinder`) e creata la directory `/etc/NetworkManager/dnsmasq-shared.d` + `10-wifi-rtl8xxxu.conf` anche in `update.sh`.
  - **Frontend PWA Setup & header:** aggiunto stato esplicito `loading`/spinner e verifica esito in `refreshNetworkStatus()`, `scanWifiNetworks()` e `switchToHotspotMode()` (con polling stato e URL `http://starfinder.local/` al posto del vecchio `https://`), riflesso `data.state === 'ERROR'` nell'icona header e aggiornata la cache del Service Worker (`starfinder-v0.5.23`).

## [v0.5.22] - 2026-12-19

### Fixed
- **Reset costellazione residua (`Telescopio`) e allineamento su mancata soluzione (`pi-server/ws_server.py`, `pwa-client/js/app.js`):**
  - Corretto il bug in `ws_server.py` (`_finalize_solve_telemetry()` e `_apply_imu_fusion()`): quando il Plate Solver fallisce (`Too few stars detected`, `ERRORE`, `stars < 5`, `solved=false`) veniva mantenuta e re-iniettata la costellazione di un precedente solve (es. `Telescopio`). Ora lo stato di allineamento (`aligned`, `auto_aligned`, `constellation`, `constellation_abbr`, `center_object`) viene resettato in modo pulito.
  - Rafforzato `pwa-client/js/app.js` (`handleTelemetryMessage()` e `renderSolvedFieldPanel()`): con errore o `stars < 5`, forza `isLiveAutoAligned=false`, pulisce `state.live.lastFieldContext`, nasconde il pannello Campo Risolto (`Costellazione: --`) e lascia Push-To su `"In attesa di allineamento..."`.
  - Mantenuto visibile il flusso video Live anche quando il solver segnala errori di cielo non astronomico (come `Too few stars detected`), mostrando la causa nel badge/riquadro stato del solver invece di coprire la camera con l'overlay `ERRORE`.
  - Aggiornata la cache del Service Worker (`starfinder-v0.5.22`) e `docs/MANUAL_NOTES.md`.

## [v0.5.21] - 2026-12-19

### Fixed
- **Scheda Live — Diagnosi errori, timeout esplicito e sanificazione URL WebSocket (`pwa-client/`):**
  - Aggiunto timeout esplicito di `10s` in `setLivePreviewEnabled(true)`: se non arriva alcun `preview_frame`, lo spinner si ferma e compare un messaggio chiaro con causa e pulsante **`Riprova`** (mai spinner infinito o schermata nera muta).
  - Intercettato `msg.error` nei messaggi `TELEMETRY` e l'evento `error` di `<img id="live-preview-img">` per mostrare subito la causa reale direttamente nel riquadro Live con pulsante **`Riprova`**.
  - Estesa `getEffectiveWsUrl()` per sanificare anche eventuali URL WebSocket stantii salvati in `localStorage` con porta `:8080` o protocollo `wss:` quando la pagina è servita in `http://`.
  - Aggiornata la cache del Service Worker (`starfinder-v0.5.21`) e `docs/MANUAL_NOTES.md`.

## [v0.5.20] - 2026-12-19

### Changed
- **Hotspot `StarFinder-AP` aperto & avvio sempre in modalità AP:**
  - Rimossa la password WPA/WPA2 (`starfinder123`) dall'hotspot `StarFinder-AP` in `install.sh`, `pi-server/setup_pi.sh` e `update.sh` (nuova rete aperta senza password, `remove 802-11-wireless-security`, `connection.autoconnect yes`, `connection.autoconnect-priority 100`).
  - Disabilitato l'autoconnect su tutti i profili Wi-Fi client esterni (`connection.autoconnect no`, `priority 0`): al boot il Raspberry Pi avvia **sempre** immediatamente in modalità **Hotspot (`StarFinder-AP`)**. Lo switch verso un Wi-Fi esterno avviene solo su azione esplicita dalla scheda **Setup**.
  - `pi-server/network_manager.py`: rimossa l'attesa di 15s al boot per reti note e rimosso il passaggio automatico da Hotspot a Wi-Fi client quando idle con 0 client; mantenuto il fallback automatico a `StarFinder-AP` (20s su perdita segnale client o errore/timeout durante switch manuale); rimossi gli URL legacy `starfinder.accesscam.org`.
  - **PWA Setup (`pwa-client/`):** indicato chiaramente `"Rete aperta (nessuna password)"` nel pannello Hotspot, aggiunto il pulsante rapido **`Torna ad Hotspot (StarFinder-AP)`** anche nel pannello Wi-Fi client (`#btn-net-hotspot-quick`), aggiornati i testi di attesa/errore/fallback e la cache del Service Worker (`starfinder-v0.5.20`).
  - Aggiornati `tests/test_network_manager.py` e `docs/MANUAL_NOTES.md`.

## [v0.5.19] - 2026-12-19

### Changed
- **Header mobile compatto — Toggle `Osservatore` / `Tecnico` a icone SVG (`pwa-client/`):**
  - Sostituito il testo *"Osservatore / Tecnico"* nel selettore pillola dell'header fisso con due icone SVG compatte: **Occhio** (`aria-label="Modalità Osservatore"`) e **Chiave inglese** (`aria-label="Modalità Tecnico"`, evitando l'ingranaggio della scheda Setup).
  - Rafforzato il layout flex su schermi stretti (`360px–430px`) con `flex-shrink: 0` su `.header-status-group`, `.conn-status-btn`, `.ui-mode-toggle` e `.version-badge`, `min-width: 0` su `.header-brand`, `white-space: nowrap` su titolo/badge e spaziature responsive compatte per impedire tagli o overflow orizzontale anche con `v0.5.19` ed `ERROR` visibili.
  - Aggiornata la cache del Service Worker (`starfinder-v0.5.19`), la versione applicativa e `docs/MANUAL_NOTES.md`.

## [v0.5.18] - 2026-12-18

### Added
- **Banner discreto installazione PWA (`pwa-client/`):**
  - Aggiunto il banner `#pwa-install-banner` sopra la barra di navigazione inferiore, attivo **esclusivamente** in `https:` quando l'app non è già in modalità `standalone` (`display-mode: standalone` / `navigator.standalone === true`) e non è stato chiuso (`localStorage.sf_pwa_install_dismissed === '1'`).
  - **Android / Chrome / Edge:** intercetta `beforeinstallprompt`, mostra **"Installa"** (con spinner durante il prompt) + **"Non ora"** e ascolta `appinstalled`.
  - **iOS Safari:** mostra la guida dedicata *"Tocca l'icona Condividi in basso, poi scegli «Aggiungi alla schermata Home»"* con pulsante **"Ho capito"**.

### Changed
- Aggiornati `"id"`, `"start_url"` e `"scope"` in `pwa-client/manifest.json` a `"/"`, `docs/MANUAL_NOTES.md`, la cache del Service Worker (`starfinder-v0.5.18`) e i test in `tests/test_pwa_assets_and_bootstrap.py`.

## [v0.5.17] - 2026-12-18

### Added
- **Rilevamento automatico StarFinder Root CA (10 anni) & passaggio HTTP → HTTPS (`pwa-client/`):**
  - Aggiunto in `pwa-client/js/app.js` il controllo `checkHttpsCertificateAndUpgrade()` (attivo solo in `http:`, escluso `/cert` e saltato se `sessionStorage.sf_skip_https === '1'`): esegue `fetch('https://' + location.hostname + '/StarFinderCA.crt', { method: 'HEAD', mode: 'no-cors', cache: 'no-store' })` con `AbortController` e timeout `1500 ms`, mostrando uno stato visibile di verifica durante l'attesa.
  - Se la Root CA è installata e fidata, effettua il passaggio automatico a `https://` (`window.location.replace`); in caso di errore o timeout mostra il banner discreto `#cert-upgrade-banner` con **"Attiva GPS (consigliato)"** (`href="/cert"`) e **"Continua senza GPS"** (imposta `sf_skip_https = '1'` e nasconde il banner).

### Changed
- **Rimozione riferimenti obsoleti ZeroSSL / Dynu / `starfinder.accesscam.org` in `pwa-client/`:**
  - Aggiornati tutti i testi, placeholder e fallback WebSocket in `pwa-client/index.html`, `pwa-client/js/app.js` e `pwa-client/js/storage.js` verso `starfinder.local` / `192.168.4.1` e `/cert`.
  - Mantenuta la registrazione relativa `./sw.js` protetta da `window.isSecureContext` e aggiornata la cache del Service Worker a `starfinder-v0.5.17`.

## [v0.5.16] - 2026-12-18

### Added
- **Reverse Proxy Nginx "Redirect Intelligente" (Doppia Modalità), ZeroSSL & DNS Offline (`pi-server/setup_ssl_nginx.sh`):**
  - Aggiunto script idempotente `pi-server/setup_ssl_nginx.sh` per installare i certificati ZeroSSL (`fullchain.pem` 644 + `privkey.pem` 600 in `/etc/ssl/starfinder/`), configurare `dnsmasq` offline solo su `starfinder.accesscam.org` e `starfinder.local` -> `192.168.4.1` (senza hijack globale `address=/#/`), verificare `avahi-daemon`/hostname `starfinder`, spostare `starfinder.service` sulla porta interna `127.0.0.1:8080` e configurare Nginx (`:80` Hotspot `192.168.4.1` -> 301 `https://starfinder.accesscam.org$request_uri`; `:80` LAN/Wi-Fi esterno -> HTTP + WebSocket diretto; `:443` -> ZeroSSL TLS 1.2/1.3 + WebSocket).

### Changed
- **Sicurezza certificati & compatibilità HTTP/HTTPS PWA (`.gitignore`, `pwa-client/`, `install.sh`, `update.sh`, `pi-server/network_manager.py`):**
  - Esclusi da Git `*.crt`, `*.key`, `*.pem`, `*.csr`, `*.p12`, `*.pfx` e le cartelle `certs/`, `ssl/`, `pi-server/certs/`, `pi-server/ssl/`.
  - Convertite le chiamate API PWA in percorsi relativi (`/api/...`) su same-origin e aggiunto adattamento dinamico/anti-Mixed Content per WebSocket (`wss://` in HTTPS, `ws://` in HTTP) e registrazione Service Worker relativa (`./sw.js`) protetta da `window.isSecureContext`.
  - Rimosso il captive portal hijack globale `address=/#/192.168.4.1` da `install.sh` e `pi-server/setup_pi.sh` e reso `update.sh` pienamente compatibile con Nginx reverse proxy.
  - Aggiornata la cache del Service Worker a `starfinder-v0.5.16`.

## [v0.5.15] - 2026-12-17

### Changed
- **Filtro Rosso / Visione Notturna semplificato a 3 posizioni discrete (`0%` / `50%` / `100%`) (`pwa-client/`):**
  - Sostituito lo slider continuo `#slider-red-shift` nella scheda **Setup** con un controllo segmentato a 3 pulsanti touch-friendly (`0% Spento`, `50% Intermedio`, `100% Rosso Puro`) con evidenziazione attiva coerente con il tema OLED notturno.
  - Aggiunta la normalizzazione automatica `normalizeNightVisionMix()` al boot (sia nello script inline anti-flash di `index.html` sia in `app.js`): eventuali vecchi valori intermedi salvati in `localStorage` (`starfinder_red_shift`, es. `35` o `72`) vengono arrotondati automaticamente al valore più vicino tra `0`, `50` e `100`.
  - Aggiornata la cache del Service Worker a `starfinder-v0.5.15`.

## [v0.5.14] - 2026-12-17

### Fixed
- **Stato di allineamento pulito al boot & gating rigoroso camera LIVE per badge `"Posizione sincronizzata"` e `"AUTO-ALLINEATO"` (`pi-server/`, `pwa-client/`):**
  - Rimosso il falso ancoraggio IMU al boot in `pi-server/ws_server.py` (`_apply_imu_fusion()`): prima di un vero Plate Solve sulla camera live, l'IMU non inventa più un ancoraggio fittizio né forza `solved: True`.
  - Inizializzati esplicitamente a valori puliti (`aligned=False`, `auto_aligned=False`, `last_auto_align_ts=None`, `solve_source=None`, `constellation=None`, `center_object=None`) sia il backend `StarFinderServer` sia lo stato PWA (`pwa-client/js/app.js`), impedendo il ripristino di vecchi stati di allineamento da `localStorage` (`pwa-client/js/storage.js`) e l'inquinamento di `last_telemetry` da parte di `test_image`.
  - Introdotto il campo canonico `solve_source` (`'live'` solo per camera fisica `picamera2`/`opencv`, mai `'sample'`/`'upload'`/`'test'`/`'sim'`): i badge `"Posizione sincronizzata"` e `"AUTO-ALLINEATO"` compaiono esclusivamente dopo un vero Plate Solve LIVE nella sessione corrente (`auto_aligned === true`, `last_auto_align_ts !== null`, `solve_source === 'live'`); all'avvio il badge `"AUTO-ALLINEATO"` resta nascosto e la strip mostra lo stato neutro `"Non ancora allineato"` / `"In attesa di allineamento..."`.
  - Aggiornata la cache del Service Worker a `starfinder-v0.5.14` e aggiunti test automatici di regressione in `tests/test_dual_loop.py` e `tests/test_pwa_assets_and_bootstrap.py`.

## [v0.5.13] - 2026-12-17

### Fixed
- **Opzione `Real-Time Capture (Camera Live)` di default, funzione unica `returnToLiveCapture()` (3s) & protezione allineamento reale (`pi-server/ws_server.py`, `pwa-client/`):**
  - Aggiunta `Real-Time Capture (Camera Live)` (`value="live"`) come prima voce predefinita del selettore `#select-sample-sky`, disabilitando `Risolvi Sample` quando è attiva la cattura reale.
  - Consolidato il ritorno alla camera live nella funzione unica `returnToLiveCapture()` (richiamata sia dal timer 3 s sia dal pulsante manuale `Torna a Camera`): invia esplicitamente `source: "live"` / `exit_test_mode: true` al backend, riporta il menu a tendina su `"live"`, nasconde il banner test e pulisce overlay/pannello risolto del test.
  - Protetto il backend (`ws_server.py`): quando la sorgente attiva è `test_image`, il solver non sovrascrive `_last_valid_solve`, `_imu_anchor` o `last_auto_align_ts` e imposta `auto_aligned: False`.
  - Aggiornata la cache del Service Worker a `starfinder-v0.5.13`.

## [v0.5.12] - 2026-12-17

### Changed
- **Auto-ripristino 3 secondi & isolamento Push-To per la Modalità Test Immagine (`pwa-client/js/app.js`):**
  - Dopo ogni solve o errore/timeout in Modalità Test Immagine, mostra il risultato in Live con badge `TEST` per **`3000 ms`** e ripristina automaticamente la camera live (`restoreLiveCameraSource`), annullando il timer se l'utente clicca manualmente `Torna a Camera` o avvia un nuovo test.
  - Isolata la scheda **Push-To**: i pacchetti `test_image` non sovrascrivono più lo stato reale di allineamento (`state.telemetry`, badge `Posizione sincronizzata`, pulsazione mirino).
  - Aggiornata la cache del Service Worker a `starfinder-v0.5.12`.

## [v0.5.11] - 2026-12-17

### Fixed
- **Header superiore realmente fisso (`position: fixed`) & compensazione dinamica altezza (`pwa-client/`):**
  - Convertito `.app-header` da `position: sticky` (bloccato da `overflow-x: hidden` su `html`/`body`/`#app-container`) a `position: fixed; top: 0; left: 0; right: 0; z-index: 1000;` con sfondo opaco `rgb(var(--bg-page-rgb))` coerente con Red Night Vision e `env(safe-area-inset-top)`.
  - Aggiunta compensazione dinamica `--header-offset` (`syncFixedHeaderOffset()` su init/resize/cambio modalità) applicata a `#app-container` (`padding-top`) e `html` (`scroll-padding-top`), con reset scroll al cambio scheda.
  - Aggiornata la cache del Service Worker a `starfinder-v0.5.11`.

## [v0.5.10] - 2026-12-17

### Changed
- **Separazione netta tra "Stai inquadrando" e "Obiettivo (Target)" & Stato Neutro in Push-To (`pwa-client/`):**
  - L'auto-allineamento dal Plate Solver aggiorna esclusivamente la posizione corrente (`Stai inquadrando:` + IMU/mirino) senza mai selezionare o sovrascrivere automaticamente `state.activeTarget`.
  - Avvio pulito con nessun obiettivo preselezionato (`state.activeTarget = null`) e pulsante `Azzera` (`#btn-clear-target`) quando un target è attivo.
  - Con nessun obiettivo selezionato, la Guida Direzionale resta in stato neutro (niente `IN TARGET`, nessuna freccia attiva) e mostra l'invito cliccabile `"Nessun obiettivo selezionato — Scegli un oggetto nel Catalogo"` (`#btn-pushto-no-target`), continuando ad aggiornare in tempo reale `Stai inquadrando:` e la pulsazione del mirino (con cooldown 3 s).
  - Aggiornata la cache del Service Worker a `starfinder-v0.5.10`.

## [v0.5.9] - 2026-12-17

### Added
- **Auto-Allineamento Automatico in Push-To, Identificazione Cielo & Pulsazione Mirino (`pi-server/ws_server.py`, `pwa-client/`):**
  - Arricchita la telemetria backend con `auto_aligned` e `last_auto_align_ts` a ogni solve valido (con ri-ancoraggio automatico IMU in `_apply_imu_fusion()` e propagazione di `constellation`, `constellation_abbr` e `center_object` anche sui tick IMU).
  - Aggiunta la barra **"Stai inquadrando:"** nella scheda **Push-To** con costellazione/oggetto al centro in tempo reale (es. `Orione · M42`) e stato `"Posizione sincronizzata"` (in modalità `Osservatore` i dettagli tecnici di offset `ΔAz`/`ΔAlt` restano nascosti in `.tech-only`).
  - Aggiunta animazione CSS singola `@keyframes reticle-align-pulse` (~700 ms, coerente col tema notturno/Red Night Vision) e micro-didascalia `"Allineato"` (~1.5 s) sul mirino con cooldown anti-lampeggio (minimo 3 s da fermo o trigger immediato su cambio costellazione / spostamento `> 1.5°`) e vibrazione aptica opzionale (`25 ms`).
  - Aggiornata la cache del Service Worker a `starfinder-v0.5.9`.

## [v0.5.8] - 2026-12-17

### Changed
- **Header Sticky a Riga Singola, Icona Rete SVG Dinamica & Doppia Modalità `Osservatore` / `Tecnico` (`pwa-client/`):**
  - Riorganizzato `<header class="app-header">` in una singola riga fissa (`position: sticky; top: 0; z-index: 1000;`, `backdrop-filter: blur(8px)` e `scroll-padding-top` su `html`): logo + `StarFinder` (con badge versione `.tech-only`) a sinistra, icona SVG dinamica di stato connessione + toggle **`Osservatore` / `Tecnico`** a destra.
  - Spostati nella scheda **Setup** i controlli rapidi di luminosità (`#btn-header-dimmer`), Wake Lock (`#btn-header-wakelock`), pillola rete dettagliata (`#btn-header-net-pill`) e badge FSM (`#fsm-badge`).
  - Sostituito il testo `"OK"` con 4 icone SVG inline dinamiche in `#header-conn-status` (Wi-Fi Client, Hotspot `StarFinder-AP`, Ethernet `eth0`, Wi-Fi barrato + badge rosso `ERROR`) dotate di `title`/`aria-label` espliciti.
  - Introdotta la modalità globale **`Osservatore`** (predefinita, interfaccia semplificata) vs **`Tecnico`** (diagnostica completa) persistita in `localStorage` (`starfinder_ui_mode`) con regola `.mode-observer .tech-only { display: none !important; }` e applicata su header, Push-To, Catalogo, Live e Setup.
  - Aggiornata la cache del Service Worker a `starfinder-v0.5.8`.

## [v0.5.7] - 2026-12-16

### Added
- **Contesto Cielo & Riscontro Visivo Immediato "Campo Risolto" (`pi-server/sky_context.py`, `pi-server/ws_server.py`, `pwa-client/`):**
  - Nuovo modulo offline `pi-server/sky_context.py` con identificazione delle **88 costellazioni IAU** (nome italiano + sigla), proiezione nel FOV di tutti i 154 oggetti StarFinder (110 Messier, 20 NGC/Caldwell, 16 stelle principali, Luna e 7 pianeti) con coordinate pixel `(px_x, px_y)` / normalizzate e separazione dal centro, più linee degli asterismi delle principali costellazioni.
  - Payload `TELEMETRY` arricchito con `constellation`, `constellation_abbr`, `center_object`, `field_objects` e `constellation_lines`.
  - Aggiunto riquadro **"Campo Risolto"** nella scheda **Live** (compatibile con Red Night Vision `0% → 100%`) con costellazione inquadrata, oggetto al centro e badge cliccabili degli oggetti nel campo per impostarli direttamente come target Push-To.
  - Esteso l'overlay Live (`Overlay: ON`) con disegno delle linee di costellazione e marcatori/etichette degli oggetti riconosciuti alle rispettive coordinate pixel.

### Changed
- **Ordine ricerca database FOV basato esclusivamente sul preset lente (`pi-server/ws_server.py`):** rimossa la forzatura su `fov77` dal nome file (`wide`); il solver seleziona il DB primario unicamente in base al profilo camera attivo (`fov60`, `fov30`, `fov77`) usando gli altri come fallback.

### Fixed
- **Attesa avvio porte `:80` / `:443` in `update.sh`:** sostituito il singolo controllo dopo `sleep 2` con un polling con retry fino a `20 s` per evitare falsi warning su Raspberry Pi 2 durante il caricamento iniziale di Python/NumPy.

## [v0.5.6] - 2026-12-16

### Fixed
- **Eliminato limite `3500 ms` in Modalità Test Immagine & soglia residuo 5-inliers (`pi-server/ws_server.py`, `pi-server/plate_solver.py`):**
  - Rimosso il cap intermedio hard-coded da `3500 ms` nel fallback multi-database (`fov77` → `fov60` → `fov30`): ogni tentativo (sia live sia test immagine) dispone ora di almeno **`12000 ms`**.
  - Allentata la soglia di residuo angolare per i match a `5/5 inliers` a `0.30°` (`five_inlier_max_rmse_deg = 0.30`), risolvendo con successo `sky_real_06_wide_ursa_major.jpg` senza falsi positivi sui test negativi.

## [v0.5.5] - 2026-12-16

### Changed
- **Ottimizzazione Plate Solver per Raspberry Pi 2 & Immagini Wide-Field (`pi-server/plate_solver.py`, `pi-server/ws_server.py`, `pwa-client/`):**
  - Abbassata la soglia minima a `min_inliers = 5` con controllo stretto del residuo angolare (`RMSE < 0.15°`), conferma stabilità IMU (`<= 0.2 °/s`) e chiusura anticipata (early-exit) immediata per evitare scansioni di oltre 1000 candidati.
  - Aumentato il timeout predefinito di solve per immagini di test da `8000 ms` a **`12000 ms`** (range slider PWA `1000–15000 ms`).
  - Limitato il numero massimo di stelle estratte/inviate al matcher alle **`22` più luminose** (`max_stars = 22`) e ottimizzato l'ordine di ricerca multi-database dando priorità a **`fov77`** per immagini `wide` o preset grandangolare.
- **`update.sh` (Riepilogo Versione Semantica):** sostituito `Revisione : <hash> -> <hash>` con `Versione : vx.x.x -> vy.y.y` letto da `VERSION` (con fallback a tag Git / commit).
- **`install.sh` & `pi-server/setup_pi.sh` (Stabilità Wi-Fi `rtl8xxxu`, USB Power & Diagnostica):**
  - Configurazione idempotente `/etc/NetworkManager/conf.d/10-wifi-rtl8xxxu.conf` (`wifi.powersave = 2`, `wifi.scan-rand-mac-address = no`) e applicazione automatica di `powersave 2`, `autoconnect yes`, `autoconnect-retries 0` e `mac-address-randomization 1` sui profili Wi-Fi gestiti da NetworkManager.
  - Disattivazione dell'autosuspend USB (`power/control = on`) sul dispositivo associato a `wlan0` quando presente e scrivibile.
  - Verifica sicura di `systemd` attivo prima di `daemon-reload` / `enable` / `restart` di `starfinder.service`.
  - Controllo automatico `vcgencmd get_throttled` con avviso esplicito in caso di undervoltage (`0x50000` o bit di undervoltage attivi).
- Aggiornati `README.md` e `docs/INSTALL_RASPBERRY_PI.md` con diagnostica alimentazione e URL coerenti (`http://<ip>/`, `http://192.168.4.1/`, `http://starfinder.local/`).

## [v0.5.4] - 2026-12-16

### Fixed
- **Fix Falso Timeout Verifica Connessione Wi-Fi nella PWA con `eth0` Attivo (`pwa-client/js/app.js`, `pwa-client/sw.js`):**
  - Corretto il confronto case-sensitive su `st.state` (`CLIENT`/`HOTSPOT`/`ERROR`/`RECOVERY` uppercase dal backend) e introdotta la valutazione esplicita di `wifi_mode === 'client'`, `wifi_ssid` e `wifi_ip` durante il polling su `/api/network/status` in `connectSelectedWifi()`.
  - Aggiunto un controllo finale autorevole dello stato rete prima del messaggio di timeout, così da mostrare la conferma verde con il nuovo IP Wi-Fi anche quando `eth0` resta attivo sulla stessa subnet.
  - Aggiornata la cache del Service Worker a `starfinder-v0.5.4-r2` per invalidare la versione precedente di `app.js`.
- **Timeout Connessione Wi-Fi a `30 s` & Verifica `wlan0:connected` su Stessa Subnet di `eth0` (`pi-server/network_manager.py`):**
  - Portato il timeout di connessione/DHCP Wi-Fi da `20 s` a **`30 s`** (`request_connect_wifi` e `_connect_with_fallback`).
  - Aggiunto `_check_wlan0_connected_to_ssid()` tramite `nmcli -t -f DEVICE,STATE,CONNECTION device` che considera la connessione riuscita non appena `wlan0` risulta `connected` all'SSID richiesto anche con `eth0` attivo sulla stessa subnet, evitando falsi ripristini di `StarFinder-AP` o errori di timeout.
  - Esteso `tests/test_network_manager.py` con test unitario dedicato al timeout DHCP su stessa subnet `eth0` + `wlan0`.

## [v0.5.3] - 2026-12-16

### Fixed
- **Fix Permessi `sudo nmcli` in `systemd`, Rilevamento Simultaneo Ethernet (`eth0`) & Stabilizzazione Avahi mDNS (`starfinder.local`):**
  - **`install.sh`, `update.sh` & `pi-server/setup_pi.sh`:** rimosso `CapabilityBoundingSet=CAP_NET_BIND_SERVICE` (che bloccava `sudo: unable to change to root gid: Operation not permitted`), impostato `NoNewPrivileges=no`, configurato `/etc/sudoers.d/starfinder-wifi` (`0440`) e aggiunta la prevenzione automatica dei conflitti mDNS in `/etc/avahi/avahi-daemon.conf` (`deny-interfaces=wlan0` quando `eth0` ha un IP attivo sulla LAN).
  - **`pi-server/network_manager.py`:** aggiunta pulizia dei profili Wi-Fi duplicati/incompleti prima di `nmcli device wifi connect`, timeout esplicito a `20 s` con messaggi di errore leggibili e ripristino `StarFinder-AP`, più rilevamento simultaneo di `eth0` (`eth_connected`, `eth_ip`) e `wlan0` (`hotspot_active`, `wifi_mode`, `wifi_ip`).
  - **`pwa-client/js/app.js`:** aggiornata la scheda **Setup** e la pillola header per mostrare esplicitamente `"Connesso via Ethernet (IP: ...)"` insieme allo stato reale dell'Hotspot `StarFinder-AP`.
  - **`tests/test_network_manager.py`:** aggiunte verifiche per la pulizia profili duplicati, messaggi di errore leggibili e stato simultaneo Ethernet + Hotspot.

## [v0.5.2] - 2026-12-14

### Changed
- **Miniature Wide-Field (22° FOV) per Tutte le 16 Stelle di Calibrazione (`pwa-client/assets/catalog/hip*.webp`):**
  - Rigenerate esclusivamente le **16** miniature delle stelle luminose (`Polaris`, `Vega`, `Arturo`, `Sirio`, `Betelgeuse`, `Rigel`, `Capella`, `Altair`, `Deneb`, `Aldebaran`, `Antares`, `Spica`, `Regolo`, `Procione`, `Polluce`, `Dubhe`) con inquadratura a campo largo **22° FOV** da **CDS Aladin HiPS `CDS/P/Mellinger/color`**, migliorate in contrasto/nitidezza (`80×80 px` WebP qualità `85`), lasciando invariati Messier, NGC/IC e Pianeti.
  - Aggiornata la cache catalogo del Service Worker (`starfinder-catalog-v2` in `pwa-client/sw.js`) per invalidare le precedenti miniature ravvicinate delle stelle.

## [v0.5.1] - 2026-12-14

### Changed
- **Fotografie Reali a Colori per Tutti i 154 Oggetti del Catalogo & Colori Naturali allo `0%` (`pwa-client/`):**
  - **`pwa-client/assets/catalog/*.webp`:** sostituite tutte le icone SVG e la vecchia cartella `assets/messier/` con **154 fotografie reali a colori** (`80×80 px` WebP qualità `82`): `110` Messier + `20` NGC/IC + `16` stelle da CDS Aladin DSS2 Color e `8` corpi del Sistema Solare (Luna + 7 pianeti) da foto reali NASA/JPL (Wikimedia Commons).
  - **`pwa-client/index.html` & `pwa-client/css/style.css`:** aggiornato `applyNightVisionMix(percent)` affinché allo `0%` (`t = 0`) le miniature mostrino i **colori reali originali** (`--thumb-filter: none`), virando progressivamente (`1% → 100%`) verso il rosso monocromatico puro OLED.
  - **`pwa-client/js/app.js` & `pwa-client/sw.js`:** rimosso il generatore SVG di fallback, collegato ogni oggetto a `./assets/catalog/{id}.webp` e aggiornata la cache `CacheFirst` del Service Worker a `starfinder-catalog-v1` (`/assets/catalog/*.webp`).

## [v0.5.0] - 2026-12-14

### Added
- **Sistema Ibrido di Anteprime Visive Offline (110 Messier WebP + Icone SVG Astronomiche, `pwa-client/`):**
  - **`pwa-client/assets/messier/m1.webp` … `m110.webp`:** aggiunte tutte le **110 miniature fotografiche reali** da NASA SkyView (DSS2 Red, campo `15'–90'` proporzionato all'oggetto, `80×80 px` WebP qualità `80`, totale `180.6 KB`).
  - **`pwa-client/js/app.js`:** implementati `getCatalogThumbnailHTML(item)` e il set di icone SVG astronomiche su misura (galassia spirale, ellittica, ammasso globulare, ammasso aperto, nebulosa diffusa, nebulosa planetaria/SNR, pianeta/Saturno, stella) usate nativamente per NGC/IC/pianeti/stelle e come fallback automatico (`onerror`) per Messier.
  - **`pwa-client/index.html` & `pwa-client/css/style.css`:** miniature `42×42 px` nel **Catalogo** e `36×36 px` nella card **TARGET ATTIVO** (`#target-thumb`) con filtro CSS dinamico `--thumb-filter` sincronizzato allo slider Visione Notturna (`0%` ambra → `100%` rosso puro OLED, zero luce bianca).
  - **`pwa-client/sw.js` & `pi-server/ws_server.py`:** aggiunta cache dedicata `starfinder-messier-v1` con strategia `CacheFirst` per `/assets/messier/*.webp` e MIME type `image/webp`.

## [v0.4.10] - 2026-12-14

### Added
- **Joystick Radiale sotto la Guida Push-To & Sonar Acustico di Prossimità via Web Audio API (`pwa-client/`):**
  - **`pwa-client/index.html` & `pwa-client/css/style.css`:** spostata la card **Joystick Manuale (8 Direzioni)** (`#motor-joystick-card`) immediatamente sotto **Guida Direzionale Push-To** (prima di Posizione Telescopio e Controllo Motori StarDrive) con spaziatura compatta per avere guida e pad radiale insieme su smartphone.
  - **`pwa-client/js/app.js`:** implementato generatore sonoro sintetizzato via `AudioContext` / `OscillatorNode` (zero file audio esterni) con pulsante rapido `Audio: ON/OFF` (`#btn-sonar-audio`, persistito in `localStorage` `starfinder_sonar_audio`, spento di default e sbloccato al primo gesto utente), cadenza progressiva in avvicinamento (`>10°: 1200ms`, `2°–10°: 600ms`, `0.5°–2°: 250ms`, `<0.5°: 100ms`, `520→880 Hz`), tono grave `300 Hz` rallentato in allontanamento e doppio chime armonico (`880 Hz + 1320 Hz`) al raggiungimento `< 0.15°` con silenziamento automatico in target, su chiusura WebSocket e su `visibilitychange`.

## [v0.4.9] - 2026-12-14

### Fixed
- **Icona `apple-touch-icon` inline Base64 per iOS Safari con HTTPS autofirmato (`pwa-client/index.html`):**
  - Incorporata `pwa-client/icons/apple-touch-icon.png` (`180×180` RGB opaca) direttamente come Data URI `data:image/png;base64,...` nel tag `<link rel="apple-touch-icon" sizes="180x180">`, bypassando il blocco di download di iOS/SpringBoard in presenza di certificato HTTPS locale autofirmato.
  - Aggiornato `tests/test_pwa_assets_and_bootstrap.py` e cache Service Worker (`starfinder-v0.4.9`).

## [v0.4.8] - 2026-12-13

### Added
- **Slider "Filtro Visione Notturna (Rosso Puro)" (`0% → 100%`, `pwa-client/`):**
  - **`pwa-client/index.html` & `pwa-client/js/app.js`:** aggiunto lo slider `#slider-red-shift` (`0`–`100`, step `1`, default `0`) nella scheda **Setup** con funzione `applyNightVisionMix(percent)` che interpola linearmente in RGB tutte le variabili CSS semantiche (`--bg-page`, `--bg-card`, `--bg-elevated`, `--text-primary`, `--text-secondary`, `--text-muted`, `--border-subtle`, `--accent-primary`) dalla palette ambra/blu-notte (`0%`) al rosso puro OLED (`100%`), salvando la preferenza in `localStorage` (`starfinder_red_shift`) con applicazione sincrona pre-render anti-flash in `<head>`.
  - **`pwa-client/css/style.css`:** convertite tutte le regole di colore e trasparenza del tema (`v0.4.7+`) a variabili CSS e triplette RGB dinamiche così anche gli SVG (doppie frecce Push-To, mirino centrale, 8 settori del joystick radiale, `STOP`, header e bottom bar) virano uniformemente al rosso puro al 100%.

## [v0.4.7] - 2026-12-13

### Changed
- **Restyling UI Notturno Ambra Scuro, Griglia a Croce Push-To & Joystick Radiale a 8 Settori (`pwa-client/`):**
  - **`pwa-client/css/style.css`:** adottata la palette notturna ad alta leggibilità e zero abbagliamento con sfondo nero/blu-notte `#080A0F`, card `#11151E` (`border-radius: 12px`), riquadri interni `#161B26`, testi/telemetria in ambra scuro (`#B87A32` valori/titoli, `#8F704B` testo standard, `#5E5044` etichette secondarie, `#CC9146` highlight) e accenti rosso cremisi (`#C42E30` / `#9E2224`) su `STOP`, bordo `Allinea (1-Stella)`, punto centrale del mirino e tab attiva in basso.
  - **`pwa-client/index.html`:** ridisegnata la **Guida Direzionale Push-To** in griglia a croce 3×3 centrata (mirino SVG con 16 tacche graduate, riquadri `SU`/`SINISTRA`/`DESTRA`/`GIÙ` con doppie frecce SVG e barra inferiore `Δ ALTITUDINE` / `Δ AZIMUT`) e trasformato il **Joystick Manuale** in anello radiale circolare SVG a 8 settori (`N`, `NE`, `E`, `SE`, `S`, `SW`, `W`, `NW`) attorno al tasto centrale `STOP`, con feedback tattile `.pressed` e `touch-action: none`.

## [v0.4.6] - 2026-12-13

### Added
- **Feedback UI Wi-Fi con Spinner, Banner Esito Verde/Rosso & Priorità Automatica `50` (`pwa-client/`, `pi-server/`):**
  - **`pwa-client/js/app.js` & `pwa-client/css/style.css`:** durante la connessione Wi-Fi il pulsante **Connetti al Wi-Fi** resta disabilitato con spinner animato (`"Connessione a [SSID] in corso..."`) mentre il client verifica l'esito su `/api/network/status`; al termine mostra un banner verde (`.inline-feedback.is-success`, `"Connesso a [SSID] (IP: ...)"`) oppure un banner rosso (`.inline-feedback.is-error`) con il messaggio di errore esatto restituito da `nmcli`.
  - **`pi-server/network_manager.py`:** al collegamento riuscito a una nuova rete Wi-Fi dalla PWA, salva automaticamente il profilo con `connection.autoconnect yes` e `connection.autoconnect-priority 50` (`_configure_client_profile_priority`) così il Raspberry Pi 2 lo preferisce al boot fuori casa.
  - **`tests/test_network_manager.py`:** aggiunto test unitario su `autoconnect=yes`, `autoconnect-priority=50` e propagazione dell'errore `nmcli` con ripristino Hotspot.

## [v0.4.5] - 2026-12-13

### Fixed
- **Verifica & Generazione Completa dei 3 Database FOV (`fov30`, `fov60`, `fov77`):**
  - **`update.sh` & `install.sh`:** inclusa la verifica e la generazione automatica (anti-OOM) di `starfinder_fov30.npz` (`--profile fov30`, range `15°–40°`) insieme a `starfinder_fov60.npz` (`50°–65°`) e `starfinder_fov77.npz` (`66°–88°`), con riga riepilogativa `Database : fov30 OK · fov60 OK · fov77 OK` a fine esecuzione. Corretto anche il riferimento `${DB_FILE}` non definito in `install.sh` → `${DB_FILE_FOV60}`.
  - **`tests/test_pwa_connection.py`:** estesa la verifica presenza DB e la validazione di `/api/camera/profile` a tutti e 3 i profili (`fov30`, `fov60`, `fov77`).

## [v0.4.4] - 2026-12-13

### Added
- **Nuovo Set Icone PWA Astronomiche Opache (iOS/iPadOS & Android, `pwa-client/icons/`):**
  - Aggiunto generatore riproducibile `pwa-client/icons/generate_icons.py` (Pillow, supersampling 1024 px → Lanczos) con sfondo pieno opaco `#0b0304`, mirino ottico stilizzato e stella guida rosso-ambra `#ff3b30` / `#ff9500` (zero trasparenza per iOS).
  - Generati `apple-touch-icon.png` (`180×180`), `icon-192.png` (`192×192`), `icon-512.png` (`512×512`), `icon-512-maskable.png` (`512×512`, safe-zone 80%), `favicon-32.png` (`32×32`) e `favicon.ico` (`16/32/48`), con copie sincronizzate anche nella root `pwa-client/` per il probe automatico `/apple-touch-icon.png` di Safari.
  - Aggiornati `pwa-client/index.html`, `pwa-client/manifest.json` (`background_color: "#0b0304"`, voci `purpose` separate per `"any"` e `"maskable"`), `pwa-client/sw.js` (`starfinder-v0.4.4` con precache completo di `./icons/*`), MIME type `.ico` in `pi-server/ws_server.py` e `tests/test_pwa_assets_and_bootstrap.py`. Mantenuto `apple-mobile-web-app-status-bar-style="black"` per evitare shift della bottom bar su iOS standalone.

## [v0.4.3] - 2026-12-13

### Fixed
- **Allineamento Overlay Canvas Panoramico, Filtro PSF Anti-Rumore JPEG & FOV Asse Maggiore (`pwa-client/`, `pi-server/`):**
  - **`pwa-client/js/app.js` & `pwa-client/sw.js`:** calcolato il rettangolo effettivo renderizzato dall'immagine (`drawX`, `drawY`, `drawW`, `drawH`) in base a `naturalWidth / naturalHeight` (`object-fit: contain`) e aggiunto redraw su evento `load` di `live-preview-img`, eliminando il disallineamento dei cerchietti centroidi sulle bande nere di immagini panoramiche (21:9, 16:9) o quadrate (1:1). Cache SW aggiornata a `starfinder-v0.4.3`.
  - **`pi-server/plate_solver.py`:** aggiunto filtro gaussiano separabile 2D pure-NumPy (`sigma = 1.1 px`) prima della ricerca dei picchi locali, rigetto rumore isolato da 1 pixel, area minima PSF (`>= 4 px`), filtro eccentricità da momenti del secondo ordine (`<= 0.92`), ordinamento per flusso integrato decrescente e normalizzazione FOV coerente sull'asse maggiore (`max(width, height)`).

## [v0.4.2] - 2026-12-13

### Added
- **Completamento Integrazione Seriale & UI StarDrive (ESP32-S3 via USB NDJSON):**
  - **`pi-server/motor_transport.py` & `pi-server/motor_controller.py`:** abilitato `DTR=True` / `RTS=False` per la USB CDC nativa dell'ESP32-S3 (`/dev/ttyACM*`), aggiunta numerazione sequenziale `id` su tutti i comandi NDJSON (`ping`, `get_config`, `set_config`, `slew`, `move_rel` con `speed_deg_s`, `track` con `enable`/`rate_az`/`rate_alt`, `stop`), supporto risposte sia `evt` sia `ok`/`id` e metodo `reconnect(port)` con lista porte disponibili.
  - **`pi-server/ws_server.py`:** esposti gli endpoint REST `/api/stardrive/status`, `/api/stardrive/connect`, `/api/stardrive/config` (`GET`/`POST`), `/api/stardrive/slew` (con blocco sicurezza `aligned == True`), `/api/stardrive/nudge` e `/api/stardrive/stop`, oltre al comando WebSocket `MOTOR_CONNECT`.
  - **`pwa-client/index.html` & `pwa-client/js/app.js`:** rese sempre visibili la card **"Motori & GoTo (StarDrive)"** nella scheda **Setup** (subito sotto *Camera & Plate Solver*, con selettore porta seriale, pulsante **Connetti / Riconnetti** e parametri NVS `steps_per_deg_az`/`alt`, `max_speed_deg_s`, `accel_deg_s2`, `invert_az`/`alt` + **Salva su ESP32**) e la card **"Controllo Motori StarDrive"** nella scheda **Push-To** (subito sotto *Calibrazione Digitale 1-Stella*, con **`DRIVE TO`**, **`STOP`** e **Joystick a 8 direzioni** con `speed_deg_s`).
  - **`tests/test_goto_closed_loop.py`:** esteso con test su `id`/`set_config` NVS, `speed_deg_s` diagonale e REST `/api/stardrive/*`.

### Fixed
- **Priorità Stelle Brillanti, Hot-Reload DB & Ripristino Profilo nei Test (`pi-server/`, `tests/`):**
  - **`pi-server/plate_solver.py`:** ordinata la ricerca dei triangoli in ordine stretto di luminosità (prima tutti i triangoli tra le stelle più brillanti per flusso, fino a mag ~4.7), scalato `min_sep`/`max_sep` in proporzione al FOV attivo (`fov30`/`fov60`/`fov77`) e limitati i centroidi passati a `tetra3` ai 20 più luminosi per evitare stalli su foto reali ricche di stelle deboli.
  - **`pi-server/ws_server.py`:** al cambio profilo da Setup (`set_camera_profile`), azzerati `_last_valid_solve` / `_imu_anchor` e rieseguito immediatamente il plate solving in memoria se è attiva un'immagine di test (`source == "test_image"`), senza richiedere riavvio del servizio.
  - **`tests/test_plate_solve_images.py`:** garantito il ripristino automatico al profilo `fov60` in un blocco `try...finally` (anche se `camera_profile.json` era rimasto su `fov30`) e aggiunta la verifica dell'hot-switch `fov30`.

## [v0.4.1] - 2026-12-13

### Added
- **Pre-elaborazione Immagini Test, Timeout 8000 ms & Profilo Database `fov30` (`15°–40°`):**
  - **Timeout regolabile per immagini statiche (`pi-server/`, `pwa-client/`):** portato il timeout predefinito del Plate Solver per immagini di test a **`8000 ms`** (regolabile da **Setup** tra `1000` e `10000 ms`), lasciando invariato il timeout rapido `1000 ms` per la camera live.
  - **Pre-elaborazione automatica (`CameraCapture.preprocess_test_image`):** conversione a scala di grigi 8-bit, ridimensionamento lato lungo a max `1024 px` e sottrazione del fondo tramite mediana locale su griglia 16×16 (rimuove cuciture di mosaico, vignettatura e gradienti).
  - **Profilo Database `fov30` (`15°–40°`) & Range FOV in UI:** aggiunto `fov30` (`starfinder_fov30.npz`, `fov_min=15°`, `fov_max=40°`) in `pi-server/build_db.py` (`--profile fov30`), `ws_server.py` e nella scheda **Setup** della PWA con indicazione chiara del database attivo e del range FOV supportato (`15°–40°`, `50°–65°`, `66°–88°`).
  - **Dataset & Test (`tests/sample_sky/`, `tests/test_plate_solve_images.py`):** aggiunto il ritaglio ~10° di Orsa Maggiore (`ursa_major_crop_10deg.jpg`) e verifica di pre-elaborazione, timeout `8000 ms` e profili FOV via API.

## [v0.4.0] - 2026-12-13

### Added
- **Modalità Test Immagini Statiche del Cielo (`tests/sample_sky/`, `pi-server/`, `pwa-client/`):**
  - **Dataset `tests/sample_sky/`:** inclusi 2 frame sintetici di riferimento a 60° FOV (`orion_fov60_synthetic.png`, `ursa_major_fov60_synthetic.png`), 7 scatti reali del cielo (`sky_real_01..07`), `metadata.json` (con metadati FOV e risultati attesi) e `tests/sample_sky/README.md`.
  - **Backend `CameraCapture` & `ws_server.py`:** aggiunta opzione `source = "camera" | "test_image"`, endpoint `GET /api/camera/test-images`, `POST /api/camera/test-image` (upload PNG/JPG multipart/base64 o selezione da `tests/sample_sky/`) e `POST /api/camera/source` per ripristinare la camera live. La risoluzione astrometrica calcola RA/Dec e Az/Alt (da GPS e ora impostati) e abilita Sync 1-Stella e `DRIVE TO`.
  - **Frontend PWA (`pwa-client/`):** selettore **Sorgente Immagine Test** nella scheda `Setup` (menu `tests/sample_sky/` + upload PNG/JPG + pulsante ripristino camera + stati espliciti di caricamento/risultato/errore) e badge **`MODALITÀ TEST IMMAGINE`** nella vista `Live`.
  - **Test CLI (`tests/test_plate_solve_images.py`):** esegue il plate solving su tutte le immagini in `tests/sample_sky/` (stampando stelle, match, RA/Dec, ms e stato `PASS/FAIL/INFO`) e verifica E2E gli endpoint `/api/camera/test-image*` (integrato in `tests/run_all.sh`).

## [v0.3.3] - 2026-12-13

### Added
- **Blocco di Sicurezza `DRIVE TO` & Pad Joystick Manuale a 8 Direzioni per StarDrive (`pi-server/`, `pwa-client/`, `tests/`):**
  - **Safety Gate Allineamento (Backend & Frontend):** `MotorController.start_goto()` e gli endpoint WebSocket/REST (`goto_start`, `drive_to`, `slew`) rifiutano il comando con errore esplicito se il telescopio non è allineato (`aligned == False`: nessun Plate Solve valido né Sync 1-Stella). Nella PWA il pulsante **`DRIVE TO`** resta disabilitato con avviso esplicito finché l'allineamento non è completato, sincronizzando lo stato via comando WebSocket `SET_ALIGNMENT`.
  - **Joystick Manuale a 8 Vie (`pwa-client/`, `pi-server/`):** quando StarDrive è connesso, mostra il pad touch 3×3 OLED rosso con 4 direzioni cardinali (`+Alt`, `-Alt`, `-Az`, `+Az`), 4 direzioni diagonali (singolo comando `move_rel` simultaneo con `d_az` e `d_alt`), pulsante centrale **`STOP`** ad alta visibilità e selettore velocità/passo (**Fine `0.25°`**, **Medio `1.0°`**, **Rapido `5.0°`**). Sempre utilizzabile anche prima dell'allineamento per centrare la prima stella di calibrazione, con attivazione automatica di `WakeLock`.
  - **Test CLI (`tests/test_goto_closed_loop.py`):** aggiunta la verifica del blocco `DRIVE TO` con `aligned=False`, dello sblocco con `aligned=True` e dell'invio simultaneo `d_az` + `d_alt` nei movimenti diagonali (unit + WebSocket E2E).

## [v0.3.2] - 2026-12-13

### Added
- **Licenza Proprietaria & Conformità Open-Source (`LICENSE`, `THIRD_PARTY_NOTICES.md`):**
  - Aggiunto `LICENSE` nella root (Proprietaria / Solo uso personale non commerciale, `All Rights Reserved`, `Copyright (c) 2026 debartoloa`).
  - Aggiunto `THIRD_PARTY_NOTICES.md` con tabella dipendenze, crediti scientifici (ESA Hipparcos CDS I/239, Jean Meeus, Paul Schlyter) e testi integrali delle licenze MIT, MIT-CMU, BSD-2/3-Clause e Apache-2.0 (`esa/tetra3`, `aiohttp`, `OpenCV`).
  - Aggiunta la card **Informazioni & Licenza** nella scheda `Setup` della PWA (`pwa-client/index.html`).
  - Sostituito lo schema pinout raster con uno schema vettoriale originale SVG (`hardware/wiring/img/raspberry-pi-2-model-b-pinout.svg`).

### Changed
- Rimossi `python3-smbus` (GPL-2.0) e `websockets` da `install.sh` e rimosso il fallback `import smbus` in `pi-server/imu_mpu6050.py` e `tests/test_mpu6050.py` (ora solo `smbus2`, MIT).
- Rimosso il mirror fallback `brickbots/PiFinder` da `HIPPARCOS_URLS` in `pi-server/build_db.py`, mantenendo solo i server ufficiali CDS.
- Aggiornati `README.md`, `docs/manual/manual_a6.html` e `docs/manual/manual_a6_booklet_a4.html` alla nuova licenza proprietaria e versione `v0.3.2`.

## [v0.3.1] - 2026-12-12

### Changed
- **Controllo Aggiornamenti OTA con Versione Semantica (`VERSION`, `pi-server/network_manager.py`, `pi-server/ws_server.py`, `pwa-client/js/app.js`):**
  - Aggiunto il file centralizzato `VERSION` (`v0.3.1`) nella root del repository, letto in locale e da `origin/main` (con fallback automatico su `APP_VERSION` in `pi-server/build_db.py` / `pwa-client/js/app.js`).
  - Sostituito l'hash del commit Git nei messaggi utente (`"StarFinder è già all'ultima versione (v0.3.1)."`, `"Aggiornato v0.3.0 → v0.3.1..."`) con la versione semantica ufficiale `v0.x.x`; gli hash `old_rev` / `new_rev` restano disponibili nei campi tecnici JSON.
  - Aggiunto l'endpoint di verifica remota `GET /api/update/check` (alias `GET /api/system/update/check`) e normalizzato il campo `status` (`up_to_date` / `updated`) in `POST /api/system/update` per un comportamento coerente nella PWA.
  - Estesa la suite `tests/test_network_manager.py` con test unitari sul confronto semantico locale/remoto.

## [v0.3.0] - 2026-12-11

### Added
- **Supporto Opzionale Modulo Motori Esterno StarDrive (ESP32 + 2× TMC2209 via USB/NDJSON) & GoTo ad Anello Chiuso (`pi-server/`, `pwa-client/`, `tests/`):**
  - **Livello di Trasporto Astratto (`pi-server/motor_transport.py`):** classe base `MotorTransport` (`connect`, `disconnect`, `send_json`, `set_event_callback`), implementazione `UsbSerialTransport` (115200 baud, framing NDJSON `\n`, scansione automatica `/dev/starfinder_motors`, `/dev/ttyACM*`, `/dev/ttyUSB*`, disattivazione sicura `DTR`/`RTS` prima dell'apertura porta e auto-riconnessione hot-plug in background), stub `WifiMotorTransport` per futura modalità wireless e `SimulatedMotorTransport` per simulazione completa.
  - **Controller & FSM GoTo (`pi-server/motor_controller.py`):** macchina a stati esplicita (`DISCONNECTED`, `IDLE`, `SLEWING`, `SETTLING`, `VERIFYING`, `NUDGING`, `TRACKING`, `ERROR`), protocollo NDJSON (`ping`, `get_config`, `config`, `move_rel`, `track`, `stop`, `enable`), calcolo scarti con wrap-around 360° sull'Azimut, ciclo chiuso **Slew → Plate Solve → Micro-correzioni (fino a 3 tentativi, soglia `0.08°`) → Inseguimento siderale Alt-Az** con aggiornamento velocità ogni 2 secondi e calibrazione passo da cielo (`steps_per_deg_override`).
  - **Integrazione Server (`pi-server/ws_server.py`):** sospensione automatica del Plate Solver durante `SLEWING`/`NUDGING`/`SETTLING`, verifica ottica immediata su `arrived`, comandi WebSocket (`goto_start`, `goto_stop`, `motor_track`, `motor_enable`, `motor_get_config`, `motor_set_config`, `motor_calibrate_steps`, `motor_status`), endpoint REST `/api/motor/*` e pieno supporto in `--simulate` senza alterare il funzionamento Push-To quando StarDrive non è collegato.
  - **Integrazione UI PWA (`pwa-client/`):** barra compatta **StarDrive GoTo** nella scheda `Push-To` (visibile solo quando StarDrive è connesso) con **Drive-To**, **STOP Emergenza**, **Inseguimento ON/OFF**, **Sblocca Motori**, stepper di avanzamento in tempo reale e banner errori espliciti; sezione espandibile **Configurazione Motori (StarDrive)** nella scheda `Setup` (denti ruota/pignone Az/Alt, microstep, velocità, accelerazione, inversione assi e **Calibra Passo da Cielo**); estensione del Simulatore Interno browser per l'intero ciclo `Slew -> Plate Solve -> Nudge -> Track`.
  - **Test CLI (`tests/test_goto_closed_loop.py`):** suite mock NDJSON + E2E WebSocket (integrata in `tests/run_all.sh`) per handshake, configurazione pulegge, sequenza chiusa con wrap-around 360°, gestione errori e stop di emergenza.

## [v0.2.9] - 2026-12-10

### Added
- **Nuova Tab `Live` nella PWA & Telemetria Diagnostica On-Demand del Plate Solver (`pi-server/`, `pwa-client/`):**
  - **Backend `pi-server/ws_server.py` & `pi-server/plate_solver.py`:** aggiunto il comando WebSocket `{"type": "set_preview", "enabled": true|false}` (default `false`, con disattivazione automatica alla disconnessione dei client). Quando attivo, comprime il frame camera in anteprima leggera (`<= 480×360`, JPEG q=65 / fallback PNG base64) e include `solver_debug` (`detected_stars`, `matched_stars`, `matched_asterisms` e `reasoning_steps` con motivi `SOLVED`, `SLEWING`, `POCHE_STELLE`, `SANITY_CHECK_ALT`, `ANTI_TELEPORT`).
  - **PWA (`pwa-client/`):** quarta tab **`Live`** nella barra di navigazione inferiore (`Push-To` | `Catalogo` | `Live` | `Setup`) con `<canvas>` overlay night-vision rosso (cerchi tratteggiati per stelle rilevate, cerchi luminosi + nomi catalogo per gli inliers, triangoli degli asterismi e mirino ottico), pannello **"Ragionamento Plate Solver"** in 4 step, pulsante **Congela Frame**, toggle **Overlay ON/OFF** e slider rapidi Esposizione/Gain.
  - **Test CLI `tests/test_live_preview.py`** (integrato in `tests/run_all.sh`) per verificare il toggle `set_preview` e la struttura completa di `solver_debug`.

## [v0.2.8] - 2026-12-10

### Added
- **Auto-attivazione trasparente del `venv` in `tests/` (`tests/_venv_bootstrap.py`):**
  - Ogni script `tests/test_*.py` importa `_venv_bootstrap` all'avvio: se lanciato con il `python3` di sistema (`sys.prefix == sys.base_prefix`) e `pi-server/venv/bin/python3` è presente, riavvia automaticamente se stesso tramite `os.execv()` preservando tutti gli argomenti CLI (`sys.argv`).
- **Screen Wake Lock API potenziata (`pwa-client/`):**
  - Aggiunto pulsante/indicatore rapido `Schermo: ON/OFF/TAP` (`#btn-header-wakelock`) sempre visibile nell'header PWA, acquisizione automatica anche al primo tap/gesto dell'utente (`bindFirstTapWakeLock`) per iOS Safari / Android Chrome e riacquisizione automatica al rientro su `visibilitychange`.
- **Nuove Icone Night-Vision HD per PWA & Home Screen (`pwa-client/`):**
  - Aggiunti `favicon.svg`, `icon-192.png` (192×192), `icon-512.png` (512×512), `icon-512-maskable.png` (512×512 adaptive safe-zone) e `apple-touch-icon.png` (180×180), collegati in `manifest.json`, `index.html` e `sw.js` (`starfinder-v0.2.8`).
- **Test CLI `tests/test_pwa_assets_and_bootstrap.py`** (integrato in `tests/run_all.sh`) per verificare bootstrap `venv`, `manifest.json`, dimensioni icone e Wake Lock.

## [v0.2.7] - 2026-12-08

### Added
- **Architettura Doppio Loop Notturno & Filtro Anti-Mosso Giroscopico (`pi-server/imu_mpu6050.py`, `pi-server/camera_capture.py`, `pi-server/ws_server.py`):**
  - **Cadenza notturna fissa a `1.0 FPS`:** aggiornati i parametri predefiniti della camera OV5647 a `exposure_ms = 800.0`, `AnalogueGain = 8.0`, `FrameDurationLimits = (1_000_000, 1_000_000)` µs e `solve_interval = 1.0 s`.
  - **Filtro anti-mosso (`> 3.0 °/s`):** `MPU6050Reader` calcola la velocità angolare 3D a 25 Hz (`angular_rate_dps`, buffer `get_peak_angular_rate_since()`); se durante lo scatto il telescopio supera `3.0 °/s`, `ws_server.py` salta il plate solving su stelle strisciate, imposta `"slewing": true` e `"slew_rate_dps"` nella telemetria WebSocket e mantiene fluida la posizione via IMU in parallelo a 10 Hz.
  - **Test CLI `tests/test_dual_loop.py`** (integrato in `tests/run_all.sh`) per verificare i default notturni e il blocco del plate solving durante lo slew.

## [v0.2.6] - 2026-12-08

### Added
- **Supervisore di Rete Resiliente a 3 Fasi & Memoria 10 Reti Wi-Fi Note (`pi-server/network_manager.py`, `pi-server/ws_server.py`):**
  - **Memoria 10 Reti Wi-Fi (`MAX_KNOWN_WIFI = 10`):** imposta `connection.autoconnect yes` sui profili client salvati ed elimina automaticamente i profili Wi-Fi client più vecchi oltre il decimo, proteggendo sempre `StarFinder-Hotspot` / `StarFinder-AP` / `StarFinder`.
  - **Fase 1 (Boot 15s):** attende fino a 15 secondi l'aggancio a una rete nota; in assenza di reti note attiva subito l'Hotspot (`192.168.4.1`).
  - **Fase 2 (Hotspot senza spegnimenti ciechi):** verifica i client connessi tramite `iw dev wlan0 station dump`; con client connessi (`> 0`) non interrompe mai l'Hotspot. Solo dopo **3 minuti** senza client scansiona le reti e passa a Client **esclusivamente** se una delle 10 reti note è visibile.
  - **Fase 3 (Caduta segnale Client 20s):** se la connessione Wi-Fi Client cade e non si ripristina entro 20 secondi, riattiva automaticamente l'Hotspot.
  - **`GET /api/network/status`:** espone ora anche `known_networks_count`, `known_networks_max` (`10`), `known_networks`, `hotspot_clients` e `supervisor_active`.
- **Test CLI Gestore Rete (`tests/test_network_manager.py` integrato in `tests/run_all.sh`):**
  - Verifica unitaria/mock della logica delle 10 reti note e delle 3 fasi del supervisore + controllo live di `/api/network/status`, 100% sicuro su sessioni SSH attive.
- **Test Camera Live (`tests/test_camera_live.py`):** aggiunto flag `--fps` (`0.5–30`, default `10.0`), adattamento automatico `ExposureTime` quando `fps > 2`, selettore FPS live nella pagina web ed endpoint `POST /api/fps`.

## [v0.2.5] - 2026-12-08

### Added
- **Supporto Multi-Ottica OV5647 (`FOV 60°` Standard vs `FOV 77°` Wide / LED IR smontabili):**
  - **`pi-server/build_db.py`:** aggiunti profili `CAMERA_PROFILES` (`fov60` e `fov77`), flag `--profile {fov60,fov77,all}` e generazione dedicata di `pi-server/data/starfinder_fov60.npz` e `pi-server/data/starfinder_fov77.npz` (con generazione automatica di entrambi in `install.sh` e `update.sh`).
  - **Backend `pi-server/ws_server.py`:** persistenza del profilo attivo in `pi-server/data/camera_profile.json` (default `fov60`), endpoint `GET /api/camera/profile` e `POST /api/camera/profile` con ricaricamento a caldo del database `.npz` in `PlateSolver` (protetto da lock thread-safe) e aggiornamento immediato di `fov_deg` e `camera_profile` nella telemetria WebSocket e in `/api/status`.
  - **PWA Setup (`pwa-client/`):** selettore **Ottica Camera (FOV)** (`60° · OV5647 Standard` vs `77° · OV5647 Wide (LED smontabili)`) con stato di caricamento esplicito e conferma del FOV attivo; Service Worker aggiornato a `starfinder-v0.2.5`.
  - **Test CLI (`tests/test_pwa_connection.py`):** aggiunta verifica automatica della presenza di `starfinder_fov60.npz` e `starfinder_fov77.npz` e della risposta valida di `GET /api/camera/profile`.

## [v0.2.4] - 2026-12-07

### Changed
- **Pillola di stato rete persistente nell'header PWA (`pwa-client/`):**
  - Aggiunta nella barra superiore una pillola cliccabile sempre visibile (`CAMPO · Hotspot` in rosso notturno oppure `CASA · <SSID>` in ambra evidenziato) che porta direttamente alla card Rete nella scheda Setup.
- **Selettore a due schede (Segmented Control) nella scheda Setup:**
  - Sostituiti i controlli sparsi con il selettore unico **`CAMPO (Hotspot)`** vs **`CASA / AGGIORNA (Wi-Fi)`**.
  - Nella scheda **CAMPO** è visibile lo stato dell'Access Point `StarFinder` e il pulsante grande **Passa a Modalità Campo (Offline)** quando il Pi è collegato a un Wi-Fi esterno.
  - Nella scheda **CASA / AGGIORNA** la scansione reti (`/api/wifi/scan`) si apre automaticamente, e il pulsante **Aggiorna StarFinder** viene mostrato attivo solo con Internet disponibile (altrimenti sostituito da *"Collegati a un Wi-Fi per verificare aggiornamenti"*).
- **Auto-switch di rete al boot (`pi-server/network_manager.py`, `pi-server/ws_server.py`):**
  - All'avvio del servizio, `ensure_boot_connectivity(wait_seconds=15.0)` attende fino a 15 secondi l'eventuale connessione automatica a una rete Wi-Fi client salvata (es. router di casa); se nessuna rete nota si connette (es. sul campo), attiva automaticamente l'hotspot `StarFinder` (`192.168.4.1`), mantenendo il fallback di sicurezza a 30 secondi sui tentativi manuali di connessione Wi-Fi.

## [v0.2.3] - 2026-12-07

### Added
- **Gestione Connettività Wi-Fi & Aggiornamento OTA direttamente dalla PWA (`pi-server/network_manager.py`, `pi-server/ws_server.py`, `pwa-client/`):**
  - **Modello a due modalità nella scheda Setup:** **Modalità Campo (Hotspot Offline `StarFinder-AP` / `192.168.4.1`)** per osservazione sotto le stelle e **Modalità Manutenzione (Client Wi-Fi)** per collegare il Raspberry Pi a un router o all'hotspot dello smartphone senza SSH.
  - **Endpoint REST Backend:**
    - `GET /api/network/status` (modalità attiva `hotspot`/`client`/`offline`, SSID, IP, raggiungibilità Internet `online: true/false`).
    - `GET /api/wifi/scan` (scansione reale `nmcli --rescan yes`, filtraggio SSID vuoti/duplicati, ordinamento per segnale decrescente).
    - `POST /api/wifi/connect` (passaggio a rete Wi-Fi client con messaggio guida verso `https://starfinder.local/` e **fallback automatico di sicurezza dopo 30 secondi** all'hotspot `StarFinder-AP` se la connessione fallisce).
    - `POST /api/network/hotspot` (ritorno con un clic alla Modalità Campo).
    - `POST /api/system/update` (aggiornamento OTA da GitHub con `git fetch`/`reset`, `pip install` condizionale e riavvio controllato di `starfinder.service`).
  - **Card "Connettività & Manutenzione" nella PWA** (tema Night Vision OLED `#000000` + `#FF1E1E`, lista reti selezionabile touch-friendly, pulsante *Torna a Modalità Campo*, pulsante *Aggiorna Sistema* abilitato solo se `online: true`, stati espliciti di caricamento ed errore).
  - **Permessi sudo mirati (`/etc/sudoers.d/starfinder-net`)** in `install.sh` e `update.sh` (validati con `visudo -cf`) per consentire a `starfinder.service` di eseguire `nmcli` e riavviare il servizio senza password.
  - **Middleware CORS** in `pi-server/ws_server.py` per `/api/*` e bypass cache `/api/` in `pwa-client/sw.js` (`starfinder-v0.2.3`).

## [v0.2.2] - 2026-12-04

### Added
- **Suite di Test CLI Diagnostici (`tests/`):**
  - `tests/test_pwa_connection.py`: verifica HTTP (`:80`), HTTPS (`:443`) e telemetria WebSocket (`ws://` / `wss://`).
  - `tests/test_mpu6050.py`: test lettura I2C (`0x68`) su 5 campioni accelerometro/giroscopio e verifica anti-freeze.
  - `tests/test_mpu_orientation.py`: test interattivo guidato in 3 step per verificare l'orientamento fisico della schedina MPU-6050 (Altitudine + Azimut).
  - `tests/test_camera.py`: scatto reale OV5647 in `tests/output/` con verifica risoluzione, dimensione (>10 KB) e luminosità.
  - `tests/test_camera_live.py`: streaming MJPEG live neutro su porta `8888` con esatta risoluzione, FPS target e FPS reali di StarFinder.
  - `tests/run_all.sh` (`--interactive` opzionale) e `tests/README.md`; aggiunta `tests/output/` a `.gitignore`.
- **Supporto HTTPS (:443) & WSS locale per Geolocation GPS e GitHub Pages:**
  - Generazione idempotente del certificato X.509 autofirmato (valido 10 anni, con SAN per `DNS:starfinder.local`, `DNS:localhost`, `IP:127.0.0.1`, `IP:192.168.4.1` e IP locale corrente) in `/etc/starfinder/ssl/{cert.pem,key.pem}` dentro `install.sh`, `update.sh` e `pi-server/setup_pi.sh`.
  - Riavvio automatico di `starfinder.service` in `pi-server/setup_pi.sh` (`daemon-reload` + `enable --now` / `restart`) e verifica automatica di entrambe le porte `80` (HTTP) e `443` (HTTPS) al termine di `update.sh`.
  - Doppio ascolto contemporaneo **HTTP/WS (`:80`)** e **HTTPS/WSS (`:443`)** nello stesso event loop `aiohttp` in `pi-server/ws_server.py` (con `SSLContext` automatico se i file PEM sono presenti) ed endpoint `/cert` / `/starfinder.crt` per scaricare il certificato su iOS/Android.
- **PWA (`pwa-client/`):** selezione automatica `wss://` (porta 443 di default) quando aperta in `https:` (incluso `https://debartoloa.github.io/StarFinder/`) e fallback esplicito alle ultime coordinate GPS salvate in `localStorage` se la geolocalizzazione non è disponibile.
- Aggiornati `README.md` e `docs/INSTALL_RASPBERRY_PI.md` con la guida per accettare/installare il certificato locale e sbloccare il pulsante **Acquisisci GPS**.

## [v0.2.1] - 2026-12-04

### Added
- **Lettura reale MPU-6050 su I2C1 (`0x68`) & Fusione Live (`pi-server/imu_mpu6050.py`):**
  - Nuovo driver asincrono `MPU6050Reader` (`smbus2` / `smbus`) che risveglia l'MPU-6050 (`0x6B=0x00`), legge in burst 14 byte (`0x3B..0x48`) a 25 Hz, calibra il bias giroscopico e calcola Altitudine/Azimut con filtro complementare.
  - Rileva sempre l'MPU-6050 fisico su `/dev/i2c-1` (`0x68`) **anche in modalità `--simulate`** (quando la camera OV5647 non è ancora collegata), facendo fallback a IMU inattiva solo se `0x68` non risponde.
  - `ws_server.py` trasmette gli aggiornamenti di orientamento in tempo reale (10 Hz durante il movimento) aggiornando `ra`, `dec`, `alt`, `az`, `roll` e `imu` nel payload `TELEMETRY` verso la PWA.
- **Permessi I2C automatici:** aggiunto `smbus2>=0.4.3` in `pi-server/requirements.txt` e `SupplementaryGroups=i2c video` in `starfinder.service` (`install.sh` e `update.sh`).

## [v0.2.0] - 2026-12-02

### Added
- **Modulo Guida / Autoguida Asincrono & Protocollo Meade LX200 (`pi-server/guider.py`, `pi-server/config.py`):**
  - **I/O Seriale Non-Bloccante per Raspberry Pi 2 Model B:** worker UART dedicato (`LX200SerialWorker`) con coda thread-safe, polling leggero (`150 ms` configurabile `100–250 ms`), supporto `/dev/serial0` (`8N1`, `9600`/`115200` baud) o adattatori USB-Seriali tramite `config.py` / variabili d'ambiente `STARFINDER_UART_*`, con fallback mock automatico in simulazione.
  - **FSM Esplicita (`GuideState`):** `IDLE`, `CALIBRATING`, `GUIDING`, `PAUSED`, `ERROR` con transizioni validate, deadband (`deadband_arcsec`), guadagni proporzionali (`gain_ra`, `gain_dec`) e finestra minima tra correzioni (`min_correction_interval_ms`).
  - **Protocollo Meade LX200:** invio `:RG#` all'avvio guida, impulsi `:Mn#`/`:Ms#`/`:Me#`/`:Mw#` abbinati a `:Qn#`/`:Qs#`/`:Qe#`/`:Qw#` e `:Q#`; gestione query/comandi in ingresso (`:GVP#` → `StarFinder#`, `:Q#` → arresto immediato, `:DPGSTAT#` → stato guida).
  - **Watchdog di Sicurezza & Diagnostica:** timer rigido `max_pulse_ms` con blocco `finally` + watchdog indipendente su thread seriale che emette sempre `:Q#` su errore/timeout/cancellazione, *Safety Stop* automatico dopo `max_missed_frames` frame non risolti, stato `GUIDE_STATUS` via WebSocket e endpoint HTTP `GET /api/guide/status` + `POST /api/guide/command`.
  - **Suite di test `pi-server/test_guider.py`:** verifica FSM, deadband/cooldown, comandi LX200 TX/RX, watchdog impulso, safety stop ed end-to-end su `ws_server.py --simulate`.
- **Disabilitazione Console Seriale in `install.sh`:** installa `python3-serial` e disabilita automaticamente `serial-getty` su `/dev/serial0` abilitando l'UART hardware per LX200.

## [v0.1.4] - 2026-12-01

### Added
- **Deploy automatico PWA su GitHub Pages (`.github/workflows/pages.yml`):** pubblica `pwa-client/` su `https://debartoloa.github.io/StarFinder/` tramite `actions/configure-pages@v5`, `actions/upload-pages-artifact@v3` e `actions/deploy-pages@v4` (trigger su `push` in `pwa-client/**` o `workflow_dispatch`).
- **Script di aggiornamento rapido `update.sh`:**
  - Rilevamento automatico della directory del repository Git e sincronizzazione pulita (`git fetch origin` + `git reset --hard origin/main`) che preserva i file non tracciati (`pi-server/data/*.npz`, `pi-server/venv/`).
  - Aggiornamento condizionale delle dipendenze Python solo quando `pi-server/requirements.txt` cambia tra `OLD_REV` e `NEW_REV`, più verifica/rigenerazione anti-OOM del database `starfinder_fov60.npz` se mancante.
  - Riavvio automatico di `starfinder.service` (`systemd`) con verifica stato `active` e stampa del riepilogo (`OLD_REV -> NEW_REV` e URL PWA).

### Changed
- `install.sh`: rimossa la duplicazione della logica di aggiornamento; se `$HOME/StarFinder/.git` è già presente, aggiorna `update.sh` e delega direttamente l'esecuzione a `~/StarFinder/update.sh`, garantendo sempre `chmod +x` sullo script.
- `README.md`: aggiunta la sezione **"Aggiornamento Rapido"** con `~/StarFinder/update.sh` e il comando `curl ... | bash`.

## [v0.1.3] - 2026-12-01

### Added
- **Hotspot Wi-Fi automatico integrato in `install.sh`:** configura automaticamente `StarFinder-AP` (password `starfinder123`, IP statico `192.168.4.1/24`, `ifname '*'`, `autoconnect yes`, priorità `10`) tramite `NetworkManager` (`nmcli`) al termine dei download, senza interrompere l'eventuale sessione SSH su Wi-Fi domestico (attivazione immediata se installato via `eth0`, oppure automatica al riavvio/sul campo).
- **Accesso diretto senza porta `:8080` & Captive Portal:**
  - Servizio `starfinder.service` configurato sulla porta `80` tramite `AmbientCapabilities=CAP_NET_BIND_SERVICE` (esecuzione non-root e zero overhead di reverse proxy su Pi 2).
  - Risoluzione locale `starfinder.local` + Captive Portal DNS (`dnsmasq-shared.d/starfinder.conf`) e route HTTP di redirect in `pi-server/ws_server.py` (`/generate_204`, `/hotspot-detect.html`, `/connecttest.txt`, `/ncsi.txt`) verso `http://192.168.4.1/`.

### Changed
- `pwa-client/js/storage.js`: auto-rilevamento dinamico dell'endpoint WebSocket su `window.location.host` (compatibile sia con porta `80` su `http://192.168.4.1` / `http://starfinder.local` sia con porta `:8080` in simulazione su PC).
- `pi-server/setup_pi.sh`: semplificato a wrapper leggero di sola retrocompatibilità per la configurazione rete (non più necessario per gli utenti finali).
- `README.md` e `docs/INSTALL_RASPBERRY_PI.md`: aggiornati al flusso semplificato in 3 passi senza `:8080` né script manuali.

## [v0.1.2] - 2026-12-01

### Added
- **Installazione automatica Tetra3 & Anti-OOM in `install.sh`:**
  - Installazione diretta di `tetra3` (`git+https://github.com/esa/tetra3.git`), `Pillow` e `tqdm` nel virtualenv (`--system-site-packages`).
  - Generazione idempotente di `pi-server/data/starfinder_fov60.npz` con attivazione automatica di 1 GB di swap temporaneo (`/var/swap_build`) sui dispositivi con RAM < 1.5 GB (Raspberry Pi 2 Model B) e rimozione garantita subito dopo la build per preservare la microSD.
- **Download automatico Hipparcos in `pi-server/build_db.py`:** scarica automaticamente `hip_main.dat` (CDS / mirror pubblico) se non presente e genera il database Tetra3 tarato su OV5647 (`max_fov=65`, `min_fov=50`, `star_max_magnitude=6.0`, `pattern_max_error=0.005`), mantenendo il fallback automatico puro NumPy se offline o senza `tetra3`.

### Changed
- `pi-server/plate_solver.py` e `pi-server/build_db.py` usano di default `data/starfinder_fov60.npz`.
- `pi-server/camera_capture.py` (`SyntheticSkyRenderer`) supporta ora nativamente sia i database Tetra3 (`star_table`) sia i database StarFinder NumPy (`star_vecs`).

## [v0.1.1] - 2026-12-01

### Added
- Script di installazione automatica one-line `install.sh` alla radice del repository (`curl -sSL https://raw.githubusercontent.com/debartoloa/StarFinder/main/install.sh | bash`) per Raspberry Pi OS Bookworm / Trixie 32-bit:
  - Installazione dipendenze APT aggiornate (`git`, `python3-pip`, `python3-venv`, `python3-opencv`, `python3-numpy`, `python3-scipy`, `python3-smbus`, `i2c-tools`, `libopenblas-dev` al posto del deprecato `libatlas-base-dev`) e abilitazione automatica I2C.
  - Clone/aggiornamento automatico in `$HOME/StarFinder`, creazione virtualenv con `--system-site-packages`, installazione `aiohttp` / `websockets` / `requirements.txt` e generazione automatica del database stellare FOV 60°.
  - Configurazione, abilitazione e avvio immediato del servizio `systemd` (`starfinder.service`) con stampa dell'indirizzo IP locale per aprire la PWA.
- Aggiunto `.gitattributes` per garantire line-ending Unix (`LF`) su tutti gli script `.sh`.

### Changed
- Aggiornati `README.md` e `docs/INSTALL_RASPBERRY_PI.md` con la procedura di installazione rapida a riga singola.

## [v0.1.0] - 2026-12-01

### Added
- **Architettura Monorepo Disaccoppiata:** separazione netta tra unità ottica (`/pi-server`), client mobile (`/pwa-client`), documentazione hardware (`/hardware`) e guide tecniche (`/docs`).
- **Backend `/pi-server` (Python 3.11+ per Raspberry Pi 2 Model B):**
  - `camera_capture.py`: acquisizione frame grayscale `uint8` tramite `picamera2` con fallback OpenCV e generatore sintetico `--simulate` con controllo real-time di esposizione (`200–2000 ms`), gain analogico (`1.0–16.0`) e soglia `sigma` (`3.0–15.0`).
  - `build_db.py`: generatore database stellare offline `.npz` tarato su **FOV 60°** e magnitudine limite `6.0` (400 stelle J2000, 12.604 triangoli geometrici) con supporto opzionale per database nativo `tetra3`.
  - `plate_solver.py`: estrazione centroidi sub-pixel con stima sfondo mediana/MAD e filtro hot-pixel, FOV gate rigoroso `60° ± 6°`, integrazione `tetra3` + solver geometrico offline puro NumPy e `AttitudeSmoother` a quaternioni.
  - `ws_server.py`: server asincrono `asyncio` + `aiohttp` con servizio file statici PWA su porta `8080`, endpoint WebSocket `/ws` (`SET_LOCATION`, `SET_CAMERA`, `TELEMETRY`), `/api/status` e Macchina a Stati Finiti (`ServerState`).
  - `test_solve.py`: suite di verifica su 6 regioni celesti sintetiche e supporto immagini reali (`--image`).
  - `setup_pi.sh`: script di provisioning per Raspberry Pi OS Lite Bookworm 32-bit, hotspot `StarFinder-AP` (`192.168.4.1`) e servizio `systemd`.
- **Frontend `/pwa-client` (PWA Vanilla HTML5 / CSS3 / ES6+):**
  - Tema **Night Vision** OLED Pure Black (`#000000`) + Night Red (`#FF1E1E`) con slider dimmer software globale (`15%–100%`), `Screen Wake Lock API` e layout iOS Standalone compliant.
  - `astro_math.js`: calcolo Giorno Giuliano (JD), GMST/LST, conversione bidirezionale `RA/Dec (J2000)` ↔ `Alt/Az`, separazione angolare e calibrazione digitale a 1 stella (*Offset Sync*).
  - `catalog.js`: catalogo offline completo dei **110 oggetti Messier** (nomi comuni in italiano), 20 oggetti NGC/Caldwell, 16 stelle di allineamento e calcolo effemeridi planetarie + Luna.
  - `app.js`: schermata Push-To con frecce direzionali e reticolo, ricerca/filtri catalogo, controlli camera real-time, FSM esplicita e **Simulatore Telescopio Virtuale** integrato.
  - Asset PWA store-ready (`manifest.json`, `sw.js`, icone PNG `192×192` e `512×512`, screenshot mobile/desktop, `.well-known/assetlinks.json`).
- **Documentazione & Hardware:**
  - `hardware/wiring/README.md` (BOM e schema GPIO Raspberry Pi 2 ↔ MPU6050 / OV5647) e `hardware/enclosure/README.md` (quote meccaniche e specifiche stampa PETG).
  - Guide in `docs/` (`INSTALL_RASPBERRY_PI.md`, `CALIBRAZIONE_1_STELLA.md`, `PROTOCOLLO_WEBSOCKET.md`) e `ROADMAP.md`.
