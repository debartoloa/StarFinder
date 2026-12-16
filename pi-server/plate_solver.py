#!/usr/bin/env python3
"""
StarFinder v0.1.0 - Offline Plate Solver (60° FOV)

PiFinder-inspired 8-bit grayscale centroid extraction + fast attitude solving:
- Robust background estimation (median + MAD) and hot-pixel rejection.
- Sub-pixel intensity-weighted centroiding in pure NumPy.
- Strict FOV gate around 60.0° ± 6.0° (`fov_estimate=60.0`, `fov_max_error=6.0`,
  `match_max_error=0.005`, `solve_timeout=1000`).
- Automatic `tetra3.Tetra3` support if installed and a Tetra3 DB is provided,
  with seamless fallback to the built-in pure-NumPy geometric triangle-hash +
  Kabsch/SVD solver against `data/starfinder_fov60_m6.npz`.
- Lightweight scalar-first quaternion `AttitudeSmoother` (inspired by PiFinder's
  `imu_pi.py` double-cover handling) for jitter-free Push-To telemetry.
"""

from __future__ import annotations

import logging
import math
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger("starfinder.plate_solver")

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "starfinder_fov60.npz"


# ---------------------------------------------------------------------------
# Shared Celestial <-> Camera Attitude & Projection Utilities
# ---------------------------------------------------------------------------

def radec_to_unit_vector(ra_deg: float, dec_deg: float) -> np.ndarray:
    """Convert scalar RA/Dec (deg) to a 3D unit vector in J2000 equatorial frame."""
    ra = math.radians(ra_deg)
    dec = math.radians(dec_deg)
    c = math.cos(dec)
    return np.array([c * math.cos(ra), c * math.sin(ra), math.sin(dec)], dtype=np.float64)


def _zero_roll_basis(z_cam: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """
    Compute the right-handed camera (x0, y0) axes for roll = 0° given boresight z_cam:
      - z_cam: boresight pointing toward sky (+Z_cam)
      - y0: points South (image +Y / row increases downward, so -Y_cam points North)
      - x0: points West (image +X / col increases rightward when North is up)
    """
    north = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    if abs(float(np.dot(z_cam, north))) > 0.9995:
        # Near celestial poles, fall back to vernal equinox reference
        north = np.array([1.0, 0.0, 0.0], dtype=np.float64)

    north_proj = north - float(np.dot(north, z_cam)) * z_cam
    north_proj /= np.linalg.norm(north_proj)
    y0 = -north_proj
    x0 = np.cross(y0, z_cam)
    x0 /= np.linalg.norm(x0)
    return x0, y0


def radec_roll_to_matrix(ra_deg: float, dec_deg: float, roll_deg: float) -> np.ndarray:
    """
    Build 3x3 rotation matrix R mapping J2000 celestial unit vectors to camera frame:
        v_cam = R @ v_cel
    """
    z_cam = radec_to_unit_vector(ra_deg, dec_deg)
    x0, y0 = _zero_roll_basis(z_cam)
    r = math.radians(roll_deg)
    cr, sr = math.cos(r), math.sin(r)
    x_cam = cr * x0 + sr * y0
    y_cam = -sr * x0 + cr * y0
    return np.vstack((x_cam, y_cam, z_cam))


def matrix_to_radec_roll(R: np.ndarray) -> Tuple[float, float, float]:
    """Extract (ra_deg [0, 360), dec_deg [-90, 90], roll_deg [0, 360)) from R."""
    z_cam = R[2]
    z_cam = z_cam / np.linalg.norm(z_cam)
    ra_deg = math.degrees(math.atan2(float(z_cam[1]), float(z_cam[0]))) % 360.0
    dec_deg = math.degrees(math.asin(max(-1.0, min(1.0, float(z_cam[2])))))

    x0, y0 = _zero_roll_basis(z_cam)
    cos_r = float(np.dot(R[0], x0))
    sin_r = float(np.dot(R[0], y0))
    roll_deg = math.degrees(math.atan2(sin_r, cos_r)) % 360.0
    return ra_deg, dec_deg, roll_deg


def angular_separation_deg(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    """Great-circle angular distance between two (RA, Dec) coordinates in degrees."""
    v1 = radec_to_unit_vector(ra1, dec1)
    v2 = radec_to_unit_vector(ra2, dec2)
    return math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(v1, v2))))))


def roll_difference_deg(roll1: float, roll2: float) -> float:
    """Shortest signed/unsigned angular difference between two roll angles (deg)."""
    diff = (roll1 - roll2 + 180.0) % 360.0 - 180.0
    return abs(diff)


