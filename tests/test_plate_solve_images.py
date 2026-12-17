#!/usr/bin/env python3
"""
StarFinder CLI Test — Plate Solving su Immagini Statiche (`tests/sample_sky/`).

Esegue il Plate Solver su tutte le immagini presenti in `tests/sample_sky/`,
stampando stelle rilevate, RA/Dec risolte, tempo di elaborazione (ms) e stato
PASS / FAIL / INFO. Verifica inoltre l'endpoint REST `/api/camera/test-image`
e lo sblocco dell'allineamento (`aligned == True`).
"""

from __future__ import annotations

import _venv_bootstrap  # noqa: F401
import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
PI_SERVER_DIR = REPO_ROOT / "pi-server"
SAMPLE_SKY_DIR = REPO_ROOT / "tests" / "sample_sky"
if str(PI_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(PI_SERVER_DIR))

from build_db import DEFAULT_OUTPUT as DEFAULT_DB_PATH  # noqa: E402
from camera_capture import CameraCapture  # noqa: E402
from plate_solver import PlateSolver, angular_separation_deg  # noqa: E402


def _load_metadata() -> Dict[str, Dict[str, Any]]:
    meta_path = SAMPLE_SKY_DIR / "metadata.json"
    if not meta_path.is_file():
        return {}
    raw = json.loads(meta_path.read_text(encoding="utf-8"))
    return {
        str(item["filename"]): item
        for item in raw.get("images", [])
        if isinstance(item, dict) and item.get("filename")
    }


def run_batch_plate_solve(db_path: Path, fov_deg: float = 60.0) -> bool:
    assert SAMPLE_SKY_DIR.is_dir(), f"Cartella dataset mancante: {SAMPLE_SKY_DIR}"
    images = sorted(
        p for p in SAMPLE_SKY_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".fits", ".fit")
    )
    assert images, f"Nessuna immagine trovata in {SAMPLE_SKY_DIR}"

    meta_map = _load_metadata()
    solver = PlateSolver(
        db_path=db_path,
        fov_estimate=fov_deg,
        fov_max_error=8.0,
        match_max_error=0.005,
        solve_timeout=12000.0,
        enable_smoothing=False,
        min_inliers=5,
        max_stars=22,
    )

    print(f"\n{'FILE':<34} {'STELLE':>6} {'MATCH':>5} {'RA (deg)':>10} {'DEC (deg)':>10} {'TIME':>8}  {'STATO'}")
    print("-" * 92)

    all_ok = True
    for img_path in images:
        meta = meta_map.get(img_path.name, {})
        expected_solved = meta.get("expected_solved")
        raw_frame = CameraCapture._load_image_file(img_path)
        frame = CameraCapture.preprocess_test_image(raw_frame, max_dim=1024)
        assert frame.ndim == 2 and frame.dtype.name == "uint8", f"Preprocess non valido per {img_path.name}"
        assert max(frame.shape[:2]) <= 1024, f"Resize <= 1024 fallito: {frame.shape}"

        t0 = time.perf_counter()
        res = solver.solve_image(frame, threshold_sigma=5.0, include_debug=False, solve_timeout=12000.0)
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000.0))

        solved = bool(res.get("solved"))
        stars = int(res.get("Stars", 0))
        matches = int(res.get("Matches", 0))
        ra_str = f"{float(res['RA']):9.3f}" if solved and res.get("RA") is not None else "       --"
        dec_str = f"{float(res['Dec']):+9.3f}" if solved and res.get("Dec") is not None else "       --"

        status = "INFO"
        note = ""
        if expected_solved is True:
            if solved:
                exp_ra = meta.get("expected_ra")
                exp_dec = meta.get("expected_dec")
                if exp_ra is not None and exp_dec is not None:
                    sep = angular_separation_deg(float(res["RA"]), float(res["Dec"]), float(exp_ra), float(exp_dec))
                    if sep <= 1.0:
                        status = "PASS"
                        note = f"(err {sep:.3f}°)"
                    else:
                        status = "FAIL"
                        note = f"(err {sep:.2f}° > 1.0°)"
                        all_ok = False
                else:
                    status = "PASS"
            else:
                status = "FAIL"
                note = f"({res.get('error') or 'non risolto'})"
                all_ok = False
        elif expected_solved is False:
            if not solved:
                status = "PASS"
                note = "(negativo ok)"
            else:
                status = "FAIL"
                note = "(falso positivo!)"
                all_ok = False
        else:
            status = "PASS" if solved else "INFO"
            if not solved and meta.get("fov_deg") and abs(float(meta["fov_deg"]) - fov_deg) > 15.0:
                note = f"(FOV {meta['fov_deg']}° != DB {fov_deg:.0f}°)"

        print(f"{img_path.name:<34} {stars:>6} {matches:>5} {ra_str:>10} {dec_str:>10} {elapsed_ms:>6}ms  {status} {note}")

    print("-" * 92)
    return all_ok


