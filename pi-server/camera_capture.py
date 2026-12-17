#!/usr/bin/env python3
"""
StarFinder v0.1.0 - Camera Capture & Synthetic Night-Sky Renderer

Captures 8-bit grayscale frames (640x480 uint8) for plate solving:
1. Primary hardware backend: `picamera2` on Raspberry Pi (Waveshare OV5647 5MP NoIR).
2. Secondary fallback: OpenCV (`cv2.VideoCapture` or static image file) if available.
3. Built-in synthetic night-sky starfield renderer (`--simulate` or headless/no-camera):
   renders real J2000 catalog stars from `data/starfinder_fov60_m6.npz` at a
   configurable (RA, Dec, Roll) with Gaussian PSF, background sky glow, sensor
   noise, and single-pixel hot pixels scaled by `exposure_ms` and `gain`.

Implements an explicit Finite State Machine (`CameraState`).
"""

from __future__ import annotations

import io
import logging
import math
import time
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np

from plate_solver import DEFAULT_DB_PATH, project_stars_to_image

logger = logging.getLogger("starfinder.camera")


class CameraState(str, Enum):
    INIT = "INIT"
    READY = "READY"
    CAPTURING = "CAPTURING"
    SIMULATING = "SIMULATING"
    ERROR = "ERROR"


_ALLOWED_TRANSITIONS = {
    CameraState.INIT: {CameraState.READY, CameraState.SIMULATING, CameraState.ERROR},
    CameraState.READY: {CameraState.CAPTURING, CameraState.SIMULATING, CameraState.ERROR, CameraState.INIT},
    CameraState.CAPTURING: {CameraState.READY, CameraState.ERROR},
    CameraState.SIMULATING: {CameraState.SIMULATING, CameraState.READY, CameraState.ERROR},
    CameraState.ERROR: {CameraState.INIT, CameraState.SIMULATING, CameraState.READY},
}


def clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


