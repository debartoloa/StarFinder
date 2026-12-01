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

## 3. Installazione Rapida One-Line (`install.sh`)

Accedi via SSH al Raspberry Pi ed esegui un singolo comando:

```bash
curl -sSL https://raw.githubusercontent.com/debartoloa/StarFinder/main/install.sh | bash
```

Lo script installa le dipendenze OS (Bookworm / Trixie 32-bit), abilita I2C, clona o aggiorna `~/StarFinder`, prepara il virtualenv Python (`--system-site-packages`), genera il database stellare FOV 60° e avvia subito il servizio `systemd` (`starfinder.service`), stampando l'indirizzo `http://<IP>:8080`.

### Configurazione Opzionale Hotspot (`setup_pi.sh`)

Se desideri configurare anche l'hotspot Wi-Fi dedicato `StarFinder-AP` (`192.168.4.1`) per operare senza router sul campo:

```bash
cd ~/StarFinder/pi-server
chmod +x setup_pi.sh
sudo ./setup_pi.sh
```

Lo script esegue automaticamente:
1. Aggiornamento pacchetti e installazione dipendenze di sistema (`python3-picamera2`, `python3-numpy`, `python3-scipy`, `python3-aiohttp`, `hostapd`, `dnsmasq`).
2. Abilitazione dell'overlay camera `dtoverlay=ov5647` in `/boot/firmware/config.txt`.
3. Generazione del database stellare offline `data/starfinder_fov60_m6.npz` tarato su **FOV 60°** (magnitudine limite `6.0`).
4. Configurazione dell'hotspot Wi-Fi **`StarFinder-AP`** con IP statico **`192.168.4.1`**.
5. Creazione e attivazione del servizio `systemd` **`starfinder.service`** (avvio automatico al boot con limite RAM `450M` per proteggere il Pi 2 da OOM).

---

## 4. Verifica e Manutenzione del Servizio

```bash
# Stato del servizio
sudo systemctl status starfinder

# Log in tempo reale
journalctl -u starfinder -f

# Riavvio manuale
sudo systemctl restart starfinder
```

---

## 5. Utilizzo sul Campo

1. Alimenta il Raspberry Pi 2 con un power bank (5V / 2A).
2. Attendi ~30–40 secondi per il boot e l'avvio dell'hotspot **`StarFinder-AP`**.
3. Connetti lo smartphone alla rete Wi-Fi **`StarFinder-AP`**.
4. Apri il browser su **`http://192.168.4.1:8080`** e seleziona **Aggiungi alla schermata Home** per installare la PWA offline.
