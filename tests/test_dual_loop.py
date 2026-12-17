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

import _venv_bootstrap  # noqa: F401
import inspect
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "pi-server"))

from build_db import DEFAULT_OUTPUT as DEFAULT_DB_PATH  # noqa: E402
from camera_capture import CameraCapture  # noqa: E402
from imu_mpu6050 import DEFAULT_SLEW_THRESHOLD_DPS, MPU6050Reader, altaz_to_radec  # noqa: E402
from plate_solver import PlateSolver  # noqa: E402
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
        min_inliers = 5

        def solve_image(self, _frame, threshold_sigma=6.0, include_debug=False, imu_stable=True, **_kwargs):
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


def test_false_positive_filters() -> None:
    srv = StarFinderServer(
        db_path=DEFAULT_DB_PATH,
        pwa_dir=REPO_ROOT / "pwa-client",
        simulate=True,
    )
    solver = PlateSolver(db_path=DEFAULT_DB_PATH)
    assert solver.min_inliers >= 5, f"Atteso min_inliers >= 5, trovato {solver.min_inliers}"
    assert solver.five_inlier_max_rmse_deg <= 0.30, f"Atteso five_inlier_max_rmse_deg <= 0.30, trovato {solver.five_inlier_max_rmse_deg}"
    assert solver.max_stars <= 22, f"Atteso max_stars <= 22, trovato {solver.max_stars}"

    # Setup IMU at Alt=40.0°, stationary
    imu = MPU6050Reader(slew_threshold_dps=3.0)
    imu.present = True
    imu.source = "mpu6050"
    imu.pitch_deg = 40.0
    imu.moving = False
    srv.imu = imu

    lat = float(srv.observer_location["lat"])
    lon = float(srv.observer_location["lon"])
    now = datetime.now(timezone.utc)

    # 1. Valid solve at Alt=42.0° (within 15° of accel 40.0°) -> ACCEPTED
    ra_ok, dec_ok = altaz_to_radec(42.0, 180.0, lat, lon, now)
    ok1, reason1 = srv._validate_plate_solve({"solved": True, "ra": ra_ok, "dec": dec_ok})
    assert ok1 and reason1 is None, (ok1, reason1)
    srv._last_valid_solve = (ra_ok, dec_ok)

    # 2. Below horizon (Alt=-12.0° < -5°) -> REJECTED
    ra_sub, dec_sub = altaz_to_radec(-12.0, 180.0, lat, lon, now)
    ok2, reason2 = srv._validate_plate_solve({"solved": True, "ra": ra_sub, "dec": dec_sub})
    assert not ok2 and "orizzonte" in str(reason2), (ok2, reason2)

    # 3. Gravity mismatch (Alt=70.0° vs accel 40.0°, diff=30° > 15°) -> REJECTED
    ra_grav, dec_grav = altaz_to_radec(70.0, 180.0, lat, lon, now)
    ok3, reason3 = srv._validate_plate_solve({"solved": True, "ra": ra_grav, "dec": dec_grav})
    assert not ok3 and "accelerometro" in str(reason3), (ok3, reason3)

    # 4. Teleport > 10° while stationary (Alt=42.0°, Az=210.0° -> ~22° jump) -> REJECTED
    ra_tele, dec_tele = altaz_to_radec(42.0, 210.0, lat, lon, now)
    ok4, reason4 = srv._validate_plate_solve({"solved": True, "ra": ra_tele, "dec": dec_tele})
    assert not ok4 and "Teletrasporto" in str(reason4), (ok4, reason4)

    print("[OK] Filtri anti-falsi-positivi verificati: min_inliers>=5 (RMSE<0.30°), max_stars<=22, orizzonte, gravità (15°) e anti-teletrasporto (10°).")


