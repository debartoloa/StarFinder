#!/usr/bin/env python3
"""
StarFinder CLI Test (Interattivo) — Verifica orientamento meccanico MPU-6050 sul telescopio.

Usa la stessa logica di `pi-server/imu_mpu6050.py` (usata da `ws_server.py`) per
verificare in 3 passaggi guidati che gli assi della schedina MPU-6050 corrispondano
fisicamente ai movimenti del telescopio:
  1. Posizione di riferimento (2s fermo, norma ~1.0g, offset iniziale).
  2. Asse Altitudine (inclina il tubo verso l'alto 15°-30° entro 5s -> ΔAlt > +10°).
  3. Asse Azimut (ruota il telescopio a destra / senso orario per 3s -> ΔAz > +10°).

Codici di uscita:
    0 = PASS
    1 = FAIL
    2 = SKIP (nessun MPU-6050 su /dev/i2c-1 0x68)
"""

from __future__ import annotations

import _venv_bootstrap  # noqa: F401
import argparse
import math
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "pi-server"))

from imu_mpu6050 import MPU6050Reader  # noqa: E402


def _prompt_continue(msg: str, non_interactive: bool) -> None:
    if non_interactive:
        print(msg)
        return
    try:
        input(f"{msg} [Premi INVIO per iniziare] ")
    except EOFError:
        pass


def _wrapped_delta_deg(current: float, base: float) -> float:
    return ((current - base + 540.0) % 360.0) - 180.0