class SyntheticSkyRenderer:
    """
    Renders realistic 8-bit grayscale 60° FOV starfield frames from the offline
    J2000 star catalog (.npz) with Gaussian PSF, sky glow, noise, and hot pixels.
    """

    def __init__(
        self,
        db_path: Path | str = DEFAULT_DB_PATH,
        width: int = 640,
        height: int = 480,
        fov_deg: float = 60.0,
        seed: Optional[int] = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.width = int(width)
        self.height = int(height)
        self.fov_deg = float(fov_deg)
        self.rng = np.random.default_rng(seed)

        if not self.db_path.exists():
            raise FileNotFoundError(
                f"Catalog DB not found at {self.db_path}. Run `python build_db.py` first."
            )
        data = np.load(self.db_path, allow_pickle=False)
        if "star_vecs" in data and "star_vmag" in data:
            self.star_vecs = data["star_vecs"].astype(np.float64)
            self.star_vmag = data["star_vmag"].astype(np.float64)
        elif "star_table" in data:
            # Native Tetra3 database format: star_table[:, 0]=RA(rad), [:, 1]=Dec(rad), [:, -1]=mag
            st = data["star_table"]
            ra = st[:, 0].astype(np.float64)
            dec = st[:, 1].astype(np.float64)
            c = np.cos(dec)
            self.star_vecs = np.column_stack((c * np.cos(ra), c * np.sin(ra), np.sin(dec)))
            self.star_vmag = st[:, -1].astype(np.float64)
        else:
            from build_db import BRIGHT_STARS_J2000, deduplicate_catalog, radec_to_unit_vectors

            _, _, ra_deg, dec_deg, vmag = deduplicate_catalog(BRIGHT_STARS_J2000)
            self.star_vecs = radec_to_unit_vectors(ra_deg, dec_deg)
            self.star_vmag = vmag.astype(np.float64)

        # Pre-generate a fixed set of sensor hot-pixel coordinates (OV5647 realism)
        self.num_hot_pixels = 25
        self._hot_y = self.rng.integers(5, self.height - 5, size=self.num_hot_pixels)
        self._hot_x = self.rng.integers(5, self.width - 5, size=self.num_hot_pixels)
        self._hot_strength = self.rng.uniform(0.55, 1.0, size=self.num_hot_pixels)

    def render(
        self,
        ra_deg: float,
        dec_deg: float,
        roll_deg: float,
        exposure_ms: float = 600.0,
        gain: float = 4.0,
        fov_deg: Optional[float] = None,
        psf_sigma: float = 1.25,
    ) -> np.ndarray:
        """Render a single 8-bit grayscale uint8 starfield frame."""
        fov = float(fov_deg if fov_deg is not None else self.fov_deg)
        exp_factor = clamp(exposure_ms / 600.0, 0.25, 3.5)
        gain_factor = clamp(gain / 4.0, 0.25, 4.0)
        signal_scale = exp_factor * gain_factor

        # Subtle background sky glow + read/shot noise
        bg_level = clamp(10.0 + 5.0 * signal_scale, 8.0, 48.0)
        noise_sigma = clamp(1.8 + 1.1 * math.sqrt(gain_factor), 1.5, 9.0)
        frame = self.rng.normal(bg_level, noise_sigma, size=(self.height, self.width)).astype(
            np.float32
        )

        # Project catalog stars onto sensor
        idx, xs, ys = project_stars_to_image(
            self.star_vecs, ra_deg, dec_deg, roll_deg, self.width, self.height, fov
        )

        # Stamp realistic Gaussian PSFs for each visible star
        radius = int(math.ceil(psf_sigma * 3.5))
        inv_2s2 = 1.0 / (2.0 * psf_sigma * psf_sigma)

        for star_i, sx, sy in zip(idx, xs, ys):
            vmag = float(self.star_vmag[star_i])
            # Flux scales with 10^(-0.4 * vmag), mapped into 8-bit dynamic range
            # Ensures mag 0..4.5 stars are clearly visible at nominal exposure/gain
            peak = 210.0 * (10.0 ** (-0.30 * (vmag - 1.2))) * signal_scale
            peak = min(peak, 420.0)  # allow slight bright-star core saturation
            if peak < 6.0:
                continue

            ix = int(round(sx))
            iy = int(round(sy))
            x0 = max(0, ix - radius)
            x1 = min(self.width, ix + radius + 1)
            y0 = max(0, iy - radius)
            y1 = min(self.height, iy + radius + 1)

            gx = np.arange(x0, x1, dtype=np.float32) - np.float32(sx)
            gy = np.arange(y0, y1, dtype=np.float32) - np.float32(sy)
            r2 = gx[None, :] ** 2 + gy[:, None] ** 2
            frame[y0:y1, x0:x1] += np.float32(peak) * np.exp(-r2 * np.float32(inv_2s2))

        # Inject single-pixel hot pixels (scales with exposure & gain)
        hot_vals = np.clip(110.0 * self._hot_strength * math.sqrt(signal_scale), 35.0, 255.0)
        frame[self._hot_y, self._hot_x] = np.maximum(frame[self._hot_y, self._hot_x], hot_vals)

        return np.clip(frame, 0.0, 255.0).astype(np.uint8)


class CameraCapture:
    """
    Unified 8-bit grayscale frame capture controller with FSM state tracking,
    live parameter adjustment (`exposure_ms`, `gain`, `threshold_sigma`),
    hardware `picamera2` / OpenCV support, and built-in synthetic fallback.
    """

    def __init__(
        self,
        width: int = 640,
        height: int = 480,
        exposure_ms: float = 800.0,
        gain: float = 8.0,
        threshold_sigma: float = 6.0,
        simulate: bool = False,
        db_path: Path | str = DEFAULT_DB_PATH,
        image_path: Optional[Path | str] = None,
        fov_deg: float = 60.0,
        target_fps: float = 1.0,
    ) -> None:
        self.width = int(width)
        self.height = int(height)
        self.exposure_ms = clamp(exposure_ms, 200.0, 2000.0)
        self.gain = clamp(gain, 1.0, 16.0)
        self.threshold_sigma = clamp(threshold_sigma, 3.0, 15.0)
        self.simulate = bool(simulate)
        self.db_path = Path(db_path)
        self.image_path = Path(image_path) if image_path else None
        self.fov_deg = float(fov_deg)
        self.target_fps = clamp(target_fps, 0.25, 30.0)

        self.state = CameraState.INIT
        self.backend = "none"
        self.source: str = "camera"  # "camera" | "test_image"
        self.last_error: Optional[str] = None

        self._picam = None
        self._cv2_cap = None
        self._static_frame: Optional[np.ndarray] = None
        self._renderer: Optional[SyntheticSkyRenderer] = None
        self._test_image_frame: Optional[np.ndarray] = None
        self.test_image_name: Optional[str] = None
        self.test_image_fov_deg: Optional[float] = None
        self.test_image_origin: Optional[str] = None  # "sample" | "upload" | "test" | None

        # Synthetic simulation pointing state (defaults to Orion / M42)
        self.sim_ra = 83.822
        self.sim_dec = -5.391
        self.sim_roll = 12.4
        self.sim_drift_enabled = True
        self._sim_last_t = time.monotonic()

        self._initialize_backend()

    def transition_to(self, next_state: CameraState, reason: str = "") -> None:
        if next_state not in _ALLOWED_TRANSITIONS.get(self.state, set()):
            logger.warning(
                "Invalid camera FSM transition %s -> %s (ignored)",
                self.state.value,
                next_state.value,
            )
            return
        if self.state != next_state:
            logger.info(
                "Camera FSM: %s -> %s%s",
                self.state.value,
                next_state.value,
                f" ({reason})" if reason else "",
            )
        self.state = next_state

    def _initialize_backend(self) -> None:
        if self.simulate:
            self._init_simulator("requested via --simulate")
            return

        # 1. Static image file test mode
        if self.image_path is not None:
            try:
                self._static_frame = self._load_image_file(self.image_path)
                self.backend = "image_file"
                self.transition_to(CameraState.READY, f"loaded {self.image_path.name}")
                return
            except Exception as exc:
                self.last_error = f"Failed to load image file {self.image_path}: {exc}"
                self.transition_to(CameraState.ERROR, self.last_error)
                return

        # 2. Raspberry Pi picamera2 (Waveshare OV5647)
        try:
            from picamera2 import Picamera2  # type: ignore

            picam = Picamera2()
            config = picam.create_still_configuration(
                main={"size": (self.width, self.height), "format": "YUV420"},
                buffer_count=2,
            )
            picam.configure(config)
            picam.start()
            self._picam = picam
            self.backend = "picamera2"
            self._apply_picamera_controls()
            self.transition_to(CameraState.READY, "picamera2 OV5647 ready")
            return
        except Exception as exc:
            logger.info("picamera2 unavailable (%s); trying OpenCV fallback.", exc)

        # 3. OpenCV VideoCapture fallback
        try:
            import cv2  # type: ignore

            cap = cv2.VideoCapture(0)
            if cap is not None and cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                self._cv2_cap = cap
                self.backend = "opencv"
                self.transition_to(CameraState.READY, "OpenCV VideoCapture(0) ready")
                return
            if cap is not None:
                cap.release()
        except Exception as exc:
            logger.info("OpenCV camera unavailable (%s); falling back to simulator.", exc)

        # 4. Automatic fallback to built-in synthetic starfield renderer
        self._init_simulator("no physical camera detected")

    def _init_simulator(self, reason: str) -> None:
        try:
            self._renderer = SyntheticSkyRenderer(
                db_path=self.db_path, width=self.width, height=self.height, fov_deg=self.fov_deg
            )
            self.backend = "simulator"
            self.simulate = True
            self.last_error = None
            self.transition_to(CameraState.SIMULATING, reason)
        except Exception as exc:
            self.last_error = f"Simulator init failed: {exc}"
            self.transition_to(CameraState.ERROR, self.last_error)

    def _apply_picamera_controls(self) -> None:
        if self._picam is None:
            return
        exp_us = int(round(self.exposure_ms * 1000.0))
        frame_us = max(exp_us, int(round(1_000_000.0 / max(0.25, self.target_fps))))
        try:
            self._picam.set_controls(
                {
                    "AeEnable": False,
                    "AwbEnable": False,
                    "ExposureTime": exp_us,
                    "AnalogueGain": float(self.gain),
                    "FrameDurationLimits": (frame_us, frame_us),
                }
            )
        except Exception:
            try:
                self._picam.set_controls(
                    {
                        "AeEnable": False,
                        "AwbEnable": False,
                        "ExposureTime": exp_us,
                        "AnalogueGain": float(self.gain),
                    }
                )
            except Exception as exc:
                logger.warning("Failed to apply picamera2 controls: %s", exc)

    def update_settings(
        self,
        exposure_ms: Optional[float] = None,
        gain: Optional[float] = None,
        threshold_sigma: Optional[float] = None,
    ) -> Dict[str, float]:
        """Safely clamp and apply real-time camera & detection parameters."""
        if exposure_ms is not None:
            self.exposure_ms = clamp(exposure_ms, 200.0, 2000.0)
        if gain is not None:
            self.gain = clamp(gain, 1.0, 16.0)
        if threshold_sigma is not None:
            self.threshold_sigma = clamp(threshold_sigma, 3.0, 15.0)

        if self.backend == "picamera2":
            self._apply_picamera_controls()

        return self.get_settings()

    def get_settings(self) -> Dict[str, float]:
        return {
            "exposure_ms": round(self.exposure_ms, 1),
            "gain": round(self.gain, 2),
            "threshold_sigma": round(self.threshold_sigma, 2),
        }

    def set_sim_target(
        self,
        ra_deg: Optional[float] = None,
        dec_deg: Optional[float] = None,
        roll_deg: Optional[float] = None,
    ) -> Tuple[float, float, float]:
        """Manually slew the simulated sky pointing to a new (RA, Dec, Roll)."""
        if ra_deg is not None:
            self.sim_ra = float(ra_deg) % 360.0
        if dec_deg is not None:
            self.sim_dec = clamp(dec_deg, -89.5, 89.5)
        if roll_deg is not None:
            self.sim_roll = float(roll_deg) % 360.0
        self._sim_last_t = time.monotonic()
        return self.sim_ra, self.sim_dec, self.sim_roll

    def set_sim_drift(self, enabled: bool) -> None:
        self.sim_drift_enabled = bool(enabled)
        self._sim_last_t = time.monotonic()

    @property
    def solve_source(self) -> Optional[str]:
        """Return canonical solve source: 'live' only for physical camera, never for test/sample/sim."""
        if self.source == "test_image":
            return self.test_image_origin or "test"
        if self.backend in ("picamera2", "opencv"):
            return "live"
        if self.backend == "simulator":
            return "sim"
        if self.backend == "image_file":
            return "test"
        return None

    def get_source_info(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "solve_source": self.solve_source,
            "backend": self.backend,
            "test_image_name": self.test_image_name,
            "test_image_fov_deg": self.test_image_fov_deg,
        }

    def set_test_image_from_path(
        self,
        path: Path | str,
        name: Optional[str] = None,
        fov_deg: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Switch camera source to a static test sky image file (PNG/JPG/FITS) with preprocessing."""
        p = Path(path)
        frame = self.preprocess_test_image(self._load_image_file(p))
        self._test_image_frame = frame
        self.test_image_name = name or p.name
        self.test_image_fov_deg = float(fov_deg) if fov_deg is not None else None
        self.test_image_origin = "sample"
        self.source = "test_image"
        logger.info(
            "Camera source switched to test_image: %s (%dx%d preprocessed, fov=%s)",
            self.test_image_name,
            frame.shape[1],
            frame.shape[0],
            self.test_image_fov_deg,
        )
        return self.get_source_info()

    def set_test_image_from_bytes(
        self,
        raw_bytes: bytes,
        name: str = "uploaded_sky.png",
        fov_deg: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Decode uploaded PNG/JPG bytes, preprocess, and activate static test_image source."""
        frame = self.preprocess_test_image(self._decode_image_bytes(raw_bytes))
        self._test_image_frame = frame
        self.test_image_name = name
        self.test_image_fov_deg = float(fov_deg) if fov_deg is not None else None
        self.test_image_origin = "upload"
        self.source = "test_image"
        logger.info(
            "Camera source switched to uploaded test_image: %s (%dx%d preprocessed, fov=%s)",
            self.test_image_name,
            frame.shape[1],
            frame.shape[0],
            self.test_image_fov_deg,
        )
        return self.get_source_info()

    @staticmethod
    def preprocess_test_image(frame: np.ndarray, max_dim: int = 1024) -> np.ndarray:
        """
        Preprocess static sky test images for robust plate solving on Raspberry Pi 2:
          1. Convert to 8-bit grayscale (uint8).
          2. Resize longest side to <= `max_dim` (default 1024 px), preserving aspect ratio.
          3. Subtract smooth local background median (16x16 grid) to suppress mosaic seams,
             vignetting, and light-pollution gradients while preserving point-source stars.
        """
        if frame.ndim == 3:
            gray = np.mean(frame[:, :, :3].astype(np.float32), axis=2).astype(np.uint8)
        else:
            gray = np.asarray(frame, dtype=np.uint8)

        h, w = gray.shape[:2]
        long_side = max(h, w)
        if long_side > max_dim:
            scale = float(max_dim) / float(long_side)
            new_w = max(1, int(round(w * scale)))
            new_h = max(1, int(round(h * scale)))
            resized = False
            try:
                from PIL import Image  # type: ignore

                img = Image.fromarray(gray, mode="L").resize((new_w, new_h), Image.Resampling.LANCZOS)
                gray = np.asarray(img, dtype=np.uint8)
                resized = True
            except ImportError:
                pass
            if not resized:
                try:
                    import cv2  # type: ignore

                    gray = cv2.resize(gray, (new_w, new_h), interpolation=cv2.INTER_AREA)
                    resized = True
                except ImportError:
                    pass
            if not resized:
                ys = np.linspace(0, h - 1, new_h).astype(np.int32)
                xs = np.linspace(0, w - 1, new_w).astype(np.int32)
                gray = np.ascontiguousarray(gray[np.ix_(ys, xs)], dtype=np.uint8)
            h, w = gray.shape[:2]

        # Fast local background median estimation on a coarse grid (suppresses gradients/seams)
        grid_n = 16
        cell_h = max(8, h // grid_n)
        cell_w = max(8, w // grid_n)
        ny = max(2, h // cell_h)
        nx = max(2, w // cell_w)
        bg_grid = np.zeros((ny, nx), dtype=np.float32)
        for iy in range(ny):
            y0 = iy * cell_h
            y1 = h if iy == ny - 1 else min(h, (iy + 1) * cell_h)
            for ix in range(nx):
                x0 = ix * cell_w
                x1 = w if ix == nx - 1 else min(w, (ix + 1) * cell_w)
                bg_grid[iy, ix] = float(np.median(gray[y0:y1, x0:x1]))

        # Smooth bilinear upsample of background grid to full (h, w)
        bg_full = None
        try:
            from PIL import Image  # type: ignore

            bg_u8 = np.clip(bg_grid, 0, 255).astype(np.uint8)
            bg_full = np.asarray(
                Image.fromarray(bg_u8, mode="L").resize((w, h), Image.Resampling.BILINEAR),
                dtype=np.float32,
            )
        except ImportError:
            pass
        if bg_full is None:
            # Pure-NumPy bilinear interpolation fallback
            gy = np.linspace(0, ny - 1, h)
            gx = np.linspace(0, nx - 1, w)
            y0 = np.floor(gy).astype(np.int32)
            x0 = np.floor(gx).astype(np.int32)
            y1 = np.minimum(y0 + 1, ny - 1)
            x1 = np.minimum(x0 + 1, nx - 1)
            wy = (gy - y0)[:, None].astype(np.float32)
            wx = (gx - x0)[None, :].astype(np.float32)
            bg_full = (
                bg_grid[np.ix_(y0, x0)] * (1.0 - wy) * (1.0 - wx)
                + bg_grid[np.ix_(y0, x1)] * (1.0 - wy) * wx
                + bg_grid[np.ix_(y1, x0)] * wy * (1.0 - wx)
                + bg_grid[np.ix_(y1, x1)] * wy * wx
            )

        cleaned = np.clip(gray.astype(np.float32) - bg_full, 0.0, 255.0).astype(np.uint8)
        return cleaned

    def clear_test_image(self) -> Dict[str, Any]:
        """Return to live camera (or simulator) source."""
        self.source = "camera"
        self._test_image_frame = None
        self.test_image_name = None
        self.test_image_fov_deg = None
        self.test_image_origin = None
        logger.info("Camera source restored to live camera (backend=%s)", self.backend)
        return self.get_source_info()

    @staticmethod
    def _decode_image_bytes(raw_bytes: bytes) -> np.ndarray:
        if not raw_bytes:
            raise ValueError("File immagine vuoto.")
        try:
            from PIL import Image  # type: ignore

            img = Image.open(io.BytesIO(raw_bytes)).convert("L")
            return np.asarray(img, dtype=np.uint8)
        except ImportError:
            pass
        except Exception as exc:
            raise ValueError(f"Immagine PNG/JPG non valida: {exc}") from exc

        try:
            import cv2  # type: ignore

            arr = np.frombuffer(raw_bytes, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
            if img is None:
                raise ValueError("Impossibile decodificare l'immagine.")
            return np.asarray(img, dtype=np.uint8)
        except ImportError as exc:
            raise RuntimeError("Installare Pillow o OpenCV per caricare immagini PNG/JPG.") from exc

    def capture_frame(self) -> np.ndarray:
        """Capture and return an 8-bit grayscale (H, W) uint8 numpy array."""
        if self.source == "test_image" and self._test_image_frame is not None:
            return self._test_image_frame.copy()

        if self.backend == "simulator" and self._renderer is not None:
            now = time.monotonic()
            dt = min(now - self._sim_last_t, 5.0)
            self._sim_last_t = now
            if self.sim_drift_enabled:
                # Gentle simulated Push-To drift (~0.4°/s RA, slight roll wobble)
                self.sim_ra = (self.sim_ra + 0.35 * dt) % 360.0
                self.sim_dec = clamp(self.sim_dec + 0.08 * math.sin(now * 0.15) * dt, -85.0, 85.0)
                self.sim_roll = (self.sim_roll + 0.12 * math.cos(now * 0.1) * dt) % 360.0

            return self._renderer.render(
                ra_deg=self.sim_ra,
                dec_deg=self.sim_dec,
                roll_deg=self.sim_roll,
                exposure_ms=self.exposure_ms,
                gain=self.gain,
            )

        if self.backend == "image_file" and self._static_frame is not None:
            return self._static_frame.copy()

        if self.backend == "picamera2" and self._picam is not None:
            self.transition_to(CameraState.CAPTURING)
            try:
                yuv = self._picam.capture_array("main")
                # YUV420 stores luminance Y in the first `height` rows
                gray = np.ascontiguousarray(yuv[: self.height, : self.width], dtype=np.uint8)
                self.transition_to(CameraState.READY)
                return gray
            except Exception as exc:
                self.last_error = f"picamera2 capture error: {exc}"
                self.transition_to(CameraState.ERROR, self.last_error)
                raise RuntimeError(self.last_error) from exc

        if self.backend == "opencv" and self._cv2_cap is not None:
            import cv2  # type: ignore

            self.transition_to(CameraState.CAPTURING)
            ok, frame = self._cv2_cap.read()
            if not ok or frame is None:
                self.last_error = "OpenCV VideoCapture failed to read frame"
                self.transition_to(CameraState.ERROR, self.last_error)
                raise RuntimeError(self.last_error)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
            self.transition_to(CameraState.READY)
            return gray.astype(np.uint8)

        raise RuntimeError(f"Camera is not ready (state={self.state.value}, error={self.last_error})")

    @staticmethod
    def _load_image_file(path: Path) -> np.ndarray:
        """Load an external grayscale PNG/JPG/BMP/FITS image into a 2D uint8 array."""
        suffix = path.suffix.lower()
        if suffix in (".fits", ".fit", ".fts"):
            try:
                from astropy.io import fits  # type: ignore

                with fits.open(path) as hdul:
                    arr = np.asarray(hdul[0].data, dtype=np.float32)
                lo, hi = np.percentile(arr, (1.0, 99.8))
                scaled = np.clip((arr - lo) / max(hi - lo, 1e-6) * 255.0, 0.0, 255.0)
                return scaled.astype(np.uint8)
            except ImportError as exc:
                raise RuntimeError("FITS loading requires `astropy`") from exc

        # Try Pillow first, then OpenCV
        try:
            from PIL import Image  # type: ignore

            img = Image.open(path).convert("L")
            return np.asarray(img, dtype=np.uint8)
        except ImportError:
            pass

        try:
            import cv2  # type: ignore

            arr = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if arr is None:
                raise ValueError(f"OpenCV could not decode {path}")
            return arr.astype(np.uint8)
        except ImportError as exc:
            raise RuntimeError(
                "Loading PNG/JPG images requires Pillow (`pip install Pillow`) or OpenCV."
            ) from exc

    def close(self) -> None:
        if self._picam is not None:
            try:
                self._picam.stop()
                self._picam.close()
            except Exception:
                pass
            self._picam = None
        if self._cv2_cap is not None:
            try:
                self._cv2_cap.release()
            except Exception:
                pass
            self._cv2_cap = None