def project_stars_to_image(
    star_vecs: np.ndarray,
    ra_deg: float,
    dec_deg: float,
    roll_deg: float,
    width: int,
    height: int,
    fov_deg: float = 60.0,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Project (N, 3) celestial unit vectors onto a pinhole sensor of size (width, height).
    Returns (indices, x_px, y_px) for stars falling inside the image bounds.
    """
    R = radec_roll_to_matrix(ra_deg, dec_deg, roll_deg)
    v_cam = star_vecs @ R.T  # (N, 3)
    in_front = v_cam[:, 2] > 0.1
    if not np.any(in_front):
        return np.empty(0, dtype=np.int32), np.empty(0), np.empty(0)

    idx_front = np.where(in_front)[0]
    vc = v_cam[idx_front]
    major_dim = float(max(width, height))
    f_px = (major_dim * 0.5) / math.tan(math.radians(fov_deg) * 0.5)
    x = (width * 0.5) + f_px * (vc[:, 0] / vc[:, 2])
    y = (height * 0.5) + f_px * (vc[:, 1] / vc[:, 2])

    margin = 2.0
    inside = (x >= margin) & (x < width - margin) & (y >= margin) & (y < height - margin)
    return idx_front[inside], x[inside], y[inside]


def centroids_to_unit_vectors(
    centroids_xy: np.ndarray,
    width: int,
    height: int,
    fov_deg: float,
) -> np.ndarray:
    """Convert (N, 2) pixel centroids (x, y) to (N, 3) unit vectors in camera frame.

    Angular scale is always normalized against the major image axis (`max(width, height)`)
    so panoramic (21:9, 16:9), 4:3, square, and portrait frames map consistently to DB FOV.
    """
    major_dim = float(max(width, height))
    f_px = (major_dim * 0.5) / math.tan(math.radians(fov_deg) * 0.5)
    vx = (centroids_xy[:, 0] - width * 0.5) / f_px
    vy = (centroids_xy[:, 1] - height * 0.5) / f_px
    vz = np.ones_like(vx)
    vecs = np.column_stack((vx, vy, vz))
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    return vecs / np.maximum(norms, 1e-12)


# ---------------------------------------------------------------------------
# Quaternion Attitude Smoother (PiFinder imu_pi.py-inspired double-cover safe)
# ---------------------------------------------------------------------------

def matrix_to_quaternion(R: np.ndarray) -> np.ndarray:
    """Convert 3x3 rotation matrix to scalar-first unit quaternion [w, x, y, z]."""
    tr = float(R[0, 0] + R[1, 1] + R[2, 2])
    if tr > 0.0:
        s = math.sqrt(tr + 1.0) * 2.0
        w = 0.25 * s
        x = (R[2, 1] - R[1, 2]) / s
        y = (R[0, 2] - R[2, 0]) / s
        z = (R[1, 0] - R[0, 1]) / s
    elif R[0, 0] > R[1, 1] and R[0, 0] > R[2, 2]:
        s = math.sqrt(1.0 + R[0, 0] - R[1, 1] - R[2, 2]) * 2.0
        w = (R[2, 1] - R[1, 2]) / s
        x = 0.25 * s
        y = (R[0, 1] + R[1, 0]) / s
        z = (R[0, 2] + R[2, 0]) / s
    elif R[1, 1] > R[2, 2]:
        s = math.sqrt(1.0 + R[1, 1] - R[0, 0] - R[2, 2]) * 2.0
        w = (R[0, 2] - R[2, 0]) / s
        x = (R[0, 1] + R[1, 0]) / s
        y = 0.25 * s
        z = (R[1, 2] + R[2, 1]) / s
    else:
        s = math.sqrt(1.0 + R[2, 2] - R[0, 0] - R[1, 1]) * 2.0
        w = (R[1, 0] - R[0, 1]) / s
        x = (R[0, 2] + R[2, 0]) / s
        y = (R[1, 2] + R[2, 1]) / s
        z = 0.25 * s
    q = np.array([w, x, y, z], dtype=np.float64)
    return q / np.linalg.norm(q)


def quaternion_to_matrix(q: np.ndarray) -> np.ndarray:
    """Convert scalar-first unit quaternion [w, x, y, z] to 3x3 rotation matrix."""
    w, x, y, z = q / np.linalg.norm(q)
    return np.array(
        [
            [1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w)],
            [2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w)],
            [2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y)],
        ],
        dtype=np.float64,
    )


class AttitudeSmoother:
    """
    Lightweight scalar-first quaternion smoother with double-cover sign alignment
    and adaptive slew snap (keeps stationary Push-To readout steady without lag
    during fast telescope slews).
    """

    def __init__(self, alpha: float = 0.45, snap_threshold_deg: float = 3.0) -> None:
        self.alpha = float(np.clip(alpha, 0.05, 1.0))
        self.snap_threshold_rad = math.radians(snap_threshold_deg)
        self._q: Optional[np.ndarray] = None

    def reset(self) -> None:
        self._q = None

    def update(self, ra_deg: float, dec_deg: float, roll_deg: float) -> Tuple[float, float, float]:
        q_new = matrix_to_quaternion(radec_roll_to_matrix(ra_deg, dec_deg, roll_deg))
        if self._q is None:
            self._q = q_new
            return ra_deg, dec_deg, roll_deg

        # Handle quaternion double-cover (q and -q represent identical rotations)
        dot = float(np.dot(self._q, q_new))
        if dot < 0.0:
            q_new = -q_new
            dot = -dot

        dot = min(1.0, max(-1.0, dot))
        angle = 2.0 * math.acos(dot)
        if angle >= self.snap_threshold_rad or angle < 1e-6:
            self._q = q_new
        else:
            # SLERP blend
            sin_half = math.sin(angle * 0.5)
            if sin_half < 1e-6:
                q_blend = (1.0 - self.alpha) * self._q + self.alpha * q_new
            else:
                w0 = math.sin((1.0 - self.alpha) * angle * 0.5) / sin_half
                w1 = math.sin(self.alpha * angle * 0.5) / sin_half
                q_blend = w0 * self._q + w1 * q_new
            self._q = q_blend / np.linalg.norm(q_blend)

        return matrix_to_radec_roll(quaternion_to_matrix(self._q))


# ---------------------------------------------------------------------------
# 8-bit Grayscale Star Centroid Extractor (Pure NumPy, PSF & Hot-Pixel Filter)
# ---------------------------------------------------------------------------

def _gaussian_blur_2d(gray: np.ndarray, sigma: float = 1.1) -> np.ndarray:
    """Fast pure-NumPy separable 2D Gaussian filter to suppress JPEG/readout noise."""
    if sigma <= 0.0:
        return gray
    radius = max(1, int(math.ceil(2.5 * sigma)))
    xs = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (xs / float(sigma)) ** 2)
    kernel /= float(np.sum(kernel))

    h, w = gray.shape
    pad_x = np.pad(gray, ((0, 0), (radius, radius)), mode="edge")
    tmp = np.zeros_like(gray, dtype=np.float32)
    for i, coeff in enumerate(kernel):
        tmp += coeff * pad_x[:, i : i + w]

    pad_y = np.pad(tmp, ((radius, radius), (0, 0)), mode="edge")
    out = np.zeros_like(gray, dtype=np.float32)
    for i, coeff in enumerate(kernel):
        out += coeff * pad_y[i : i + h, :]
    return out


def extract_centroids(
    image: np.ndarray,
    threshold_sigma: float = 6.0,
    max_stars: int = 22,
    min_pixels: int = 4,
    min_neighbor_ratio: float = 0.22,
    window_radius: int = 3,
    min_separation_px: float = 6.0,
    psf_sigma: float = 1.1,
    max_eccentricity: float = 0.92,
) -> Tuple[np.ndarray, np.ndarray, Dict[str, float]]:
    """
    Extract sub-pixel star centroids from an 8-bit grayscale image.

    Applies a light separable Gaussian PSF filter (`psf_sigma ~ 1.0–1.2 px`) before
    local-peak detection to suppress JPEG compression noise and isolated 1-pixel spikes,
    rejects centroids with small area (`< min_pixels`) or high eccentricity, and sorts
    surviving stars by integrated flux descending.

    Returns:
        centroids_xy: (M, 2) float64 array of (x, y) sub-pixel coordinates,
                      sorted by total integrated flux descending.
        fluxes:       (M,) float64 array of background-subtracted star fluxes.
        stats:        dict with background, sigma, raw_peaks, rejected_hot_pixels.
    """
    if image.ndim == 3:
        # Convert RGB/BGR/YUV-like to grayscale luminance
        gray = image[:, :, 0].astype(np.float32)
    else:
        gray = image.astype(np.float32)

    h, w = gray.shape

    # Light Gaussian PSF smoothing before peak detection (anti-JPEG / hot-pixel noise)
    smooth = _gaussian_blur_2d(gray, sigma=psf_sigma)

    # Fast robust background & noise estimation on a 2x2 strided subsample
    sample = smooth[::2, ::2]
    bg_median = float(np.median(sample))
    mad = float(np.median(np.abs(sample - bg_median)))
    sigma_bg = max(1.4826 * mad, 1.0)
    thresh = bg_median + float(threshold_sigma) * sigma_bg

    raw_sample = gray[::2, ::2]
    raw_bg_median = float(np.median(raw_sample))
    raw_mad = float(np.median(np.abs(raw_sample - raw_bg_median)))
    raw_sigma_bg = max(1.4826 * raw_mad, 1.0)

    # Mask pixels above threshold (excluding border)
    pad = window_radius + 1
    inner = smooth[pad : h - pad, pad : w - pad]
    above = inner > thresh

    if not np.any(above):
        return (
            np.empty((0, 2), dtype=np.float64),
            np.empty(0, dtype=np.float64),
            {
                "bg_median": bg_median,
                "sigma_bg": sigma_bg,
                "raw_peaks": 0,
                "rejected_hot_pixels": 0,
            },
        )

    # 3x3 local maximum detection on Gaussian-filtered frame via pure-NumPy slicing
    is_peak = above.copy()
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            nbr = smooth[pad + dy : h - pad + dy, pad + dx : w - pad + dx]
            if dy < 0 or (dy == 0 and dx < 0):
                is_peak &= inner >= nbr
            else:
                is_peak &= inner > nbr

    ys, xs = np.where(is_peak)
    ys = ys + pad
    xs = xs + pad
    raw_peaks = len(xs)

    if raw_peaks == 0:
        return (
            np.empty((0, 2), dtype=np.float64),
            np.empty(0, dtype=np.float64),
            {
                "bg_median": bg_median,
                "sigma_bg": sigma_bg,
                "raw_peaks": 0,
                "rejected_hot_pixels": 0,
            },
        )

    # Sort candidate peaks by smoothed peak intensity descending (inspect top 150)
    peak_vals = smooth[ys, xs]
    order = np.argsort(peak_vals)[::-1][:150]
    ys = ys[order]
    xs = xs[order]

    rejected_hot = 0
    candidates: List[Tuple[float, float, float]] = []
    r = window_radius
    grid_rel = np.arange(-r, r + 1, dtype=np.float64)
    gx_rel, gy_rel = np.meshgrid(grid_rel, grid_rel)
    area_thresh = max(2.0 * sigma_bg, 0.35 * (thresh - bg_median))

    for py, px in zip(ys, xs):
        smooth_patch = smooth[py - r : py + r + 1, px - r : px + r + 1] - bg_median
        peak_net = float(smooth_patch[r, r])
        if peak_net <= 0.0:
            continue

        # 1) Isolated 1-pixel hot-pixel / JPEG spike rejection on raw unsmoothed patch
        raw_patch = gray[py - r : py + r + 1, px - r : px + r + 1] - raw_bg_median
        raw_core3 = raw_patch[r - 1 : r + 2, r - 1 : r + 2]
        local_idx = int(np.argmax(raw_core3))
        ry, rx = divmod(local_idx, 3)
        ry_p = r - 1 + ry
        rx_p = r - 1 + rx
        raw_peak = float(raw_patch[ry_p, rx_p])
        if raw_peak <= 0.0:
            rejected_hot += 1
            continue
        n4_raw = (
            max(0.0, float(raw_patch[ry_p - 1, rx_p]))
            + max(0.0, float(raw_patch[ry_p + 1, rx_p]))
            + max(0.0, float(raw_patch[ry_p, rx_p - 1]))
            + max(0.0, float(raw_patch[ry_p, rx_p + 1]))
        )
        raw_above = int(np.sum(raw_core3 > max(2.0 * raw_sigma_bg, 0.25 * raw_peak)))
        if raw_above < 2 or (n4_raw / raw_peak) < min_neighbor_ratio:
            rejected_hot += 1
            continue

        # 2) Minimum PSF footprint area (>= min_pixels, default 4 px)
        n_area = int(np.sum(smooth_patch > area_thresh))
        if n_area < min_pixels:
            rejected_hot += 1
            continue

        # 3) Background-subtracted positive weights & integrated flux
        weights = np.maximum(smooth_patch - 1.5 * sigma_bg, 0.0)
        flux = float(np.sum(weights))
        if flux <= 0.0:
            continue

        dx_c = float(np.sum(weights * gx_rel) / flux)
        dy_c = float(np.sum(weights * gy_rel) / flux)
        cx = float(px) + dx_c
        cy = float(py) + dy_c

        # 4) Second-moment PSF eccentricity filter (rejects streaks / block-edge artifacts)
        w_norm = weights / flux
        dx_m = gx_rel - dx_c
        dy_m = gy_rel - dy_c
        m_xx = float(np.sum(w_norm * dx_m * dx_m))
        m_yy = float(np.sum(w_norm * dy_m * dy_m))
        m_xy = float(np.sum(w_norm * dx_m * dy_m))
        tr = m_xx + m_yy
        disc = math.sqrt(max(0.0, (m_xx - m_yy) ** 2 + 4.0 * m_xy * m_xy))
        lam1 = 0.5 * (tr + disc)
        lam2 = max(0.0, 0.5 * (tr - disc))
        if lam1 > 1e-6:
            ecc = math.sqrt(max(0.0, 1.0 - (lam2 / lam1)))
            if ecc > max_eccentricity:
                rejected_hot += 1
                continue

        # Suppress duplicate detections within min_separation_px
        too_close = False
        for ex, ey, _ in candidates:
            if (cx - ex) ** 2 + (cy - ey) ** 2 < min_separation_px ** 2:
                too_close = True
                break
        if not too_close:
            candidates.append((cx, cy, flux))

    # Sort final centroids by integrated flux descending
    candidates.sort(key=lambda c: c[2], reverse=True)
    candidates = candidates[:max_stars]

    if not candidates:
        return (
            np.empty((0, 2), dtype=np.float64),
            np.empty(0, dtype=np.float64),
            {
                "bg_median": bg_median,
                "sigma_bg": sigma_bg,
                "raw_peaks": raw_peaks,
                "rejected_hot_pixels": rejected_hot,
            },
        )

    centroids_xy = np.array([[c[0], c[1]] for c in candidates], dtype=np.float64)
    fluxes = np.array([c[2] for c in candidates], dtype=np.float64)
    return (
        centroids_xy,
        fluxes,
        {
            "bg_median": bg_median,
            "sigma_bg": sigma_bg,
            "raw_peaks": raw_peaks,
            "rejected_hot_pixels": rejected_hot,
        },
    )


# ---------------------------------------------------------------------------
# Kabsch / SVD Attitude Estimation
# ---------------------------------------------------------------------------

def kabsch_rotation(v_cat: np.ndarray, v_cam: np.ndarray) -> np.ndarray:
    """
    Compute optimal proper rotation matrix R (det(R) = +1) minimizing
    sum || R @ v_cat[i] - v_cam[i] ||^2.
    """
    H = v_cam.T @ v_cat
    U, _, Vt = np.linalg.svd(H)
    R = U @ Vt
    if np.linalg.det(R) < 0.0:
        U[:, -1] *= -1.0
        R = U @ Vt
    return R


# ---------------------------------------------------------------------------
# Main PlateSolver Class
# ---------------------------------------------------------------------------

class PlateSolver:
    """
    Offline 60° FOV plate solver supporting both native `tetra3` (if installed
    and a Tetra3 DB is loaded) and the built-in pure-NumPy geometric solver.
    """

    def __init__(
        self,
        db_path: Path | str = DEFAULT_DB_PATH,
        fov_estimate: float = 60.0,
        fov_max_error: float = 6.0,
        match_max_error: float = 0.005,
        solve_timeout: float = 12000.0,
        enable_smoothing: bool = False,
        min_inliers: int = 5,
        max_stars: int = 22,
        five_inlier_max_rmse_deg: float = 0.30,
    ) -> None:
        self.db_path = Path(db_path)
        self.fov_estimate = float(fov_estimate)
        self.fov_max_error = float(fov_max_error)
        self.match_max_error = float(match_max_error)
        self.solve_timeout = float(solve_timeout)  # milliseconds
        self.min_inliers = max(4, int(min_inliers))
        self.max_stars = max(self.min_inliers, min(22, int(max_stars)))
        self.five_inlier_max_rmse_deg = float(five_inlier_max_rmse_deg)
        self.smoother = AttitudeSmoother() if enable_smoothing else None

        self._backend = "numpy"
        self._tetra3 = None

        # Pure-NumPy DB arrays
        self.star_vecs: np.ndarray = np.empty((0, 3), dtype=np.float64)
        self.star_ra_deg: np.ndarray = np.empty(0, dtype=np.float64)
        self.star_dec_deg: np.ndarray = np.empty(0, dtype=np.float64)
        self.star_vmag: np.ndarray = np.empty(0, dtype=np.float32)
        self.star_name: np.ndarray = np.empty(0, dtype=np.str_)
        self.tri_indices: np.ndarray = np.empty((0, 3), dtype=np.uint16)
        self.tri_r1: np.ndarray = np.empty(0, dtype=np.float32)
        self.tri_r2: np.ndarray = np.empty(0, dtype=np.float32)
        self.tri_dmax: np.ndarray = np.empty(0, dtype=np.float32)
        self.bucket_offsets: np.ndarray = np.empty(0, dtype=np.int32)
        self.hash_bins: int = 100

        self._load_database()

    def _load_database(self) -> None:
        if not self.db_path.exists():
            raise FileNotFoundError(
                f"Star database not found at {self.db_path}. Run `python build_db.py` first."
            )

        data = np.load(self.db_path, allow_pickle=False)
        db_format = str(data["db_format"]) if "db_format" in data else "tetra3"

        if db_format == "starfinder_tri_v1":
            self._backend = "numpy"
            self.star_vecs = data["star_vecs"].astype(np.float64)
            self.star_ra_deg = data["star_ra_deg"].astype(np.float64)
            self.star_dec_deg = data["star_dec_deg"].astype(np.float64)
            self.star_vmag = data["star_vmag"].astype(np.float32)
            self.star_name = data["star_name"]
            self.tri_indices = data["tri_indices"]
            self.tri_r1 = data["tri_r1"]
            self.tri_r2 = data["tri_r2"]
            self.tri_dmax = data["tri_dmax"]
            self.bucket_offsets = data["bucket_offsets"]
            self.hash_bins = int(data["hash_bins"])
            logger.info(
                "Loaded StarFinder DB %s (%d stars, %d triangles, backend=numpy)",
                self.db_path.name,
                len(self.star_vecs),
                len(self.tri_indices),
            )
            return

        # Attempt native Tetra3 backend if a Tetra3 DB was supplied
        try:
            import tetra3  # type: ignore

            self._tetra3 = tetra3.Tetra3(load_database=str(self.db_path))
            self._backend = "tetra3"
            logger.info("Loaded native Tetra3 DB %s (backend=tetra3)", self.db_path.name)
        except Exception as exc:
            raise RuntimeError(
                f"Database {self.db_path} is not StarFinder format and tetra3 failed to load: {exc}"
            ) from exc

    def solve_image(
        self,
        image: np.ndarray,
        threshold_sigma: float = 6.0,
        fov_estimate: Optional[float] = None,
        include_debug: bool = False,
        solve_timeout: Optional[float] = None,
        imu_stable: bool = True,
    ) -> Dict[str, object]:
        """
        Extract centroids from an 8-bit grayscale frame and plate-solve its attitude.

        Returns a dict containing:
            solved (bool), RA, Dec, Roll, Matches, RMSE, FOV,
            Stars, T_extract (ms), T_solve (ms), error (Optional[str])
            and optionally `solver_debug` when `include_debug=True`.
        """
        t_ext0 = time.perf_counter()
        centroids_xy, fluxes, ext_stats = extract_centroids(
            image, threshold_sigma=threshold_sigma, max_stars=self.max_stars
        )
        t_extract_ms = (time.perf_counter() - t_ext0) * 1000.0
        h, w = image.shape[:2]
        n_stars = len(centroids_xy)

        detected_stars_dbg = (
            [
                {
                    "x": round(float(centroids_xy[i, 0]) / max(1.0, float(w)), 4),
                    "y": round(float(centroids_xy[i, 1]) / max(1.0, float(h)), 4),
                    "flux": round(float(fluxes[i]), 1),
                }
                for i in range(n_stars)
            ]
            if include_debug
            else None
        )

        if n_stars < self.min_inliers:
            err_msg = f"Too few stars detected ({n_stars} < {self.min_inliers} required); adjust exposure/gain/threshold"
            out: Dict[str, object] = {
                "solved": False,
                "RA": None,
                "Dec": None,
                "Roll": None,
                "Matches": 0,
                "RMSE": None,
                "FOV": None,
                "Stars": n_stars,
                "T_extract": round(t_extract_ms, 2),
                "T_solve": 0.0,
                "error": err_msg,
                "extract_stats": ext_stats,
            }
            if include_debug:
                out["solver_debug"] = {
                    "detected_stars": detected_stars_dbg,
                    "matched_stars": [],
                    "matched_asterisms": [],
                    "reasoning_steps": {
                        "status": "POCHE_STELLE",
                        "detected_count": n_stars,
                        "candidates_tested": 0,
                        "inliers": 0,
                        "min_inliers": self.min_inliers,
                        "rmse_arcmin": None,
                        "extract_ms": round(t_extract_ms, 1),
                        "solve_ms": 0.0,
                        "reason": f"Poche stelle estratte ({n_stars}/{self.min_inliers}): aumenta esposizione o gain.",
                    },
                }
            return out

        fov_est = float(fov_estimate if fov_estimate is not None else self.fov_estimate)
        eff_timeout = float(solve_timeout if solve_timeout is not None else self.solve_timeout)

        if self._backend == "tetra3" and self._tetra3 is not None:
            return self._solve_with_tetra3(
                centroids_xy,
                (h, w),
                fov_est,
                t_extract_ms,
                n_stars,
                ext_stats,
                include_debug=include_debug,
                detected_stars_dbg=detected_stars_dbg,
                solve_timeout=eff_timeout,
                imu_stable=imu_stable,
            )

        return self._solve_with_numpy(
            centroids_xy,
            (h, w),
            fov_est,
            t_extract_ms,
            n_stars,
            ext_stats,
            include_debug=include_debug,
            detected_stars_dbg=detected_stars_dbg,
            solve_timeout=eff_timeout,
            imu_stable=imu_stable,
        )

    def _solve_with_tetra3(
        self,
        centroids_xy: np.ndarray,
        size_hw: Tuple[int, int],
        fov_est: float,
        t_extract_ms: float,
        n_stars: int,
        ext_stats: Dict[str, float],
        include_debug: bool = False,
        detected_stars_dbg: Optional[List[Dict[str, float]]] = None,
        solve_timeout: Optional[float] = None,
        imu_stable: bool = True,
    ) -> Dict[str, object]:
        t0 = time.perf_counter()
        eff_timeout = float(solve_timeout if solve_timeout is not None else self.solve_timeout)
        # Tetra3 expects (y, x) centroids sorted by brightness (flux descending);
        # cap to top 20 brightest stars so faint background stars don't stall pattern search
        centroids_yx = centroids_xy[: min(self.max_stars, 20), ::-1]
        res = self._tetra3.solve_from_centroids(
            star_centroids=centroids_yx,
            size=size_hw,
            fov_estimate=fov_est,
            fov_max_error=self.fov_max_error,
            match_max_error=self.match_max_error,
            solve_timeout=eff_timeout,
        )
        t_solve_ms = (time.perf_counter() - t0) * 1000.0

        matches = int(res.get("Matches") or 0)
        raw_solved = res.get("RA") is not None
        rmse_val = float(res["RMSE"]) if res.get("RMSE") is not None else None
        rmse_deg = (rmse_val / 3600.0) if rmse_val is not None else None
        if raw_solved and matches >= self.min_inliers:
            if matches == 5:
                solved = bool(imu_stable) and (rmse_deg is None or rmse_deg < self.five_inlier_max_rmse_deg)
            else:
                solved = True
        else:
            solved = False
        ra = float(res["RA"]) if solved else None
        dec = float(res["Dec"]) if solved else None
        roll = float(res["Roll"]) % 360.0 if solved else None

        if solved and self.smoother is not None:
            ra, dec, roll = self.smoother.update(ra, dec, roll)

        err_msg = None
        if not raw_solved:
            err_msg = "Tetra3 failed to match star pattern"
        elif not solved:
            err_msg = f"Low confidence Tetra3 match ({matches} < {self.min_inliers} inliers)"
        out: Dict[str, object] = {
            "solved": solved,
            "RA": ra,
            "Dec": dec,
            "Roll": roll,
            "Matches": matches,
            "RMSE": rmse_val,
            "FOV": float(res["FOV"]) if res.get("FOV") is not None else None,
            "Stars": n_stars,
            "T_extract": round(t_extract_ms, 2),
            "T_solve": round(t_solve_ms, 2),
            "error": err_msg,
            "extract_stats": ext_stats,
        }
        if include_debug:
            det_list = detected_stars_dbg or []
            matched_list = det_list[:matches] if solved else []
            asterisms = []
            if len(matched_list) >= 3:
                asterisms.append([matched_list[0], matched_list[1], matched_list[2]])
                if len(matched_list) >= 6:
                    asterisms.append([matched_list[3], matched_list[4], matched_list[5]])
            out["solver_debug"] = {
                "detected_stars": det_list,
                "matched_stars": [
                    {"x": s["x"], "y": s["y"], "name": f"Star #{idx + 1}"}
                    for idx, s in enumerate(matched_list)
                ],
                "matched_asterisms": asterisms,
                "reasoning_steps": {
                    "status": "SOLVED" if solved else ("LOW_CONFIDENCE" if raw_solved else "NO_MATCH"),
                    "detected_count": n_stars,
                    "candidates_tested": 1,
                    "inliers": matches,
                    "min_inliers": self.min_inliers,
                    "rmse_arcmin": round(rmse_val / 60.0, 2) if rmse_val is not None else None,
                    "extract_ms": round(t_extract_ms, 1),
                    "solve_ms": round(t_solve_ms, 1),
                    "reason": "Soluzione Tetra3 confermata." if solved else (err_msg or "Nessun match Tetra3."),
                },
            }
        return out

    def _verify_hypothesis(
        self,
        R: np.ndarray,
        cam_vecs: np.ndarray,
        centroids_xy: np.ndarray,
        width: int,
        height: int,
        fov_est: float,
        match_tol_deg: float = 0.45,
    ) -> Tuple[int, float, np.ndarray, np.ndarray, np.ndarray, float]:
        """
        Verify rotation matrix R against all detected centroids and refine both R and FOV.
        Returns (num_matches, rmse_deg, R_refined, matched_cat_idx, matched_det_idx, fov_refined).
        """
        # Rotate catalog stars into camera frame (only those within FOV cone)
        z_cam = R[2]
        cos_cone = math.cos(math.radians(fov_est * 0.75))
        cand_mask = (self.star_vecs @ z_cam) > cos_cone
        cand_idx = np.where(cand_mask)[0]
        if len(cand_idx) < 4:
            return 0, 999.0, R, np.empty(0, dtype=np.int32), np.empty(0, dtype=np.int32), fov_est

        cat_in_cam = self.star_vecs[cand_idx] @ R.T  # (K, 3)

        # Match each detected star to its closest catalog star in angular distance
        cos_tol = math.cos(math.radians(match_tol_deg))
        sim = cam_vecs @ cat_in_cam.T  # (M, K)
        best_k = np.argmax(sim, axis=1)
        best_cos = sim[np.arange(len(cam_vecs)), best_k]

        matched_det = np.where(best_cos >= cos_tol)[0]
        if len(matched_det) < 4:
            return len(matched_det), 999.0, R, np.empty(0, dtype=np.int32), np.empty(0, dtype=np.int32), fov_est

        # Ensure 1-to-1 catalog star assignment (keep strongest match per catalog star)
        used_cat: Dict[int, Tuple[int, float]] = {}
        for di in matched_det:
            ci = int(cand_idx[best_k[di]])
            score = float(best_cos[di])
            if ci not in used_cat or score > used_cat[ci][1]:
                used_cat[ci] = (int(di), score)

        if len(used_cat) < 4:
            return len(used_cat), 999.0, R, np.empty(0, dtype=np.int32), np.empty(0, dtype=np.int32), fov_est

        cat_ids = np.array(list(used_cat.keys()), dtype=np.int32)
        det_ids = np.array([v[0] for v in used_cat.values()], dtype=np.int32)

        # Refine R via Kabsch over all inlier pairs
        R_ref = kabsch_rotation(self.star_vecs[cat_ids], cam_vecs[det_ids])

        # Refine FOV (focal length) via least-squares on projected radial coordinates
        cat_cam_ref = self.star_vecs[cat_ids] @ R_ref.T
        valid_z = cat_cam_ref[:, 2] > 0.2
        fov_ref = fov_est
        if np.sum(valid_z) >= 4:
            rx_cat = cat_cam_ref[valid_z, 0] / cat_cam_ref[valid_z, 2]
            ry_cat = cat_cam_ref[valid_z, 1] / cat_cam_ref[valid_z, 2]
            dx_px = centroids_xy[det_ids[valid_z], 0] - width * 0.5
            dy_px = centroids_xy[det_ids[valid_z], 1] - height * 0.5
            denom = float(np.sum(rx_cat * rx_cat + ry_cat * ry_cat))
            if denom > 1e-6:
                f_opt = float(np.sum(dx_px * rx_cat + dy_px * ry_cat)) / denom
                if f_opt > 10.0:
                    major_dim = float(max(width, height))
                    fov_ref = math.degrees(2.0 * math.atan((major_dim * 0.5) / f_opt))
                    # Re-estimate R with refined FOV camera vectors
                    cam_vecs_ref = centroids_to_unit_vectors(
                        centroids_xy[det_ids], width, height, fov_ref
                    )
                    R_ref = kabsch_rotation(self.star_vecs[cat_ids], cam_vecs_ref)
                    dots = np.clip(
                        np.sum((self.star_vecs[cat_ids] @ R_ref.T) * cam_vecs_ref, axis=1),
                        -1.0,
                        1.0,
                    )
                    errs_deg = np.rad2deg(np.arccos(dots))
                    rmse_deg = float(np.sqrt(np.mean(errs_deg ** 2)))
                    return len(cat_ids), rmse_deg, R_ref, cat_ids, det_ids, fov_ref

        dots = np.clip(
            np.sum((self.star_vecs[cat_ids] @ R_ref.T) * cam_vecs[det_ids], axis=1),
            -1.0,
            1.0,
        )
        errs_deg = np.rad2deg(np.arccos(dots))
        rmse_deg = float(np.sqrt(np.mean(errs_deg ** 2)))
        return len(cat_ids), rmse_deg, R_ref, cat_ids, det_ids, fov_ref

    def _solve_with_numpy(
        self,
        centroids_xy: np.ndarray,
        size_hw: Tuple[int, int],
        fov_est: float,
        t_extract_ms: float,
        n_stars: int,
        ext_stats: Dict[str, float],
        include_debug: bool = False,
        detected_stars_dbg: Optional[List[Dict[str, float]]] = None,
        solve_timeout: Optional[float] = None,
        imu_stable: bool = True,
    ) -> Dict[str, object]:
        t0 = time.perf_counter()
        eff_timeout = float(solve_timeout if solve_timeout is not None else self.solve_timeout)
        h, w = size_hw
        # Cap centroids sent to matcher to the brightest self.max_stars (20-22)
        centroids_xy = centroids_xy[: self.max_stars]
        cam_vecs = centroids_to_unit_vectors(centroids_xy, w, h, fov_est)

        # Use brightest M stars to form query triangles
        m = min(len(cam_vecs), 14)
        sub_vecs = cam_vecs[:m]
        dots_mat = np.clip(sub_vecs @ sub_vecs.T, -1.0, 1.0)
        ang_mat = np.arccos(dots_mat)

        # Tolerance for ratio matching & FOV gate scale
        ratio_tol = max(self.match_max_error * 2.5, 0.012)
        dmax_rel_tol = (self.fov_max_error / max(fov_est, 1.0)) + 0.04
        min_sep = math.radians(max(1.2, min(2.8, fov_est * 0.045)))
        max_sep = math.radians(min(58.0, max(25.0, fov_est * 0.85)))
        bins = self.hash_bins
        bin_radius = max(1, int(math.ceil(ratio_tol * bins)))

        best_matches = 0
        best_rmse = 999.0
        best_R: Optional[np.ndarray] = None
        best_fov = fov_est
        best_cat_ids = np.empty(0, dtype=np.int32)
        best_det_ids = np.empty(0, dtype=np.int32)
        best_tri_det: Optional[Tuple[int, int, int]] = None
        candidates_tested = 0
        timed_out = False
        early_exit = False
        allow_five = bool(imu_stable) and self.min_inliers <= 5

        # Iterate query triangles in strict brightness-rank order:
        # test all triangles among the top 3, 4, 5, 6... brightest centroids first
        # (prevents faint background stars from delaying or drowning bright constellation patterns)
        for c in range(2, m):
            if (time.perf_counter() - t0) * 1000.0 > eff_timeout:
                timed_out = True
                break
            for a in range(c):
                d_ac = float(ang_mat[a, c])
                if d_ac < min_sep or d_ac > max_sep:
                    continue
                for b in range(a + 1, c):
                    if (time.perf_counter() - t0) * 1000.0 > eff_timeout:
                        timed_out = True
                        break

                    d_ab = float(ang_mat[a, b])
                    d_bc = float(ang_mat[b, c])
                    if (
                        d_ab < min_sep
                        or d_ab > max_sep
                        or d_bc < min_sep
                        or d_bc > max_sep
                    ):
                        continue

                    # Canonical vertex order opposite (d_min, d_mid, d_max)
                    pairs = sorted([(d_bc, a), (d_ac, b), (d_ab, c)], key=lambda x: x[0])
                    d_min, ia = pairs[0]
                    d_mid, ib = pairs[1]
                    d_max, ic = pairs[2]

                    # Skip near-collinear triangles
                    cos_t = max(
                        -1.0,
                        min(1.0, (d_min * d_min + d_mid * d_mid - d_max * d_max) / (2.0 * d_min * d_mid)),
                    )
                    if math.sqrt(max(0.0, 1.0 - cos_t * cos_t)) < 0.18:
                        continue

                    r1 = d_min / d_max
                    r2 = d_mid / d_max
                    b1_c = int(min(bins - 1, max(0, r1 * bins)))
                    b2_c = int(min(bins - 1, max(0, r2 * bins)))

                    img_tri_vecs = np.vstack((sub_vecs[ia], sub_vecs[ib], sub_vecs[ic]))

                    # Query neighboring 2D hash buckets
                    for db1 in range(max(0, b1_c - bin_radius), min(bins, b1_c + bin_radius + 1)):
                        row_off = db1 * bins
                        for db2 in range(
                            max(0, b2_c - bin_radius), min(bins, b2_c + bin_radius + 1)
                        ):
                            b_idx = row_off + db2
                            start = int(self.bucket_offsets[b_idx])
                            end = int(self.bucket_offsets[b_idx + 1])
                            if start == end:
                                continue

                            cand_r1 = self.tri_r1[start:end]
                            cand_r2 = self.tri_r2[start:end]
                            cand_dmax = self.tri_dmax[start:end]

                            mask = (
                                (np.abs(cand_r1 - r1) <= ratio_tol)
                                & (np.abs(cand_r2 - r2) <= ratio_tol)
                                & (np.abs(cand_dmax - d_max) <= d_max * dmax_rel_tol)
                            )
                            if not np.any(mask):
                                continue

                            local_hits = np.where(mask)[0]
                            for lh in local_hits:
                                if (candidates_tested & 31) == 0 and (time.perf_counter() - t0) * 1000.0 > eff_timeout:
                                    timed_out = True
                                    break
                                ti = start + int(lh)
                                c0, c1, c2 = self.tri_indices[ti]
                                cat_tri_vecs = self.star_vecs[[c0, c1, c2]]

                                R_cand = kabsch_rotation(cat_tri_vecs, img_tri_vecs)

                                # Quick 3-star residual check before full-frame verification
                                pred = cat_tri_vecs @ R_cand.T
                                res_dots = np.sum(pred * img_tri_vecs, axis=1)
                                if np.min(res_dots) < 0.9994:  # ~2.0° loose gate (handles FOV offset)
                                    continue

                                candidates_tested += 1
                                n_match, rmse_deg, R_ref, cat_ids, det_ids, fov_ref = self._verify_hypothesis(
                                    R_cand, cam_vecs, centroids_xy, w, h, fov_est
                                )

                                # Enforce strict FOV gate
                                if abs(fov_ref - self.fov_estimate) > self.fov_max_error:
                                    continue

                                if n_match > best_matches or (
                                    n_match == best_matches and rmse_deg < best_rmse
                                ):
                                    best_matches = n_match
                                    best_rmse = rmse_deg
                                    best_R = R_ref
                                    best_fov = fov_ref
                                    best_cat_ids = cat_ids
                                    best_det_ids = det_ids
                                    best_tri_det = (ia, ib, ic)

                                    # Fast early exit on high-confidence solution (including tight 5-inlier match when IMU is stable)
                                    if (
                                        (best_matches >= 7 and best_rmse < 0.25)
                                        or (best_matches >= 6 and best_rmse < 0.18)
                                        or (allow_five and best_matches >= 5 and best_rmse < self.five_inlier_max_rmse_deg)
                                    ):
                                        early_exit = True
                                        break
                            if timed_out or early_exit:
                                break
                        if timed_out or early_exit:
                            break
                    if timed_out or early_exit:
                        break
                if timed_out or early_exit:
                    break
            if timed_out or early_exit:
                break

        t_solve_ms = (time.perf_counter() - t0) * 1000.0
        if best_R is not None and best_matches >= self.min_inliers:
            if best_matches == 5:
                solved = allow_five and best_rmse < self.five_inlier_max_rmse_deg
            else:
                solved = best_rmse < 0.6
        else:
            solved = False

        def _build_debug(is_solved: bool, err_reason: Optional[str]) -> Dict[str, object]:
            det_list = detected_stars_dbg or []
            matched_list = []
            if is_solved and len(best_det_ids) > 0:
                for ci, di in zip(best_cat_ids, best_det_ids):
                    ci_i, di_i = int(ci), int(di)
                    if 0 <= di_i < len(centroids_xy):
                        name = str(self.star_name[ci_i]) if ci_i < len(self.star_name) else f"HIP #{ci_i}"
                        matched_list.append(
                            {
                                "x": round(float(centroids_xy[di_i, 0]) / max(1.0, float(w)), 4),
                                "y": round(float(centroids_xy[di_i, 1]) / max(1.0, float(h)), 4),
                                "name": name,
                                "det_idx": di_i,
                            }
                        )
            asterisms = []
            if is_solved:
                if best_tri_det is not None and all(0 <= idx < len(centroids_xy) for idx in best_tri_det):
                    asterisms.append(
                        [
                            {
                                "x": round(float(centroids_xy[idx, 0]) / max(1.0, float(w)), 4),
                                "y": round(float(centroids_xy[idx, 1]) / max(1.0, float(h)), 4),
                            }
                            for idx in best_tri_det
                        ]
                    )
                if len(matched_list) >= 6:
                    asterisms.append(
                        [
                            {"x": matched_list[k]["x"], "y": matched_list[k]["y"]}
                            for k in (0, 2, 4)
                        ]
                    )
            return {
                "detected_stars": det_list,
                "matched_stars": matched_list,
                "matched_asterisms": asterisms,
                "reasoning_steps": {
                    "status": "SOLVED" if is_solved else ("TIMEOUT" if timed_out else "NO_MATCH"),
                    "detected_count": n_stars,
                    "candidates_tested": candidates_tested,
                    "inliers": int(best_matches),
                    "min_inliers": self.min_inliers,
                    "rmse_arcmin": round(best_rmse * 60.0, 2) if is_solved and best_rmse < 900.0 else None,
                    "extract_ms": round(t_extract_ms, 1),
                    "solve_ms": round(t_solve_ms, 1),
                    "reason": (
                        f"Match confermato ({best_matches} inliers, RMSE {best_rmse * 60.0:.1f}')."
                        if is_solved
                        else (err_reason or "Nessun pattern geometrico confermato.")
                    ),
                },
            }

        if not solved:
            reason = (
                f"Solve timeout ({eff_timeout:.0f} ms)"
                if timed_out
                else (
                    f"No valid {self.fov_estimate:.0f}° FOV match found "
                    f"(stars={n_stars}, best_matches={best_matches}/{self.min_inliers})"
                )
            )
            out_fail: Dict[str, object] = {
                "solved": False,
                "RA": None,
                "Dec": None,
                "Roll": None,
                "Matches": best_matches,
                "RMSE": None,
                "FOV": None,
                "Stars": n_stars,
                "T_extract": round(t_extract_ms, 2),
                "T_solve": round(t_solve_ms, 2),
                "error": reason,
                "extract_stats": ext_stats,
            }
            if include_debug:
                out_fail["solver_debug"] = _build_debug(False, reason)
            return out_fail

        ra, dec, roll = matrix_to_radec_roll(best_R)
        if self.smoother is not None:
            ra, dec, roll = self.smoother.update(ra, dec, roll)

        out_ok: Dict[str, object] = {
            "solved": True,
            "RA": round(ra, 5),
            "Dec": round(dec, 5),
            "Roll": round(roll, 3),
            "Matches": int(best_matches),
            "RMSE": round(best_rmse, 4),
            "FOV": round(best_fov, 3),
            "Stars": n_stars,
            "T_extract": round(t_extract_ms, 2),
            "T_solve": round(t_solve_ms, 2),
            "error": None,
            "extract_stats": ext_stats,
        }
        if include_debug:
            out_ok["solver_debug"] = _build_debug(True, None)
        return out_ok