def main() -> int:
    parser = argparse.ArgumentParser(description="Test guidato orientamento meccanico MPU-6050.")
    parser.add_argument("--bus", type=int, default=1, help="Bus I2C (default: 1)")
    parser.add_argument("--address", type=lambda x: int(x, 0), default=0x68, help="Indirizzo I2C (default: 0x68)")
    parser.add_argument("--non-interactive", action="store_true", help="Esegue i timer senza attendere INVIO")
    args = parser.parse_args()

    print("=== StarFinder CLI Test: Orientamento Meccanico MPU-6050 ===")
    dev_path = Path(f"/dev/i2c-{args.bus}")
    if os.name != "posix" or not dev_path.exists():
        print(f"[SKIP] {dev_path} non presente su questo sistema.")
        return 2

    imu = MPU6050Reader(bus=args.bus, address=args.address, poll_hz=25.0)
    if not imu.start():
        print(f"[SKIP] MPU-6050 non rilevato su {dev_path} @ 0x{args.address:02X}: {imu.last_error}")
        return 2

    try:
        # Step 1: Posizione di riferimento (2s)
        _prompt_continue(
            "\n[Step 1/3] Posiziona il telescopio fermo (possibilmente vicino all'orizzontale).",
            args.non_interactive,
        )
        print("Campionamento posizione di riferimento per 2 secondi...")
        pitches, rolls, norms = [], [], []
        t_end = time.monotonic() + 2.0
        while time.monotonic() < t_end:
            ax, ay, az, _, _, _ = imu._read_raw_burst()
            norms.append(math.sqrt(ax * ax + ay * ay + az * az))
            s = imu.get_sample()
            pitches.append(s["pitch_deg"])
            rolls.append(s["roll_deg"])
            time.sleep(0.05)

        base_pitch = sum(pitches) / len(pitches)
        base_roll = sum(rolls) / len(rolls)
        avg_norm = sum(norms) / len(norms)
        norm_ok = 0.85 <= avg_norm <= 1.15
        print(
            f"[{'OK' if norm_ok else 'FAIL'}] Riferimento acquisito: "
            f"Pitch(Alt)={base_pitch:+.2f}° | Roll={base_roll:+.2f}° | |a|={avg_norm:.3f}g"
        )
        if not norm_ok:
            print("       Attenzione: norma accelerometro lontana da 1.0g (sensore mosso o scala errata).")

        # Step 2: Verifica asse Altitudine (5s)
        _prompt_continue(
            "\n[Step 2/3] Ora inclina il tubo verso l'ALTO (verso il cielo) di circa 15°-30° entro 5 secondi.",
            args.non_interactive,
        )
        print("Misurazione variazione Altitudine in corso (5s)...")
        max_pos_dalt = 0.0
        max_neg_dalt = 0.0
        max_abs_droll = 0.0
        t_end = time.monotonic() + 5.0
        while time.monotonic() < t_end:
            s = imu.get_sample()
            d_alt = s["pitch_deg"] - base_pitch
            d_roll = s["roll_deg"] - base_roll
            if d_alt > max_pos_dalt:
                max_pos_dalt = d_alt
            if d_alt < max_neg_dalt:
                max_neg_dalt = d_alt
            if abs(d_roll) > max_abs_droll:
                max_abs_droll = abs(d_roll)
            print(f"\r  ΔAlt attuale: {d_alt:+6.2f}°  | ΔRoll: {d_roll:+6.2f}°   ", end="", flush=True)
            time.sleep(0.08)
        print()

        alt_ok = False
        if max_pos_dalt > 10.0:
            alt_ok = True
            print(f"[PASS] Asse Altitudine corretto (ΔAlt picco = {max_pos_dalt:+.2f}° > +10°).")
        elif max_neg_dalt < -10.0:
            print(f"[FAIL - ASSE INVERTITO] L'Altitudine è diminuita (ΔAlt = {max_neg_dalt:+.2f}° < -10°).")
            print("       Soluzione: ruota fisicamente la schedina MPU-6050 di 180° sul piano orizzontale (o inverti il segno).")
        else:
            print(f"[FAIL - ASSE ORTOGONALE] Nessuna variazione utile su Altitudine (picco {max_pos_dalt:+.2f}°, ΔRoll max {max_abs_droll:.2f}°).")
            print("       Soluzione: la schedina è montata di traverso; ruotala fisicamente di 90°.")

        # Step 3: Verifica asse Azimut (5s con proiezione gravità + integrali assi grezzi)
        base_yaw = imu.get_sample()["yaw_deg"]
        _prompt_continue(
            "\n[Step 3/3] Ruota ora il telescopio verso DESTRA (senso orario) per 5 secondi.",
            args.non_interactive,
        )
        print("Misurazione variazione Azimut (proiezione gravità) in corso (5s)...")
        peak_pos_daz = 0.0
        peak_neg_daz = 0.0
        int_gx = 0.0
        int_gy = 0.0
        int_gz = 0.0
        t_prev = time.monotonic()
        t_end = t_prev + 5.0
        while time.monotonic() < t_end:
            _, _, _, gx, gy, gz = imu._read_raw_burst()
            now = time.monotonic()
            dt = max(0.001, min(0.2, now - t_prev))
            t_prev = now
            int_gx += (gx - imu._gx_bias) * dt
            int_gy += (gy - imu._gy_bias) * dt
            int_gz += (gz - imu._gz_bias) * dt

            s = imu.get_sample()
            d_az = _wrapped_delta_deg(s["yaw_deg"], base_yaw)
            if d_az > peak_pos_daz:
                peak_pos_daz = d_az
            if d_az < peak_neg_daz:
                peak_neg_daz = d_az
            print(f"\r  ΔAz attuale (proiezione g): {d_az:+6.2f}°   ", end="", flush=True)
            time.sleep(0.05)
        print()
        print(
            f"     Integrali assi grezzi (5s): ∫gx={int_gx:+.1f}° | ∫gy={int_gy:+.1f}° | ∫gz={int_gz:+.1f}°"
        )

        az_ok = False
        if peak_pos_daz > 10.0:
            az_ok = True
            print(f"[PASS] Asse Azimut corretto (ΔAz picco = {peak_pos_daz:+.2f}° > +10°).")
        elif peak_neg_daz < -10.0:
            print(f"[FAIL - ASSE Z INVERTITO] Azimut ruotato in senso opposto (ΔAz = {peak_neg_daz:+.2f}° < -10°).")
            print("       Soluzione: imposta yaw_sign=-1 in pi-server/data/imu_mount.json.")
        else:
            print(f"[FAIL] Rotazione Azimut insufficiente (picco {peak_pos_daz:+.2f}° < 10°).")

        print("\n=== Riepilogo Orientamento MPU-6050 ===")
        if norm_ok and alt_ok and az_ok:
            print("[PASS] Orientamento meccanico MPU-6050 verificato e coerente con StarFinder!")
            return 0
        print("[FAIL] Orientamento da correggere secondo le indicazioni sopra.")
        return 1
    finally:
        imu.stop()


if __name__ == "__main__":
    raise SystemExit(main())
