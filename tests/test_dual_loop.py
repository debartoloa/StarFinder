#!/usr/bin/env python3
"""
StarFinder CLI Test — Architettura Doppio Loop Notturno (1 FPS Camera + 25 Hz IMU + Anti-Mosso > 3.0 °/s).

Verifica senza interferire con la sessione SSH o hardware:
1. Parametri notturni predefiniti: 1.0 FPS (`solve_interval = 1.0s`), `exposure_ms = 800.0`, `gain = 8.0`.
2. Rilevamento picco velocità angolare IMU (`get_peak_angular_rate_since`) con soglia `3.0 °/s`.
3. Filtro anti-mosso in `StarFinderServer._run_one_cycle_sync()`:
   - Con velocità angolare > 3.0 °/s durante lo scatto: salta `solve_image()`, emette `slewing=True`.
   - Con telescopio fermo (<= 3.0 °/s): esegue `solve_image()`, emette `slewing=False`.
"""

from __future__ import annotations

import inspect
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "pi-server"))

from build_db import DEFAULT_OUTPUT as DEFAULT_DB_PATH  # noqa: E402
from camera_capture import CameraCapture  # noqa: E402
from imu_mpu6050 import DEFAULT_SLEW_THRESHOLD_DPS, MPU6050Reader  # noqa: E402
from ws_server import StarFinderServer  # noqa: E402


def test_night_defaults() -> None:
    cam_sig = inspect.signature(CameraCapture.__init__)
    srv_sig = inspect.signature(StarFinderServer.__init__)
    assert float(cam_sig.parameters["exposure_ms"].default) == 800.0
    assert float(cam_sig.parameters["gain"].default) == 8.0
    assert float(cam_sig.parameters["target_fps"].default) == 1.0
    assert float(srv_sig.parameters["solve_interval"].default) == 1.0
    assert float(srv_sig.parameters["slew_threshold_dps"].default) == 3.0
    assert DEFAULT_SLEW_THRESHOLD_DPS == 3.0
    print("[OK] Default notturni verificati: 1.0 FPS (interval=1.0s), Exp=800 ms, Gain=8.0x, Slew>3.0°/s.")


def test_imu_peak_rate_and_slew_filter() -> None:
    srv = StarFinderServer(
        db_path=DEFAULT_DB_PATH,
        pwa_dir=REPO_ROOT / "pwa-client",
        simulate=True,
    )
    solve_calls = {"count": 0}

    class DummyCamera:
        backend = "picamera2"
        threshold_sigma = 6.0

        def capture_frame(self) -> np.ndarray:
            return np.zeros((48, 64), dtype=np.uint8)

        def get_settings(self):
            return {"exposure_ms": 800.0, "gain": 8.0, "threshold_sigma": 6.0}

    class DummySolver:
        def solve_image(self, _frame, threshold_sigma=6.0):
            solve_calls["count"] += 1
            return {
                "solved": True,
                "RA": 83.82,
                "Dec": -5.39,
                "Roll": 12.0,
                "Stars": 14,
                "Matches": 12,
                "FOV": 60.0,
                "T_extract": 5.0,
                "T_solve": 12.0,
                "error": None,
            }

    srv.camera = DummyCamera()  # type: ignore[assignment]
    srv.solver = DummySolver()  # type: ignore[assignment]

    # Simulate physical IMU present & slewing at 6.4 deg/s during capture
    imu = MPU6050Reader(slew_threshold_dps=3.0)
    imu.present = True
    imu.source = "mpu6050"
    t_now = time.monotonic()
    imu.angular_rate_dps = 6.4
    imu.slewing = True
    imu._rate_history.append((t_now, 6.4))
    srv.imu = imu

    assert imu.get_peak_angular_rate_since(t_now - 0.1) == 6.4

    payload_slew = srv._run_one_cycle_sync()
    assert payload_slew["slewing"] is True, payload_slew
    assert payload_slew["slew_rate_dps"] >= 6.0, payload_slew
    assert solve_calls["count"] == 0, "Il plate solver doveva essere saltato durante lo slew!"
    print(f"[OK] Anti-mosso attivo: slew={payload_slew['slew_rate_dps']}°/s -> plate solving saltato, slewing=True.")

    # Now telescope is stationary (0.4 deg/s <= 3.0 deg/s) -> plate solving must run
    imu._rate_history.clear()
    imu.angular_rate_dps = 0.4
    imu.slewing = False
    imu._rate_history.append((time.monotonic(), 0.4))

    payload_still = srv._run_one_cycle_sync()
    assert payload_still["slewing"] is False, payload_still
    assert payload_still["solved"] is True, payload_still
    assert solve_calls["count"] == 1, "Il plate solver doveva essere eseguito da fermo!"
    print(f"[OK] Telescopio fermo: slew={payload_still['slew_rate_dps']}°/s -> plate solving eseguito, slewing=False.")


def main() -> int:
    print("=== StarFinder CLI Test: Doppio Loop Notturno & Filtro Anti-Mosso ===")
    try:
        test_night_defaults()
        test_imu_peak_rate_and_slew_filter()
    except Exception as exc:
        print(f"[FAIL] Verifica doppio loop / anti-mosso fallita: {exc}", file=sys.stderr)
        return 1
    print("[OK] Tutti i controlli doppio loop notturno e anti-mosso superati.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
