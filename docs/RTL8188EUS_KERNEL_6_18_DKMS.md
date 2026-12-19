# Driver DKMS `rtl8188eus` (TP-Link TL-WN725N) su Kernel Linux 6.18 (`armv7l`)

> **Data intervento:** 2026-12-19  
> **Dispositivo:** Raspberry Pi 2 Model B (`armv7l`, hostname `starfinder`)  
> **Kernel:** `6.18.65+rpt-rpi-v7 #1 SMP Raspbian 1:6.18.65-1+rpt1 (2026-11-27)`  
> **Adattatore USB Wi-Fi:** TP-Link TL-WN725N — `ID 0bda:8179 Realtek Semiconductor Corp. RTL8188EUS 802.11n Wireless Network Adapter`  
> **Modulo DKMS installato:** `realtek-rtl8188eus/5.3.9~20221105` (`8188eu.ko.xz`)  
> **Coesistenza:** `mt7601u-ap/0.2.0` lasciato **intatto** e regolarmente installato in DKMS.

---

## 1. Problema Iniziale

Il driver mainline del kernel (`rtl8xxxu`, `bus-info: 1-1.4:1.0`) riconosce la chiavetta `0bda:8179` ma espone **solo** due modalità wireless:

```text
Supported interface modes:
	 * managed
	 * monitor
```

Mancando la modalità **`* AP`**, NetworkManager non può attivare l'hotspot aperto **`StarFinder-AP`** (`192.168.4.1`).

---

## 2. Prerequisiti Verificati

Tutti gli strumenti necessari erano già presenti sul sistema (verificando anche `/usr/sbin` nel `PATH`):

- `/usr/bin/git`, `/usr/bin/make`, `/usr/bin/gcc`, `/usr/bin/bc`
- `/usr/sbin/dkms`, `/usr/sbin/ethtool`, `/usr/sbin/iw`
- Header del kernel corrispondenti:
  ```text
  /lib/modules/6.18.65+rpt-rpi-v7/build -> ../../../src/linux-headers-6.18.65+rpt-rpi-v7
  ```
- Stato DKMS preesistente (non modificato):
  ```text
  mt7601u-ap/0.2.0, 6.18.65+rpt-rpi-v7, armv7l: installed (Original modules exist)
  ```

---

## 3. Sorgente e Configurazione DKMS

- **Repository:** `https://github.com/aircrack-ng/rtl8188eus.git` (clone `--depth 1`, commit `af3bf00`)
- **Metadati `dkms.conf`:**
  ```ini
  PACKAGE_NAME="realtek-rtl8188eus"
  PACKAGE_VERSION="5.3.9~20221105"
  BUILT_MODULE_NAME[0]=8188eu
  DEST_MODULE_LOCATION[0]="/updates"
  MAKE="'make' -j$PROCS_NUM KVER=${kernelver} KSRC=/lib/modules/${kernelver}/build"
  AUTOINSTALL="yes"
  ```
- **Percorso sorgente DKMS:** `/usr/src/realtek-rtl8188eus-5.3.9~20221105`

---

## 4. Patch Minime Applicate per Linux 6.18

La compilazione out-of-the-box di `aircrack-ng/rtl8188eus` su kernel `6.18.65+rpt-rpi-v7` fallisce in tre punti distinti dovuti ai cambiamenti API di Linux `6.15–6.18`. Di seguito errori esatti e fix applicati.

### Patch 1 — `Makefile`: piattaforma ARMv7 e rimozione `EXTRA_CFLAGS` (kbuild 6.15+)

- **Errore riscontrato (`make.log`):**
  ```text
  core/rtw_io.c:47:10: fatal error: drv_types.h: No such file or directory
  ```
- **Causa:** kbuild 6.15+ ignora/rimuove `EXTRA_CFLAGS` in favore di `ccflags-y`, perdendo tutti gli include path `-I$(src)/include`.
- **Fix applicato:**
  ```bash
  sed -i 's/^CONFIG_PLATFORM_I386_PC = y/CONFIG_PLATFORM_I386_PC = n/' Makefile
  sed -i 's/^CONFIG_PLATFORM_ARM_RPI = n/CONFIG_PLATFORM_ARM_RPI = y/' Makefile
  sed -i 's/\bEXTRA_CFLAGS\b/ccflags-y/g' Makefile
  ```

### Patch 2 — `include/osdep_service_linux.h`: API timer rimosse in Linux 6.15–6.16

- **Errori riscontrati (`make.log`):**
  ```text
  include/osdep_service_linux.h:359:26: error: implicit declaration of function ‘from_timer’
  include/osdep_service_linux.h:388:23: error: implicit declaration of function ‘del_timer_sync’
  ```
- **Causa:** `del_timer_sync()` è stato sostituito da `timer_delete_sync()` (Linux 6.15) e `from_timer()` da `timer_container_of()` (Linux 6.16).
- **Fix applicato:**
  ```bash
  sed -i 's/\bfrom_timer(/timer_container_of(/g; s/\bdel_timer_sync(/timer_delete_sync(/g' include/osdep_service_linux.h
  ```
  Righe risultanti:
  ```c
  359:	_timer *ptimer = timer_container_of(ptimer, in_timer, timer);
  388:	*bcancelled = timer_delete_sync(&ptimer->timer) == 1 ? 1 : 0;
  ```

