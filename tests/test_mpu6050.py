#!/usr/bin/env python3
"""
StarFinder CLI Test — Sensore Inerziale MPU-6050 su I2C1 (/dev/i2c-1, 0x68).

Risveglia l'MPU-6050 (PWR_MGMT_1 = 0x00), legge 5 campioni ogni 0.2s,
stampa valori grezzi e in g / deg/s, calcola pitch/roll e verifica che il sensore
non restituisca zeri o valori bloccati.

Codici di uscita:
    0 = PASS
    1 = FAIL
    2 = SKIP (es. eseguito su PC senza /dev/i2c-1)
"""

from __future__ import annotations

import _venv_bootstrap  # noqa: F401
import argparse
import math
import os
import time
from pathlib import Path

REG_PWR_MGMT_1 = 0x6B
REG_ACCEL_XOUT_H = 0x3B
REG_WHO_AM_I = 0x75
ACCEL_SCALE_2G = 16384.0
GYRO_SCALE_250DPS = 131.0


def _s16(hi: int, lo: int) -> int:
    val = (hi << 8) | lo
    return val - 65536 if val >= 32768 else val


def _open_smbus(bus_num: int):
    try:
        from smbus2 import SMBus  # type: ignore

        return SMBus(bus_num), "smbus2"
    except ImportError:
        try:
            from smbus import SMBus  # type: ignore

            return SMBus(bus_num), "smbus"
        except ImportError as exc:
            raise RuntimeError("Nessuna libreria smbus2 o smbus installata nel Python corrente.") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description="Test diagnostico MPU-6050 su I2C1 (0x68).")
    parser.add_argument("--bus", type=int, default=1, help="Numero bus I2C (default: 1 -> /dev/i2c-1)")
    parser.add_argument("--address", type=lambda x: int(x, 0), default=0x68, help="Indirizzo I2C (default: 0x68)")
    parser.add_argument("--samples", type=int, default=5, help="Numero campioni (default: 5)")
    parser.add_argument("--interval", type=float, default=0.2, help="Intervallo tra campioni in secondi (default: 0.2)")
    args = parser.parse_args()

    print("=== StarFinder CLI Test: Sensore Inerziale MPU-6050 (I2C) ===")
    dev_path = Path(f"/dev/i2c-{args.bus}")
    if os.name != "posix" or not dev_path.exists():
        print(f"[SKIP] Dispositivo {dev_path} non presente su questo sistema (eseguire sul Raspberry Pi).")
        return 2

    if not os.access(dev_path, os.R_OK | os.W_OK):
        print(f"[FAIL] Permessi insufficienti su {dev_path}. Aggiungi l'utente al gruppo i2c: sudo usermod -aG i2c $USER")
        return 1

    try:
        bus, lib_name = _open_smbus(args.bus)
    except Exception as exc:
        print(f"[FAIL] Impossibile aprire {dev_path}: {exc}")
        return 1

    raw_samples = []
    try:
        bus.write_byte_data(args.address, REG_PWR_MGMT_1, 0x00)
        time.sleep(0.05)
        who = bus.read_byte_data(args.address, REG_WHO_AM_I)
        print(f"[OK]   MPU-6050 rilevato su {dev_path} @ 0x{args.address:02X} (WHO_AM_I=0x{who:02X}, lib={lib_name})")
        print(
            f"{'#':>2} {'Raw(X,Y,Z)':<22} {'Accel[g](X,Y,Z)':<26} "
            f"{'Gyro[°/s](X,Y,Z)':<26} {'Pitch':>7} {'Roll':>7} {'|a|':>6}"
        )
        print("-" * 102)

        for i in range(1, args.samples + 1):
            data = bus.read_i2c_block_data(args.address, REG_ACCEL_XOUT_H, 14)
            rx, ry, rz = _s16(data[0], data[1]), _s16(data[2], data[3]), _s16(data[4], data[5])
            gx_r, gy_r, gz_r = _s16(data[8], data[9]), _s16(data[10], data[11]), _s16(data[12], data[13])
            raw_samples.append((rx, ry, rz, gx_r, gy_r, gz_r))

            ax, ay, az = rx / ACCEL_SCALE_2G, ry / ACCEL_SCALE_2G, rz / ACCEL_SCALE_2G
            gx, gy, gz = gx_r / GYRO_SCALE_250DPS, gy_r / GYRO_SCALE_250DPS, gz_r / GYRO_SCALE_250DPS
            pitch = math.degrees(math.atan2(ax, math.hypot(ay, az)))
            roll = math.degrees(math.atan2(ay, az))
            norm = math.sqrt(ax * ax + ay * ay + az * az)

            print(
                f"{i:>2} ({rx:>6},{ry:>6},{rz:>6})  "
                f"({ax:+6.3f},{ay:+6.3f},{az:+6.3f})   "
                f"({gx:+6.2f},{gy:+6.2f},{gz:+6.2f})   "
                f"{pitch:+6.2f}° {roll:+6.2f}° {norm:5.3f}g"
            )
            if i < args.samples:
                time.sleep(args.interval)
    except Exception as exc:
        print(f"[FAIL] Errore lettura I2C su 0x{args.address:02X}: {exc}")
        return 1
    finally:
        try:
            bus.close()
        except Exception:
            pass

    all_zero = all(all(v == 0 for v in s) for s in raw_samples)
    frozen = len(set(raw_samples)) <= 1 and len(raw_samples) > 1
    if all_zero:
        print("[FAIL] Tutti i campioni letti sono 0 (sensore non inizializzato o in sleep).")
        return 1
    if frozen:
        print("[FAIL] I campioni sono identici/bloccati su tutte le letture.")
        return 1

    print("[OK]   MPU-6050 operativo: accelerometro e giroscopio rispondono con dati validi.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
