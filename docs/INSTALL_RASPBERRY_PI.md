# Guida all'Installazione su Raspberry Pi 2 Model B

Guida dettagliata per configurare **StarFinder** su **Raspberry Pi 2 Model B (1 GB RAM)** con **Raspberry Pi OS Lite (Bookworm 32-bit)**.

---

## 1. Preparazione della MicroSD

1. Scarica **Raspberry Pi Imager**.
2. Scegli il dispositivo **Raspberry Pi 2** e il sistema operativo **Raspberry Pi OS Lite (32-bit) — Bookworm**.
3. Nelle impostazioni avanzate di Imager:
   - Imposta hostname `starfinder`
   - Abilita **SSH** (utente `pi` o tuo utente)
   - Configura temporaneamente la tua rete Wi-Fi/Ethernet domestica per il primo accesso.

---

## 2. Collegamento Hardware

Prima di alimentare il Pi 2, collega:
- Camera CSI **OV5647 NoIR (4mm F2.0)** alla porta `CAMERA`
- Dongle Wi-Fi USB **TP-Link TL-WN725N**
- *(Opzionale)* Modulo **MPU6050 (GY-521)** sui pin I2C (`GPIO2/SDA`, `GPIO3/SCL`, `3.3V`, `GND`)

---

## 3. Installazione Completa One-Line (`install.sh`)

Accedi via SSH al Raspberry Pi ed esegui un **singolo comando**:

```bash
curl -sSL https://raw.githubusercontent.com/debartoloa/StarFinder/main/install.sh | bash
```

Lo script esegue automaticamente l'intera configurazione in modo idempotente:
1. Installa le dipendenze OS (Bookworm / Trixie 32-bit), `network-manager`, `avahi-daemon`, `python3-serial`, abilita I2C e disabilita `serial-getty` su `/dev/serial0`.
2. Clona/aggiorna `~/StarFinder`, crea il virtualenv Python (`--system-site-packages`) e installa **ESA Tetra3**.
3. Scarica `hip_main.dat` e genera `pi-server/data/starfinder_fov60.npz` (con swap temporaneo anti-OOM da 1 GB su Pi 2).
4. Crea (solo se assente) la **Root CA privata** (`StarFinder Root CA`, valida **10 anni** in `/etc/ssl/starfinder-ca/`) ed emette il **certificato SSL server** (`starfinder.local`, valido **180 giorni** per compatibilità con i browser moderni, rinnovato automaticamente ogni settimana dal timer systemd `starfinder-cert-renew.timer` tramite `scripts/renew_server_cert.sh`, con SAN per `starfinder.local`, `localhost`, `127.0.0.1`, `192.168.4.1` e gli IP locali correnti). Avvia poi `starfinder.service` in doppio ascolto **HTTP/WS (`:80`)** e **HTTPS/WSS (`:443`)** (`Restart=always`, `RestartSec=3`, `CAP_NET_BIND_SERVICE`).
5. Configura l'Hotspot Wi-Fi **`StarFinder-AP`** (`192.168.4.1`, password `starfinder123`), mDNS (`starfinder.local`), Captive Portal, regole `NetworkManager` per dongle **`rtl8xxxu`** (`/etc/NetworkManager/conf.d/10-wifi-rtl8xxxu.conf`, `powersave=2`, no MAC randomization) e disattiva il risparmio energetico USB su `wlan0` (`power/control=on`).
6. Verifica la stabilità dell'alimentazione tramite `vcgencmd get_throttled`, avvisando in caso di undervoltage (`0x50000` / bit di calo tensione attivi).

---

## 4. Verifica e Manutenzione del Servizio

```bash
# Stato del servizio
sudo systemctl status starfinder

# Log in tempo reale
journalctl -u starfinder -f

# Riavvio manuale
sudo systemctl restart starfinder

# Controllo alimentazione / undervoltage
vcgencmd get_throttled

# Suite test CLI diagnostici (PWA, MPU-6050, scatto camera)
~/StarFinder/tests/run_all.sh
```

---

## 5. Utilizzo sul Campo

1. Alimenta il Raspberry Pi 2 con un alimentatore o power bank **5V stabile (≥ 2.5A)** e un cavo Micro-USB corto e di buona qualità, quindi attendi ~30–40 secondi.
2. Connetti lo smartphone alla rete Wi-Fi **`StarFinder-AP`** (password: **`starfinder123`**).
3. Apri il browser su **`http://starfinder.local/`** (o `http://192.168.4.1/`): al primo avvio in HTTP la PWA rileva automaticamente se la Root CA privata è già installata e, in caso contrario, propone il passaggio guidato su **`http://starfinder.local/cert`**.

### Sblocco GPS (HTTPS) e Installazione Root CA (10 anni) su Smartphone / PC
I browser mobili abilitano `navigator.geolocation` (**Acquisisci GPS**) e il Service Worker offline solo su connessioni **HTTPS** fidate:
- **Procedura guidata (`/cert`):** apri **`http://starfinder.local/cert`** (o premi **Attiva GPS (consigliato)** nel banner della PWA) e scarica `StarFinderCA.crt`:
  - **iPhone / iPad:** conferma il download del profilo, vai in **Impostazioni → Generali → VPN e gestione dispositivi → Installa**, poi in **Impostazioni → Generali → Info → Attendibilità certificati → Attiva** per **StarFinder Root CA**.
  - **Android:** *Impostazioni → Sicurezza / Crittografia e credenziali → Installa certificato → Certificato CA*.
  - **Windows:** apri `StarFinderCA.crt` → *Installa certificato* → **"Colloca tutti i certificati nel seguente archivio → Autorità di certificazione radice attendibili"**.
- Dopo l'installazione, aprendo **`http://starfinder.local/`** la PWA passerà automaticamente a **`https://starfinder.local/`** con GPS e modalità offline attivi senza avvisi rossi.