def test_clean_boot_alignment_and_live_only_gating() -> None:
    srv = StarFinderServer(
        db_path=DEFAULT_DB_PATH,
        pwa_dir=REPO_ROOT / "pwa-client",
        simulate=False,
    )
    # 1. Clean boot state before any Plate Solve
    assert srv.aligned is False and srv.is_aligned() is False
    assert srv.auto_aligned is False
    assert srv.last_auto_align_ts is None
    assert srv.solve_source is None
    assert srv.constellation is None
    assert srv.center_object is None
    assert srv.last_telemetry.get("solved") is False
    assert srv.last_telemetry.get("aligned") is False
    assert srv.last_telemetry.get("auto_aligned") is False
    assert srv.last_telemetry.get("last_auto_align_ts") is None
    assert srv.last_telemetry.get("solve_source") is None
    assert srv.last_telemetry.get("constellation") is None
    assert srv.last_telemetry.get("center_object") is None

    # 2. IMU tick at boot (no Plate Solve yet) MUST NOT fabricate solved=True or auto_aligned=True
    imu = MPU6050Reader(slew_threshold_dps=3.0)
    imu.present = True
    imu.source = "mpu6050"
    imu.pitch_deg = 42.0
    imu.yaw_deg = 10.0
    imu.moving = False
    srv.imu = imu
    fused_boot = srv._apply_imu_fusion(dict(srv.last_telemetry), from_plate_solve=False)
    assert fused_boot["solved"] is False, f"IMU al boot non deve fabbricare solved=True: {fused_boot}"
    assert fused_boot["auto_aligned"] is False, fused_boot
    assert fused_boot["last_auto_align_ts"] is None, fused_boot
    assert fused_boot["solve_source"] is None, fused_boot
    assert srv._imu_anchor is None, "IMU al boot non deve creare un ancoraggio fittizio!"
    assert srv.is_aligned() is False

    # 3. Test image solve (sample/upload) MUST NOT set real live auto_aligned
    class DummyCam:
        backend = "picamera2"
        source = "test_image"
        test_image_origin = "sample"

    srv.camera = DummyCam()  # type: ignore[assignment]
    lat = float(srv.observer_location["lat"])
    lon = float(srv.observer_location["lon"])
    ra_ok, dec_ok = altaz_to_radec(42.0, 180.0, lat, lon, datetime.now(timezone.utc))
    test_payload = {
        "type": "TELEMETRY",
        "solved": True,
        "ra": ra_ok,
        "dec": dec_ok,
        "camera_source": "test_image",
        "solve_source": "sample",
        "constellation": "Orione",
        "constellation_abbr": "Ori",
        "center_object": {"id": "M42", "short_name": "M42"},
        "slewing": False,
    }
    res_test, is_test = srv._finalize_solve_telemetry(test_payload)
    assert is_test is True
    assert res_test["auto_aligned"] is False
    assert res_test["last_auto_align_ts"] is None
    assert res_test["solve_source"] == "sample"
    assert srv.auto_aligned is False and srv.last_auto_align_ts is None and srv.solve_source is None

    # 4. Real live camera solve MUST set auto_aligned=True, last_auto_align_ts!=None, solve_source='live'
    srv.camera.source = "camera"
    srv.camera.test_image_origin = None
    live_payload = {
        "type": "TELEMETRY",
        "solved": True,
        "ra": ra_ok,
        "dec": dec_ok,
        "camera_source": "camera",
        "solve_source": "live",
        "constellation": "Orione",
        "constellation_abbr": "Ori",
        "center_object": {"id": "M42", "short_name": "M42"},
        "slewing": False,
    }
    res_live, is_test2 = srv._finalize_solve_telemetry(live_payload)
    assert is_test2 is False
    assert res_live["solved"] is True
    assert res_live["auto_aligned"] is True
    assert res_live["last_auto_align_ts"] is not None
    assert res_live["solve_source"] == "live"
    assert srv.auto_aligned is True and srv.last_auto_align_ts is not None and srv.solve_source == "live"
    assert srv._imu_anchor is not None

    print("[OK] Boot pulito allineamento (zero falso ancoraggio IMU) e gating LIVE-only verificati.")


def main() -> int:
    print("=== StarFinder CLI Test: Doppio Loop Notturno & Filtro Anti-Mosso ===")
    try:
        test_night_defaults()
        test_imu_peak_rate_and_slew_filter()
        test_false_positive_filters()
        test_clean_boot_alignment_and_live_only_gating()
    except Exception as exc:
        print(f"[FAIL] Verifica doppio loop / anti-mosso fallita: {exc}", file=sys.stderr)
        return 1
    print("[OK] Tutti i controlli doppio loop notturno e anti-mosso superati.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
