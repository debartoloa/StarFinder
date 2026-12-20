# StarFinder — Project Handoff

> **Ultimo aggiornamento:** 2026-12-20  
> **Repository:** `debartoloa/StarFinder` (`origin/main`)  
> **Versione applicativa attuale:** `v0.5.27` (ultimo commit `be2aff3`)

---

## 1. Stato Attuale & Versione

- **Branch principale:** `main` (allineata con `origin/main`)
- **Versione:** `v0.5.27` (centralizzata in `VERSION`, allineata in `pi-server/build_db.py`, `pwa-client/js/app.js`, `pwa-client/index.html`, `pwa-client/sw.js` `starfinder-v0.5.27`, `README.md`, `CHANGELOG.md`)
- **Licenza:** Proprietaria / Solo uso personale non commerciale (`All Rights Reserved`, `Copyright (c) 2026 debartoloa`) in `LICENSE`, con attribuzioni open-source integrali in `THIRD_PARTY_NOTICES.md`.
- **Architettura Hardware & Rete/SSL (Raspberry Pi 2 Model B, kernel `6.18.65+rpt-rpi-v7`, `armv7l`):**
  - **Ottica:** Camera CSI OV5647 (5 MP) — profili DB selezionabili a caldo: `fov30`, `fov60`, `fov77`
  - **IMU:** GY-521 / MPU-6050 su I2C1 (`0x68`)
  - **Motori (opzionale):** modulo esterno **StarDrive** (ESP32-S3 + 2× TMC2209) via USB CDC NDJSON (`115200` baud) — UI nascosta automaticamente (fail-closed) se scollegato, visibile con `?debug=1`
  - **Wi-Fi / Hotspot (`wlan0`) + LAN (`eth0`):**
    - Chiavetta USB attuale: **TP-Link TL-WN725N (`0bda:8179`, RTL8188EUS)** con driver DKMS **`realtek-rtl8188eus/5.3.9~20221105`** (`8188eu`, patchato per Linux 6.18, modalità `* AP` verificata) — **`mt7601u-ap/0.2.0`** mantenuto intatto in DKMS.
    - **`StarFinder-AP`:** rete **aperta** (nessuna password, `192.168.4.1/24`, `autoconnect: yes`, `priority: 100`, slegata da MAC/interfaccia), avvio **sempre** in Hotspot al boot; reti client con `autoconnect: no` / `priority: 0` e watchdog anti-isolamento `30s`.
    - **`eth0`:** sempre indipendente (DHCP, non toccata dagli switch Wi-Fi).
    - **`/etc/sudoers.d/starfinder-wifi`:** corretto e validato su Pi (`pi ALL=(root) NOPASSWD: /usr/bin/nmcli *, /usr/bin/ip addr flush dev *, /usr/bin/ip link set dev * mtu 1500, /usr/bin/systemctl restart starfinder.service, /usr/bin/systemctl restart avahi-daemon`).
- **Script operativi nella root:**
  - `check_version.sh`: confronta versione locale vs GitHub (`origin/main`).
  - `pi_health_check.sh` (`--json`): controllo alimentazione/throttling (`vcgencmd get_throttled`), temp/RAM/disco/uptime, `dmesg` filtrato, `eth0`/`wlan0` (`mode`, `ssid`, `conn`, `driver`, `power_save`) e servizi (`dnsmasq` di sistema disabilitato).
  - `update.sh` / `install.sh`: deploy idempotente con risoluzione sicura `SERVICE_USER` non-root.
- **Skill globale creata:** `C:\Users\Alias\.gemini\config\skills\linux-rpi-pwa-network\SKILL.md`.

---

## 2. Completato nell'Ultima Sessione (`v0.5.18` → `v0.5.27`)

