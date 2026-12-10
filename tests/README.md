# Suite di Test Diagnostici CLI — StarFinder

Raccolta di test rapidi da eseguire via terminale SSH direttamente sul Raspberry Pi 2 per verificare rete/PWA, sensore MPU-6050, orientamento meccanico e camera CSI OV5647.

---

## Nota Importante per i Test Hardware

I test hardware (**camera** e **MPU-6050** in uso esclusivo) vanno eseguiti con `starfinder.service` **fermo** per evitare conflitti sulla camera CSI:

```bash
sudo systemctl stop starfinder
```

Al termine dei test hardware, riavvia il servizio:

```bash
sudo systemctl start starfinder
```

*(Solo `test_pwa_connection.py` richiede invece che `starfinder.service` sia attivo).*

---

## 1. Runner Completo (`run_all.sh`)

Esegue automaticamente in sequenza `test_pwa_connection.py`, `test_mpu6050.py` e `test_camera.py` stampando il riepilogo `[PASS / FAIL / SKIP]`:

```bash
chmod +x ~/StarFinder/tests/run_all.sh
~/StarFinder/tests/run_all.sh
```

Per includere anche il test interattivo di orientamento fisico della schedina MPU-6050:

```bash
~/StarFinder/tests/run_all.sh --interactive
```

Per eseguire la **verifica fisica dettagliata sui singoli assi (Altitudine ≥ 45°, Azimut ≥ 90° e deriva a fermo)** sul telescopio Dobson (gestisce automaticamente arresto e riavvio di `starfinder.service`):

```bash
~/StarFinder/tests/run_all.sh --axes
```

---

## 2. Singoli Test Diagnostici

### Connessione PWA (Porte 80/443 & WebSocket `ws://` / `wss://`)
```bash
~/StarFinder/pi-server/venv/bin/python ~/StarFinder/tests/test_pwa_connection.py
```

### Sensore Inerziale MPU-6050 (`0x68` su `/dev/i2c-1`)
```bash
~/StarFinder/pi-server/venv/bin/python ~/StarFinder/tests/test_mpu6050.py
```

### Orientamento Meccanico MPU-6050 (Guidato in 3 Passaggi)
Verifica che alzo del telescopio (`+Alt`) e rotazione oraria (`+Az`) corrispondano al montaggio fisico della schedina:
```bash
sudo systemctl stop starfinder
~/StarFinder/pi-server/venv/bin/python ~/StarFinder/tests/test_mpu_orientation.py
```

### Verifica Fisica Singoli Assi MPU-6050 su Dobson (`test_imu_axes.py`)
Test interattivo a step reali:
1. Pre-check stabilità, rumore e bias giroscopico (2s a fermo).
2. Movimento verticale **Altitudine ≥ 45°** con diagnosi automatica di inversione di segno o scambio Pitch/Roll.
3. Rotazione orizzontale **Azimut ≥ 90° (1/4 di giro orario)** a ~50 Hz con verifica segno, scala `FS_SEL` e deriva a fermo (`< 0.5 °/s`):
```bash
~/StarFinder/tests/run_all.sh --axes
# oppure direttamente:
~/StarFinder/pi-server/venv/bin/python ~/StarFinder/tests/test_imu_axes.py --stop-service
```

### Scatto Foto Reale Camera CSI OV5647
Salva un'immagine JPEG in `tests/output/test_capture_YYYYMMDD_HHMMSS.jpg` e verifica dimensione, risoluzione e luminosità:
```bash
sudo systemctl stop starfinder
~/StarFinder/pi-server/venv/bin/python ~/StarFinder/tests/test_camera.py
```

### Streaming Live Camera OV5647 (MJPEG su Porta `8888`)
Avvia un flusso video live neutro (stessa risoluzione e frame rate di StarFinder, senza filtri né mirini) per controllare inquadratura e fuoco da browser:
```bash
sudo systemctl stop starfinder
~/StarFinder/pi-server/venv/bin/python ~/StarFinder/tests/test_camera_live.py
```
Poi apri dal browser `http://192.168.8.90:8888/`, `http://192.168.4.1:8888/` oppure `http://starfinder.local:8888/`.