### Patch 3 — `os_dep/linux/ioctl_cfg80211.c`: 4 firme `cfg80211_ops` (Linux 6.17–6.18)

- **Errori riscontrati (`make.log`, `-Wincompatible-pointer-types`):**
  - riga `9401` `.set_wiphy_params` — atteso `int (*)(struct wiphy *, int, u32)`
  - riga `9406` `.set_tx_power` — atteso `int (*)(struct wiphy *, struct wireless_dev *, int, enum nl80211_tx_power_setting, int)`
  - riga `9407` `.get_tx_power` — atteso `int (*)(struct wiphy *, struct wireless_dev *, int, unsigned int, int *)`
  - riga `9460` `.set_monitor_channel` — atteso `int (*)(struct wiphy *, struct net_device *, struct cfg80211_chan_def *)`
- **Fix applicato (solo firme funzione):**

| Funzione | Riga | Prima | Dopo (Linux 6.18) |
|---|---:|---|---|
| `cfg80211_rtw_set_wiphy_params` | `3116` | `(struct wiphy *wiphy, u32 changed)` | `(struct wiphy *wiphy, int radio_idx, u32 changed)` |
| `cfg80211_rtw_set_txpower` | `3957` | `(wiphy, wdev, type, mbm)` | `(wiphy, wdev, int radio_idx, type, mbm)` |
| `cfg80211_rtw_get_txpower` | `4017` | `(wiphy, wdev, int *dbm)` | `(wiphy, wdev, int radio_idx, unsigned int link_id, int *dbm)` |
| `cfg80211_rtw_set_monitor_channel` | `5661` | `(wiphy, chandef)` | `(wiphy, struct net_device *dev, chandef)` |

> **Nota:** tutti gli altri warning nel log sono `-Wmissing-prototypes` o `-Wno-sometimes-uninitialized` non bloccanti. La compilazione completa su Raspberry Pi 2 (`-j4`) richiede circa **9–10 minuti**.

---

## 5. Build, Installazione e Blacklist di `rtl8xxxu`

```bash
sudo dkms add -m realtek-rtl8188eus -v "5.3.9~20221105"
sudo dkms build -m realtek-rtl8188eus -v "5.3.9~20221105"
sudo dkms install -m realtek-rtl8188eus -v "5.3.9~20221105"

# Blacklist SOLO del driver mainline rtl8xxxu (non tocca mt7601u)
echo "blacklist rtl8xxxu" | sudo tee /etc/modprobe.d/blacklist-rtl8xxxu.conf

# Passaggio a caldo da rtl8xxxu a 8188eu (sicuro con SSH attivo su eth0)
sudo modprobe -r rtl8xxxu
sudo modprobe 8188eu
```

Percorso del modulo installato:
```text
/lib/modules/6.18.65+rpt-rpi-v7/updates/dkms/8188eu.ko.xz
```

---

## 6. Verifiche Eseguite sul Raspberry Pi

- **`dkms status`:**
  ```text
  mt7601u-ap/0.2.0, 6.18.65+rpt-rpi-v7, armv7l: installed (Original modules exist)
  realtek-rtl8188eus/5.3.9~20221105, 6.18.65+rpt-rpi-v7, armv7l: installed
  ```
- **`ethtool -i wlan0`:**
  ```text
  driver: 8188eu
  version: 6.18.65+rpt-rpi-v7
  bus-info: 1-1.4:1.0
  ```
- **`iw list | grep -A 10 "Supported interface modes"`:**
  ```text
  Supported interface modes:
  	 * IBSS
  	 * managed
  	 * AP
  	 * monitor
  	 * P2P-client
  	 * P2P-GO
  ```
- **Attivazione `StarFinder-AP` (`sudo nmcli connection up StarFinder-AP`):**
  ```text
  Connection successfully activated (D-Bus active path: /org/freedesktop/NetworkManager/ActiveConnection/11)
  DEVICE         TYPE      STATE                   CONNECTION
  wlan0          wifi      connected               StarFinder-AP
  eth0           ethernet  connected               netplan-eth0
  lo             loopback  connected (externally)  lo
  p2p-dev-wlan0  wifi-p2p  disconnected            --
  ```

---

## 7. Procedura di Rollback

Per rimuovere completamente `realtek-rtl8188eus` e riattivare `rtl8xxxu` (lasciando intatto `mt7601u-ap/0.2.0`):

```bash
sudo modprobe -r 8188eu 2>/dev/null || true
sudo dkms remove -m realtek-rtl8188eus -v "5.3.9~20221105" --all
sudo rm -rf "/usr/src/realtek-rtl8188eus-5.3.9~20221105" /tmp/rtl8188eus
sudo rm -f /etc/modprobe.d/blacklist-rtl8xxxu.conf
sudo modprobe rtl8xxxu

# Verifica post-rollback
dkms status
ethtool -i wlan0
```
