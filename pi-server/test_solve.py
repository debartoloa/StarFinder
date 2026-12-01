#!/usr/bin/env python3
"""
StarFinder v0.1.0 - Plate Solver Verification & Benchmark Script

Usage:
    python test_solve.py
    python test_solve.py --image path/to/sky_photo.png
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from build_db import DEFAULT_OUTPUT as DEFAULT_DB_PATH
from build_db import build_database
from camera_capture import CameraCapture, SyntheticSkyRenderer
from plate_solver import PlateSolver, angular_separation_deg, roll_difference_deg

TEST_TARGETS = [
    # (Region Name, RA_deg, Dec_deg, Roll_deg, True_FOV_deg)
    ("Orion / M42", 83.822, -5.391, 12.4, 60.0),
    ("Ursa Major", 178.458, 53.695, 137.5, 60.0),
    ("Cygnus / Deneb", 305.557, 40.257, 245.0, 58.5),
    ("Scorpius / Antares", 252.541, -34.293, 312.8, 61.5),
    ("Cassiopeia", 14.177, 60.717, 74.2, 60.0),
    ("Crux / Carina", 186.650, -63.099, 198.0, 60.0),
]


def run_synthetic_suite(db_path: Path, threshold_sigma: float = 6.0) -> int:
    if not db_path.exists():
        print(f"[INFO] Database not found at {db_path}; building it now...")
        build_database(output_path=db_path)

    solver = PlateSolver(
        db_path=db_path,
        fov_estimate=60.0,
        fov_max_error=6.0,
        match_max_error=0.005,
        solve_timeout=1000.0,
    )
    renderer = SyntheticSkyRenderer(db_path=db_path, width=640, height=480, fov_deg=60.0, seed=42)

    header = (
        f"{'Region':<20} {'Solved':<6} {'Stars':>5} {'Match':>5} "
        f"{'Ext(ms)':>7} {'Slv(ms)':>7} {'AngErr':>8} {'RollErr':>8} {'FOV':>6}"
    )
    print("\n=== StarFinder v0.1.0 Synthetic Plate-Solve Test Suite (60° FOV) ===")
    print(header)
    print("-" * len(header))

    failures = 0
    for name, ra_true, dec_true, roll_true, fov_true in TEST_TARGETS:
        frame = renderer.render(
            ra_deg=ra_true,
            dec_deg=dec_true,
            roll_deg=roll_true,
            exposure_ms=650.0,
            gain=4.0,
            fov_deg=fov_true,
        )
        res = solver.solve_image(frame, threshold_sigma=threshold_sigma)

        if not res["solved"]:
            print(
                f"{name:<20} {'FAIL':<6} {res['Stars']:>5} {res['Matches']:>5} "
                f"{res['T_extract']:>7.1f} {res['T_solve']:>7.1f} {'---':>8} {'---':>8} {'---':>6}  "
                f"reason={res['error']}"
            )
            failures += 1
            continue

        ang_err = angular_separation_deg(ra_true, dec_true, res["RA"], res["Dec"])
        roll_err = roll_difference_deg(roll_true, res["Roll"])
        fov_est = res["FOV"]

        ok = ang_err < 0.5 and roll_err < 1.0 and abs(fov_est - fov_true) < 2.0
        status = "PASS" if ok else "FAIL"
        if not ok:
            failures += 1

        print(
            f"{name:<20} {status:<6} {res['Stars']:>5} {res['Matches']:>5} "
            f"{res['T_extract']:>7.1f} {res['T_solve']:>7.1f} "
            f"{ang_err:>7.3f}° {roll_err:>7.3f}° {fov_est:>5.2f}°"
        )

    print("-" * len(header))
    if failures == 0:
        print(f"[OK] All {len(TEST_TARGETS)}/{len(TEST_TARGETS)} sky regions solved within tolerance (< 0.5° pointing, < 1.0° roll).")
        return 0
    print(f"[ERROR] {failures}/{len(TEST_TARGETS)} test cases failed.")
    return 1


def run_image_solve(image_path: Path, db_path: Path, threshold_sigma: float = 6.0) -> int:
    if not db_path.exists():
        build_database(output_path=db_path)

    img = CameraCapture._load_image_file(image_path)
    solver = PlateSolver(db_path=db_path, fov_estimate=60.0, fov_max_error=6.0)
    res = solver.solve_image(img, threshold_sigma=threshold_sigma)
    print(f"\n=== Solve Result for {image_path} ({img.shape[1]}x{img.shape[0]}) ===")
    for k, v in res.items():
        if k != "extract_stats":
            print(f"  {k:<12}: {v}")
    print(f"  extract_stats: {res.get('extract_stats')}")
    return 0 if res["solved"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Test StarFinder offline 60° plate solver.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="Path to star DB .npz")
    parser.add_argument("--image", type=Path, default=None, help="Optional real sky image to solve")
    parser.add_argument("--sigma", type=float, default=6.0, help="Centroid detection threshold sigma")
    args = parser.parse_args()

    if args.image is not None:
        return run_image_solve(args.image, args.db, threshold_sigma=args.sigma)
    return run_synthetic_suite(args.db, threshold_sigma=args.sigma)


if __name__ == "__main__":
    sys.exit(main())
