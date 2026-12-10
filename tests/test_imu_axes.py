#!/usr/bin/env python3
"""
StarFinder CLI Test (Interattivo) — Verifica fisica sui singoli assi MPU-6050 (Dobson).

Controlla sul telescopio montato:
  0. Pre-check I2C (0x68), conflitto `starfinder.service`, bias e rumore a fermo (2s).
  1. Test 1 — Movimento Verticale (Altitudine >= 45°):
     - Rileva l'asse fisico accelerometro dominante.
     - Verifica se `alt` aumenta di >= 45°, segnala inversione di segno o scambio Pitch/Roll.
  2. Test 2 — Rotazione Orizzontale (Azimut >= 90°, 1/4 di giro orario):
     - Integra la velocità angolare lungo l'asse di gravità a ~50 Hz.
     - Confronta con la variazione di Azimut di `pi-server/imu_mpu6050.py` (segno + scala FS_SEL).
     - Verifica deriva a fermo < 0.5 °/s dopo l'arresto.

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
import shutil
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "pi-server"))

from imu_mpu6050 import MPU6050Reader  # noqa: E402


def _wrapped_delta_deg(current: float, base: float) -> float:
    return ((current - base + 540.0) % 360.0) - 180.0


def _is_starfinder_service_active() -> bool:
    if shutil.which("systemctl") is None:
        return False
    return (
        subprocess.call(
            ["systemctl", "is-active", "--quiet", "starfinder.service"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        == 0
    )


def analyze_vertical_test(
    base_pitch: float,
    end_pitch: float,
    base_roll: float,
    end_roll: float,
    base_accel: Tuple[float, float, float],
    end_accel: Tuple[float, float, float],
    min_deg: float = 45.0,
) -> Dict[str, Any]:
    """Classify vertical 45°+ altitude test result and detect sign inversion or Pitch/Roll swap."""
    d_alt = end_pitch - base_pitch
    d_roll = _wrapped_delta_deg(end_roll, base_roll)
    da = (
        end_accel[0] - base_accel[0],
        end_accel[1] - base_accel[1],
        end_accel[2] - base_accel[2],
    )
    axis_names = ("X", "Y", "Z")
    dom_idx = max(range(3), key=lambda i: abs(da[i]))
    dom_axis = axis_names[dom_idx]
    dom_delta_g = da[dom_idx]

    if d_alt >= min_deg and abs(d_alt) >= abs(d_roll):
        return {
            "ok": True,
            "code": "PASS",
            "d_alt": round(d_alt, 2),
            "d_roll": round(d_roll, 2),
            "dominant_axis": dom_axis,
            "dominant_delta_g": round(dom_delta_g, 3),
            "message": f"[PASS] Asse Altitudine corretto (ΔAlt={d_alt:+.2f}° >= +{min_deg:.0f}°, asse accel dominante: {dom_axis}).",
        }

    if d_alt <= -min_deg * 0.7 and abs(d_alt) >= abs(d_roll):
        return {
            "ok": False,
            "code": "ALT_INVERTED",
            "d_alt": round(d_alt, 2),
            "d_roll": round(d_roll, 2),
            "dominant_axis": dom_axis,
            "dominant_delta_g": round(dom_delta_g, 3),
            "message": (
                f"[ERRORE] Asse Altitudine invertito di segno (ΔAlt={d_alt:+.2f}° invece di >= +{min_deg:.0f}°, "
                f"asse accel dominante: {dom_axis}). Ruota la schedina di 180° o inverti il segno di Pitch."
            ),
        }

    if abs(d_roll) >= min_deg * 0.7 and abs(d_roll) > abs(d_alt):
        return {
            "ok": False,
            "code": "PITCH_ROLL_SWAPPED",
            "d_alt": round(d_alt, 2),
            "d_roll": round(d_roll, 2),
            "dominant_axis": dom_axis,
            "dominant_delta_g": round(dom_delta_g, 3),
            "message": (
                f"[ERRORE] Assi Pitch/Roll scambiati per orientamento fisico del box 3D "
                f"(ΔRoll={d_roll:+.2f}°, ΔAlt={d_alt:+.2f}°, asse accel dominante: {dom_axis})."
            ),
        }

    return {
        "ok": False,
        "code": "INSUFFICIENT_MOVE",
        "d_alt": round(d_alt, 2),
        "d_roll": round(d_roll, 2),
        "dominant_axis": dom_axis,
        "dominant_delta_g": round(dom_delta_g, 3),
        "message": (
            f"[FAIL] Movimento verticale insufficiente (ΔAlt={d_alt:+.2f}°, ΔRoll={d_roll:+.2f}°, "
            f"richiesto >= +{min_deg:.0f}°)."
        ),
    }


def analyze_horizontal_test(
    gyro_grav_deg: float,
    imu_daz_deg: float,
    drift_dps: float,
    target_deg: float = 90.0,
) -> Dict[str, Any]:
    """Validate 90° clockwise azimuth rotation: sign, FS_SEL scale, and post-stop drift (< 0.5°/s)."""
    errors: List[str] = []

    if imu_daz_deg < -20.0:
        errors.append(
            f"[ERRORE] Segno Azimut invertito: ruotando in senso orario ΔAz={imu_daz_deg:+.1f}° (atteso positivo >= +90°)."
        )
    elif imu_daz_deg < 20.0:
        errors.append(
            f"[ERRORE] Variazione Azimut quasi nulla (ΔAz={imu_daz_deg:+.1f}°): verifica montaggio asse Z."
        )

    abs_grav = abs(gyro_grav_deg)
    abs_imu = abs(imu_daz_deg)
    if abs_grav < 65.0 or abs_grav > 135.0 or abs_imu < 65.0 or abs_imu > 135.0:
        hint = ""
        if 32.0 <= abs_imu <= 58.0 or 150.0 <= abs_imu <= 210.0:
            hint = " Possibile fattore 2x/0.5x su scala giroscopio (FS_SEL)!"
        errors.append(
            f"[ERRORE] Scala/ampiezza rotazione fuori tolleranza per 1/4 di giro (~{target_deg:.0f}°): "
            f"Giro gravità={gyro_grav_deg:+.1f}°, IMU ΔAz={imu_daz_deg:+.1f}°.{hint}"
        )

    if drift_dps >= 0.5:
        errors.append(
            f"[ERRORE] Deriva giroscopio a fermo eccessiva: {drift_dps:.3f} °/s (soglia < 0.50 °/s)."
        )

    ok = len(errors) == 0
    return {
        "ok": ok,
        "gyro_grav_deg": round(gyro_grav_deg, 2),
        "imu_daz_deg": round(imu_daz_deg, 2),
        "drift_dps": round(drift_dps, 3),
        "errors": errors,
        "message": (
            f"[PASS] Asse Azimut corretto: ΔAz={imu_daz_deg:+.1f}° | Giro gravità={gyro_grav_deg:+.1f}° | Deriva={drift_dps:.3f} °/s (< 0.5 °/s)."
            if ok
            else " | ".join(errors)
        ),
    }


def _wait_enter_async() -> threading.Event:
    done = threading.Event()

    def _reader() -> None:
        try:
            sys.stdin.readline()
        except Exception:
            pass
        finally:
            done.set()

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    return done


def _sample_stationary(imu: MPU6050Reader, duration_s: float = 2.0, hz: float = 50.0) -> Dict[str, Any]:
    period = 1.0 / hz
    axs, ays, azs = [], [], []
    gxs, gys, gzs = [], [], []
    pitches, rolls = [], []
    t_end = time.monotonic() + duration_s
    while time.monotonic() < t_end:
        t0 = time.monotonic()
        ax, ay, az, gx, gy, gz = imu._read_raw_burst()
        axs.append(ax)
        ays.append(ay)
        azs.append(az)
        gxs.append(gx)
        gys.append(gy)
        gzs.append(gz)
        s = imu.get_sample()
        pitches.append(s["pitch_deg"])
        rolls.append(s["roll_deg"])
        rem = period - (time.monotonic() - t0)
        if rem > 0:
            time.sleep(rem)

    def _std(vals: List[float]) -> float:
        return statistics.pstdev(vals) if len(vals) > 1 else 0.0

    ax_m, ay_m, az_m = statistics.fmean(axs), statistics.fmean(ays), statistics.fmean(azs)
    gx_m, gy_m, gz_m = statistics.fmean(gxs), statistics.fmean(gys), statistics.fmean(gzs)
    norm = math.sqrt(ax_m * ax_m + ay_m * ay_m + az_m * az_m)
    return {
        "n": len(axs),
        "accel_mean": (ax_m, ay_m, az_m),
        "accel_std": (_std(axs), _std(ays), _std(azs)),
        "accel_norm": norm,
        "gyro_bias": (gx_m, gy_m, gz_m),
        "gyro_std": (_std(gxs), _std(gys), _std(gzs)),
        "pitch_mean": statistics.fmean(pitches),
        "roll_mean": statistics.fmean(rolls),
    }


def run_self_test() -> int:
    print("=== StarFinder CLI Self-Test: test_imu_axes.py ===")
    # 1. Vertical PASS
    r_ok = analyze_vertical_test(5.0, 54.0, 1.0, 2.5, (0.08, 0.01, 0.99), (0.80, 0.02, 0.59))
    assert r_ok["ok"] and r_ok["code"] == "PASS" and r_ok["dominant_axis"] == "X", r_ok
    # 2. Vertical INVERTED
    r_inv = analyze_vertical_test(5.0, -45.0, 1.0, 1.5, (0.08, 0.01, 0.99), (-0.70, 0.01, 0.71))
    assert not r_inv["ok"] and r_inv["code"] == "ALT_INVERTED" and "invertito di segno" in r_inv["message"], r_inv
    # 3. Vertical PITCH/ROLL SWAPPED
    r_swp = analyze_vertical_test(5.0, 7.0, 0.0, 50.0, (0.08, 0.01, 0.99), (0.09, 0.76, 0.64))
    assert not r_swp["ok"] and r_swp["code"] == "PITCH_ROLL_SWAPPED" and "scambiati" in r_swp["message"], r_swp
    # 4. Horizontal PASS
    h_ok = analyze_horizontal_test(92.0, 91.5, 0.12)
    assert h_ok["ok"], h_ok
    # 5. Horizontal INVERTED + FS_SEL + DRIFT
    h_bad = analyze_horizontal_test(-45.0, -44.0, 0.85)
    assert not h_bad["ok"] and len(h_bad["errors"]) == 3, h_bad
    print("[OK] Tutti i self-test logici di test_imu_axes.py superati.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Verifica fisica guidata assi Alt/Az MPU-6050 su Dobson.")
    parser.add_argument("--bus", type=int, default=1, help="Bus I2C (default: 1)")
    parser.add_argument("--address", type=lambda x: int(x, 0), default=0x68, help="Indirizzo I2C (default: 0x68)")
    parser.add_argument("--stop-service", action="store_true", help="Ferma e riavvia automaticamente starfinder.service")
    parser.add_argument("--self-test", action="store_true", help="Esegue test unitari sulla logica diagnostica senza hardware")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    print("=== StarFinder CLI Test: Verifica Fisica Assi MPU-6050 (Dobson) ===")
    dev_path = Path(f"/dev/i2c-{args.bus}")
    if os.name != "posix" or not dev_path.exists():
        print(f"[SKIP] {dev_path} non presente su questo sistema.")
        return 2

    service_stopped_here = False
    if _is_starfinder_service_active():
        if args.stop_service:
            print("[INFO] Arresto temporaneo di starfinder.service per accesso esclusivo a I2C (0x68)...")
            subprocess.call(["sudo", "systemctl", "stop", "starfinder.service"])
            time.sleep(1.0)
            service_stopped_here = True
        else:
            print("[WARN] starfinder.service è attualmente ATTIVO e sta leggendo l'MPU-6050 (0x68).")
            print("       Consigliato fermarlo prima: sudo systemctl stop starfinder  (oppure usa --stop-service)")

    imu = MPU6050Reader(bus=args.bus, address=args.address, poll_hz=50.0)
    if not imu.start():
        print(f"[SKIP] MPU-6050 non rilevato su {dev_path} @ 0x{args.address:02X}: {imu.last_error}")
        if service_stopped_here:
            subprocess.call(["sudo", "systemctl", "start", "starfinder.service"])
        return 2

    try:
        # ------------------------------------------------------------------
        # Step 0: Pre-check stabilità & bias giroscopio (2 secondi fermo)
        # ------------------------------------------------------------------
        input("\n[Pre-check] Tieni il telescopio FERMO (tubo vicino all'orizzontale). Premi INVIO per iniziare (2s)... ")
        print("Campionamento a fermo per 2.0 secondi (~50 Hz)...")
        st0 = _sample_stationary(imu, duration_s=2.0, hz=50.0)
        ax0, ay0, az0 = st0["accel_mean"]
        gx_b, gy_b, gz_b = st0["gyro_bias"]
        gxs, gys, gzs = st0["gyro_std"]
        print(
            f"[OK] Campioni={st0['n']} | |a|={st0['accel_norm']:.3f}g | "
            f"Accel=({ax0:+.3f}, {ay0:+.3f}, {az0:+.3f})g"
        )
        print(
            f"     Gyro bias (deg/s): X={gx_b:+.3f} (±{gxs:.3f}) | "
            f"Y={gy_b:+.3f} (±{gys:.3f}) | Z={gz_b:+.3f} (±{gzs:.3f})"
        )
        print(f"     Assetto iniziale: Pitch(Alt)={st0['pitch_mean']:+.2f}° | Roll={st0['roll_mean']:+.2f}°")

        # ------------------------------------------------------------------
        # Test 1: Movimento Verticale (Altitudine >= 45°)
        # ------------------------------------------------------------------
        print("\n[Test 1/2 — Altitudine >= 45°]")
        print("Inclina ora il tubo del telescopio VERSO L'ALTO di almeno 45°.")
        print("Quando hai raggiunto almeno 45° e il tubo è fermo, premi INVIO per confermare.")
        base_pitch = st0["pitch_mean"]
        base_roll = st0["roll_mean"]
        base_accel = st0["accel_mean"]

        enter_evt = _wait_enter_async()
        last_pitch = base_pitch
        last_roll = base_roll
        last_accel = base_accel
        while not enter_evt.is_set():
            ax, ay, az, _, _, _ = imu._read_raw_burst()
            s = imu.get_sample()
            last_pitch = s["pitch_deg"]
            last_roll = s["roll_deg"]
            last_accel = (ax, ay, az)
            d_alt = last_pitch - base_pitch
            d_roll = _wrapped_delta_deg(last_roll, base_roll)
            tag = " [>=45° OK - premi INVIO]" if max(abs(d_alt), abs(d_roll)) >= 45.0 else ""
            print(
                f"\r  Live -> ΔAlt: {d_alt:+6.2f}° | ΔRoll: {d_roll:+6.2f}° | "
                f"A=({ax:+.2f},{ay:+.2f},{az:+.2f})g{tag}   ",
                end="",
                flush=True,
            )
            time.sleep(0.05)
        print()

        res_v = analyze_vertical_test(
            base_pitch=base_pitch,
            end_pitch=last_pitch,
            base_roll=base_roll,
            end_roll=last_roll,
            base_accel=base_accel,
            end_accel=last_accel,
            min_deg=45.0,
        )
        print(res_v["message"])

        # ------------------------------------------------------------------
        # Test 2: Rotazione Orizzontale (Azimut >= 90°, 1/4 di giro orario)
        # ------------------------------------------------------------------
        print("\n[Test 2/2 — Azimut >= 90° (1/4 di giro in senso ORARIO)]")
        input("Tieni fermo il telescopio per riazzerare il bias giroscopico (1.5s). Premi INVIO... ")
        st2 = _sample_stationary(imu, duration_s=1.5, hz=50.0)
        gx_b2, gy_b2, gz_b2 = st2["gyro_bias"]
        ax2, ay2, az2 = st2["accel_mean"]
        gnorm = max(1e-6, st2["accel_norm"])
        ghat = (ax2 / gnorm, ay2 / gnorm, az2 / gnorm)

        print("Ruota ora il telescopio ORIZZONTALMENTE IN SENSO ORARIO di almeno 90° (1/4 di giro).")
        print("A rotazione completata, fermati e premi INVIO.")
        enter_evt2 = _wait_enter_async()
        base_yaw = imu.get_sample()["yaw_deg"]
        imu_daz_accum = 0.0
        prev_yaw = base_yaw
        gyro_grav_accum = 0.0
        t_prev = time.monotonic()

        while not enter_evt2.is_set():
            t_loop = time.monotonic()
            _, _, _, gx, gy, gz = imu._read_raw_burst()
            now = time.monotonic()
            dt = max(0.001, min(0.1, now - t_prev))
            t_prev = now

            gx_c = gx - gx_b2
            gy_c = gy - gy_b2
            gz_c = gz - gz_b2
            omega_grav = gx_c * ghat[0] + gy_c * ghat[1] + gz_c * ghat[2]
            if abs(omega_grav) >= 0.35:
                gyro_grav_accum += omega_grav * dt

            cur_yaw = imu.get_sample()["yaw_deg"]
            imu_daz_accum += _wrapped_delta_deg(cur_yaw, prev_yaw)
            prev_yaw = cur_yaw

            tag = " [>=90° OK - fermati e premi INVIO]" if max(abs(gyro_grav_accum), abs(imu_daz_accum)) >= 90.0 else ""
            print(
                f"\r  Live -> Giro gravità: {gyro_grav_accum:+6.1f}° | "
                f"pi-server ΔAz: {imu_daz_accum:+6.1f}°{tag}   ",
                end="",
                flush=True,
            )
            rem = 0.02 - (time.monotonic() - t_loop)
            if rem > 0:
                time.sleep(rem)
        print()

        # Verifica deriva a fermo (2.0s)
        print("Tieni fermo il telescopio per 2.0s: verifica deriva giroscopio...")
        drift_samples: List[float] = []
        t_drift_end = time.monotonic() + 2.0
        while time.monotonic() < t_drift_end:
            _, _, _, gx, gy, gz = imu._read_raw_burst()
            gx_c = gx - gx_b2
            gy_c = gy - gy_b2
            gz_c = gz - gz_b2
            omega_grav = abs(gx_c * ghat[0] + gy_c * ghat[1] + gz_c * ghat[2])
            drift_samples.append(omega_grav)
            time.sleep(0.02)
        drift_dps = statistics.fmean(drift_samples) if drift_samples else 0.0

        res_h = analyze_horizontal_test(
            gyro_grav_deg=gyro_grav_accum,
            imu_daz_deg=imu_daz_accum,
            drift_dps=drift_dps,
            target_deg=90.0,
        )
        print(res_h["message"])

        print("\n=== Riepilogo Finale Assi MPU-6050 ===")
        print(f"  Test 1 (Altitudine >=45°): {'PASS' if res_v['ok'] else 'FAIL'} — {res_v['code']} (ΔAlt={res_v['d_alt']:+.2f}°, ΔRoll={res_v['d_roll']:+.2f}°)")
        print(f"  Test 2 (Azimut >=90°)    : {'PASS' if res_h['ok'] else 'FAIL'} — ΔAz={res_h['imu_daz_deg']:+.1f}°, Giro={res_h['gyro_grav_deg']:+.1f}°, Deriva={res_h['drift_dps']:.3f}°/s")
        return 0 if (res_v["ok"] and res_h["ok"]) else 1
    finally:
        imu.stop()
        if service_stopped_here:
            print("[INFO] Riavvio starfinder.service...")
            subprocess.call(["sudo", "systemctl", "start", "starfinder.service"])


if __name__ == "__main__":
    raise SystemExit(main())
