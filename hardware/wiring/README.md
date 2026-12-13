# Distinta Base (BOM) & Schema Collegamenti — StarFinder

Documentazione hardware per l'unità ottica **StarFinder** basata su Raspberry Pi 2 Model B.

---

## 1. Distinta Base (BOM)

| Componente | Modello / Specifica | Funzione | Note |
| :--- | :--- | :--- | :--- |
| **Single Board Computer** | **Raspberry Pi 2 Model B** (1 GB RAM, ARMv7 900 MHz) | Elaborazione acquisizione frame, plate solving offline, server HTTP/WS | Alimentazione 5V / 2A via Micro-USB (power bank) |
| **Sensore Ottico (Camera)** | **Waveshare RPi Camera (F) OV5647 5MP NoIR** | Cattura campo stellare | Lente M12 4mm F2.0, **FOV ~60° / 67°**, sensibile IR |
| **Cavo Camera** | Flat Cable CSI-2 15-pin (15 cm) | Collegamento camera → Pi 2 | Lato contatti blu verso la porta Ethernet sul Pi 2 |
| **Sensore Inerziale (IMU)** | **MPU6050 (modulo GY-521)** | Giroscopio + Accelerometro 6-DOF I2C | Opzionale in `v0.1.0`; integrato per dead-reckoning fluido in `v0.2.0` |
| **Adattatore Wi-Fi** | **TP-Link TL-WN725N** (Nano USB Wi-Fi) | Creazione Hotspot locale `StarFinder-AP` (`192.168.4.1`) | Chipset Realtek RTL8188EUS, supportato nativamente |
| **Storage** | MicroSD Class 10 / A1 ≥ 16 GB | Raspberry Pi OS Lite (Bookworm 32-bit) | |
| **Alimentazione** | Power Bank 5V ≥ 2.1A + cavo Micro-USB corto | Alimentazione sul campo | |

---

## 2. Schema Collegamenti GPIO (Raspberry Pi 2 ↔ MPU6050 GY-521)

### Pinout di riferimento — Raspberry Pi 2 Model B (Header 40-pin & Connettori)

![Pinout Raspberry Pi 2 Model B (Schema Originale SVG)](./img/raspberry-pi-2-model-b-pinout.svg)

Il modulo **MPU6050 (GY-521)** comunica tramite bus **I2C1** a 3.3V:

```text
  Raspberry Pi 2 (Header 40-pin)               MPU6050 (GY-521)
  ──────────────────────────────               ────────────────
  Pin 01  [3.3V]       ──────────────────────► VCC
  Pin 03  [GPIO 2/SDA] ──────────────────────► SDA
  Pin 05  [GPIO 3/SCL] ──────────────────────► SCL
  Pin 06  [GND]        ──────────────────────► GND
  (Opzionale) Pin 09/14 [GND] ───────────────► AD0 (indirizzo I2C 0x68)
```

> [!IMPORTANT]
> Alimenta il modulo GY-521 a **3.3V (Pin 1)** se il regolatore onboard ha dropout basso, oppure verifica i livelli logici SDA/SCL a 3.3V (mai collegare 5V direttamente ai pin GPIO del Raspberry Pi).

---

## 3. Collegamento Camera CSI (OV5647)

1. Spegni il Raspberry Pi prima di collegare o scollegare il cavo flat.
2. Solleva delicatamente la linguetta nera del connettore **CAMERA (CSI)** situato tra la porta HDMI e il jack audio.
3. Inserisci il cavo flat con i **contatti metallici rivolti verso la porta HDMI** (il rinforzo blu rivolto verso la porta Ethernet).
4. Premi la linguetta verso il basso fino al bloccaggio.

---

## 4. Verifica I2C e Camera su Raspberry Pi OS Bookworm

```bash
# Verifica rilevamento MPU6050 su bus I2C (atteso indirizzo 0x68)
sudo apt-get install -y i2c-tools
sudo raspi-config nonint do_i2c 0
i2cdetect -y 1

# Verifica rilevamento camera OV5647
rpicam-hello --list-cameras
```

---

## 5. Collegamento UART Meade LX200 (Raspberry Pi 2 ↔ DobsonPilot)

Per l'autoguida asincrona tramite protocollo **Meade LX200** (`9600` o `115200` baud, `8N1`, livelli logici **3.3V**):

```text
  Raspberry Pi 2 (Header 40-pin)               DobsonPilot / Controller LX200
  ──────────────────────────────               ──────────────────────────────
  Pin 08  [GPIO 14 / UART0 TXD] ─────────────► RX (3.3V)
  Pin 10  [GPIO 15 / UART0 RXD] ◄───────────── TX (3.3V)
  Pin 06  [GND]                 ────────────── GND
```

> [!WARNING]
> I pin UART del Raspberry Pi 2 lavorano esclusivamente a **3.3V**. Se il dispositivo esterno usa livelli RS-232 o TTL 5V, interponi un traslatore di livello (es. MAX3232 o level shifter 3.3V↔5V) oppure usa un adattatore USB-Seriale (`/dev/ttyUSB0`) configurabile via `STARFINDER_UART_PORT`.

### Disabilitazione Console Seriale (`serial-getty`)

Lo script `install.sh` disabilita automaticamente la console di login Linux su `/dev/serial0` (`serial-getty@ttyAMA0.service` e `serial-getty@serial0.service`) in modo che nessun log di boot venga inviato al controller del telescopio. Verifica manuale:

```bash
ls -l /dev/serial0
systemctl status serial-getty@ttyAMA0.service
```