- **Header mobile & usabilità PWA (`v0.5.19`):** sostituito il testo *Osservatore / Tecnico* con icone SVG compatte (**Occhio** / **Chiave inglese**), layout anti-overflow su viewport `360px–430px`.
- **Hotspot `StarFinder-AP` aperto & avvio sempre in AP (`v0.5.20`):** rimossa la password WPA (`starfinder123`) in `install.sh`, `update.sh`, `setup_pi.sh` e `network_manager.py`; disabilitato `autoconnect` sui profili client; aggiunto pulsante rapido **`Torna ad Hotspot (StarFinder-AP)`** anche nel pannello Wi-Fi client.
- **Diagnosi Live & fix costellazione residua (`v0.5.21`–`v0.5.22`):** timeout esplicito `10s` + errore/pulsante `Riprova` nella vista Live, sanificazione URL WebSocket stanti in `http://`, reset completo di allineamento e costellazione residua (`Telescopio`) in `ws_server.py` e `app.js` quando il Plate Solver fallisce (`Too few stars detected`, `stars < 5`).
- **Audit completo Wi-Fi / Avahi (`v0.5.23`):** corretto `enforce_known_wifi_limit()` (non reimposta più `autoconnect=yes`), rilevamento dinamico interfacce/driver, `_ensure_open_ap_profile()`, rimozione `deny-interfaces=wlan0` da Avahi, parsing `nmcli` `UUID,TYPE,NAME`, feedback `loading`/errori nella PWA.
- **Driver DKMS `rtl8188eus` su kernel `6.18.65+rpt-rpi-v7`:** compilato, installato e verificato con 3 patch minime (`ccflags-y`, API timer 6.15–6.16, 4 firme `cfg80211_ops` 6.17–6.18); documentato in `docs/RTL8188EUS_KERNEL_6_18_DKMS.md`. `mt7601u-ap/0.2.0` lasciato intatto.
- **Fix DHCP & transizione `AP → STA` (`v0.5.24`):** timeout `55s` (`nmcli --wait 50`), `_reset_wifi_interface_for_sta()` (`ip addr flush` + `mtu 1500` per `8188eu`), diagnosi esplicita `ip-config-unavailable`; ripulito `WiFi-Sec` sul Pi (`autoconnect=no`, rimosso IP statico residuo) e corretti permessi `chown -R pi:pi /home/pi/StarFinder`.
- **Consolidamento dual-interface & lock anti-race (`v0.5.25`):** `asyncio.Lock` (`HTTP 409` se busy), transizioni pulite `Client A → Client B` e `Client → AP`, sanitizzazione IPv4 client, watchdog anti-isolamento `30s`, riepilogo separato `eth0`/`wlan0` in Setup.
- **Feature gating motori & `?debug=1` (`v0.5.26`):** nascosti dinamicamente (`data-requires-motors`, fail-closed) i 3 pannelli StarDrive quando scollegati; aggiunta modalità `?debug=1` (`sessionStorage.sf_debug_mode`, badge `DEBUG`, `data-debug-only`, helper `shouldShowFeature`).
- **Header con due badge rete separati (`v0.5.27`):** oggetti `lan` e `wifi` indipendenti in `/api/network/status`; due badge compatti `#header-lan-status` e `#header-wifi-status` con debounce di 3 fallimenti consecutivi e click rapido a Setup.
- **Fix `sudoers` (`be2aff3`):** corretto `install.sh` e `update.sh` per risolvere sempre `SERVICE_USER` non-root (mai `root`), applicato e validato sul Pi (`visudo -cf` OK, `sudo -n /usr/bin/nmcli general status` → `EXIT_CODE=0`).
- **Nuovi script & skill:** creati `check_version.sh`, `pi_health_check.sh` (`--json`, filtro falsi positivi `dmesg`, dettagli `mode`/`ssid`/`conn`, `dnsmasq` pulito) e la skill globale `linux-rpi-pwa-network`.

---

## 3. Problemi Noti / Attenzioni Operative

- **`WiFi-Sec` lato router:** anche con `rtl8xxxu`, `WiFi-Sec` (`62:E5:42:02:3A:C7`, ch. 5) non risponde al DHCPv4 (`ip-config-unavailable` / ARP `INCOMPLETE`). Verificare con un altro hotspot (es. smartphone) e controllare client isolation / filtro MAC su `WiFi-Sec`.
- **Alimentazione Pi 2:** `vcgencmd get_throttled` aveva registrato `0x50000` (under-voltage/throttling storico); monitorare con `~/StarFinder/pi_health_check.sh`.
- **Allineamento Pi:** eseguire `~/StarFinder/update.sh` per portare il Pi da `v0.5.24` a `v0.5.27` (il fix `sudoers` è già stato applicato live sul Pi).
- **Versioning:** restare in `v0.x.x` fino a test notturno completo prima di promuovere a `v1.0.0`.

---

## 4. Prossimi Passi Prioritari

1. Eseguire `~/StarFinder/update.sh` sul Raspberry Pi per allineare a **`v0.5.27`** e ricaricare la PWA (`starfinder-v0.5.27`), quindi verificare i due badge header (`LAN` / `Wi-Fi`), assenza controlli StarDrive di default e comparsa con `?debug=1`.
2. Testare da **Setup** il collegamento Wi-Fi client verso un **hotspot smartphone** (conferma `AP → Client` con `8188eu`, `55s` DHCP, `mtu 1500` e ritorno con `Torna ad Hotspot (StarFinder-AP)`).
3. Eseguire `~/StarFinder/pi_health_check.sh` per confermare stato alimentazione, `dmesg` pulito e `dnsmasq` disabilitato; valutare se aggiornare i mockup/screenshot in `docs/manual/` con le nuove icone header e `StarFinder-AP` aperto.
4. Eseguire test notturno sul campo (e verifica modulo **StarDrive** se collegato) prima di promuovere a `v1.0.0`.