def run_api_test_image_e2e() -> None:
    host = "127.0.0.1"
    port = 18098
    proc = subprocess.Popen(
        [
            sys.executable,
            str(PI_SERVER_DIR / "ws_server.py"),
            "--simulate",
            "--host",
            host,
            "--port",
            str(port),
            "--ssl-port",
            "0",
            "--interval",
            "0.5",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        ready = False
        for _ in range(40):
            try:
                with urllib.request.urlopen(f"http://{host}:{port}/api/status", timeout=1) as r:
                    if r.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.25)
        assert ready, "ws_server --simulate non pronto entro 10s"

        def _post_profile(profile_id: str) -> Dict[str, Any]:
            req_p = urllib.request.Request(
                f"http://{host}:{port}/api/camera/profile",
                data=json.dumps({"profile": profile_id}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_p, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))

        # 1. GET /api/camera/profile (verify fov30/fov60/fov77 & default 12000ms timeout)
        with urllib.request.urlopen(f"http://{host}:{port}/api/camera/profile", timeout=5) as r:
            prof_info = json.loads(r.read().decode("utf-8"))
        assert prof_info.get("ok") is True, prof_info
        assert prof_info.get("test_solve_timeout_ms") == 12000, prof_info
        prof_ids = [p["id"] for p in prof_info.get("profiles", [])]
        assert "fov30" in prof_ids and "fov60" in prof_ids and "fov77" in prof_ids, prof_ids

        try:
            # Ensure fov60 is active for the 60-deg reference test image (even if camera_profile.json was on fov30)
            if prof_info.get("active_profile") != "fov60":
                prof_info = _post_profile("fov60")
            assert prof_info.get("active_profile") == "fov60" and prof_info.get("fov_range") == "50°–65°", prof_info

            # 2. GET /api/camera/test-images
            with urllib.request.urlopen(f"http://{host}:{port}/api/camera/test-images", timeout=5) as r:
                listing = json.loads(r.read().decode("utf-8"))
            assert listing.get("ok") is True, listing
            names = [i["filename"] for i in listing.get("images", [])]
            assert "orion_fov60_synthetic.png" in names and "ursa_major_crop_10deg.jpg" in names, names

            # 3. POST /api/camera/test-image (sample + custom solve_timeout_ms)
            req = urllib.request.Request(
                f"http://{host}:{port}/api/camera/test-image",
                data=json.dumps({"sample": "orion_fov60_synthetic.png", "solve_timeout_ms": 12000}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as r:
                res = json.loads(r.read().decode("utf-8"))
            assert res.get("ok") is True, res
            assert res["camera_source"]["source"] == "test_image", res
            assert res["telemetry"]["solved"] is True, res
            assert res["telemetry"]["alt"] is not None and res["telemetry"]["az"] is not None, res
            assert res["telemetry"].get("auto_aligned") is True, res["telemetry"]
            assert res["telemetry"].get("last_auto_align_ts") is not None, res["telemetry"]
            assert res["telemetry"].get("constellation") == "Orione", res["telemetry"]
            assert res["telemetry"].get("constellation_abbr") == "Ori", res["telemetry"]
            assert (res["telemetry"].get("center_object") or {}).get("id") == "M42", res["telemetry"]
            assert len(res["telemetry"].get("field_objects") or []) >= 3, res["telemetry"]
            assert len(res["telemetry"].get("constellation_lines") or []) >= 1, res["telemetry"]
            assert res["aligned"] is True, "L'immagine di test risolta deve sbloccare aligned=True!"

            # 4. Hot-switch profile to fov30 and verify DB range updates in memory without restart
            prof30 = _post_profile("fov30")
            assert prof30.get("ok") is True and prof30.get("active_profile") == "fov30", prof30
            assert prof30.get("fov_range") == "15°–40°", prof30

            # 5. Restore live camera via POST /api/camera/source
            req2 = urllib.request.Request(
                f"http://{host}:{port}/api/camera/source",
                data=json.dumps({"source": "camera"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req2, timeout=10) as r:
                res2 = json.loads(r.read().decode("utf-8"))
            assert res2.get("ok") is True and res2["camera_source"]["source"] == "camera", res2
            print("[OK] API /api/camera/test-images, /api/camera/test-image, hot-switch fov30 e ripristino camera verificati.")
        finally:
            # Always restore default profile fov60 so subsequent tests never inherit fov30
            try:
                _post_profile("fov60")
            except Exception:
                pass
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def main() -> int:
    parser = argparse.ArgumentParser(description="Esegue il Plate Solving su tutte le immagini in tests/sample_sky/.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="Percorso database stellare .npz")
    parser.add_argument("--fov", type=float, default=60.0, help="FOV stimato del database (default: 60.0)")
    parser.add_argument("--skip-api", action="store_true", help="Salta il test E2E dell'endpoint HTTP")
    args = parser.parse_args()

    print("=== StarFinder CLI Test: Plate Solving su Dataset Immagini Statiche ===")
    try:
        ok = run_batch_plate_solve(args.db, fov_deg=args.fov)
        if not ok:
            print("[FAIL] Almeno un'immagine di riferimento non ha superato il test.", file=sys.stderr)
            return 1
        if not args.skip_api:
            run_api_test_image_e2e()
        print("[OK] Tutti i test Plate Solving su immagini statiche superati.")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
