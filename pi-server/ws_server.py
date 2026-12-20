#!/usr/bin/env python3
"""
StarFinder v0.1.0 - Async WebSocket Telemetry & PWA Static Server

Serves the Vanilla JS PWA from `../pwa-client` on HTTP (default :8080) and
streams real-time plate-solving telemetry over WebSocket (`/ws`).

Implements an explicit Finite State Machine (`ServerState`) with validated
transitions and recovery handling.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import logging
import mimetypes
import os
import signal
import ssl
import struct
import sys
import threading
import time
import zlib
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
from aiohttp import WSMsgType, web

from build_db import (
    APP_VERSION,
    CAMERA_PROFILES,
    DEFAULT_OUTPUT as DEFAULT_DB_PATH,
    build_database,
    build_database_for_profile,
)
from camera_capture import CameraCapture
from config import GuiderConfig, UARTConfig
from guider import Autoguider
from imu_mpu6050 import MPU6050Reader, altaz_to_radec, radec_to_altaz
from motor_controller import GoToState, MotorController
from motor_transport import MotorTransport, SimulatedMotorTransport, UsbSerialTransport
from network_manager import NetworkManagerController
from plate_solver import PlateSolver, angular_separation_deg
from sky_context import compute_field_context

logging.basicConfig(
    level=logging.INFO,
    format="[%(levelname)s] %(asctime)s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("starfinder.server")

# Ensure strict MIME types for PWA & Android TWA static assets
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("application/json", ".json")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("image/png", ".png")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/x-icon", ".ico")


def _encode_preview_data_url(
    frame_gray: np.ndarray,
    max_w: int = 480,
    max_h: int = 360,
    quality: int = 65,
) -> str:
    """Encode an 8-bit grayscale frame as a compact base64 JPEG (<=480x360, q=65) data URL."""
    h, w = frame_gray.shape[:2]
    scale = min(1.0, float(max_w) / max(1, w), float(max_h) / max(1, h))
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))

    try:
        from PIL import Image  # type: ignore

        img = Image.fromarray(frame_gray, mode="L")
        if new_w != w or new_h != h:
            img = img.resize((new_w, new_h), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=int(quality), optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"
    except ImportError:
        pass

    try:
        import cv2  # type: ignore

        small = (
            cv2.resize(frame_gray, (new_w, new_h), interpolation=cv2.INTER_AREA)
            if (new_w != w or new_h != h)
            else frame_gray
        )
        ok, enc = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
        if ok:
            b64 = base64.b64encode(enc.tobytes()).decode("ascii")
            return f"data:image/jpeg;base64,{b64}"
    except ImportError:
        pass

    # Pure-NumPy grayscale PNG fallback when neither Pillow nor OpenCV is installed
    ys = np.linspace(0, h - 1, new_h).astype(np.int32)
    xs = np.linspace(0, w - 1, new_w).astype(np.int32)
    small = np.ascontiguousarray(frame_gray[np.ix_(ys, xs)], dtype=np.uint8)
    raw = b"".join(b"\x00" + small[y].tobytes() for y in range(new_h))

    def _chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack("!I", len(data))
            + tag
            + data
            + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack("!IIBBBBB", new_w, new_h, 8, 0, 0, 0, 0)
    png_bytes = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b"")
    b64 = base64.b64encode(png_bytes).decode("ascii")
    return f"data:image/png;base64,{b64}"


class ServerState(str, Enum):
    IDLE = "IDLE"
    INITIALIZING = "INITIALIZING"
    LIVE = "LIVE"
    SIMULATING = "SIMULATING"
    ERROR = "ERROR"
    RECOVERY = "RECOVERY"


_ALLOWED_SERVER_TRANSITIONS = {
    ServerState.IDLE: {ServerState.INITIALIZING, ServerState.ERROR},
    ServerState.INITIALIZING: {ServerState.LIVE, ServerState.SIMULATING, ServerState.ERROR},
    ServerState.LIVE: {ServerState.ERROR, ServerState.RECOVERY, ServerState.IDLE},
    ServerState.SIMULATING: {ServerState.ERROR, ServerState.RECOVERY, ServerState.IDLE},
    ServerState.ERROR: {ServerState.RECOVERY, ServerState.IDLE},
    ServerState.RECOVERY: {
        ServerState.INITIALIZING,
        ServerState.LIVE,
        ServerState.SIMULATING,
        ServerState.ERROR,
        ServerState.IDLE,
    },
}


class StarFinderServer:
    """Coordinates camera capture, plate solving, FSM state, and WebSocket clients."""

    def __init__(
        self,
        db_path: Path,
        pwa_dir: Path,
        simulate: bool = False,
        solve_interval: float = 1.0,
        uart_port: Optional[str] = None,
        uart_baud: Optional[int] = None,
        ssl_cert: Optional[Path] = None,
        ssl_key: Optional[Path] = None,
        ssl_port: Optional[int] = None,
        slew_threshold_dps: float = 3.0,
        motor_port: Optional[str] = None,
        motor_baud: int = 115200,
        motor_transport: Optional[MotorTransport] = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.data_dir = Path(__file__).resolve().parent / "data"
        self.sample_sky_dir = Path(__file__).resolve().parent.parent / "tests" / "sample_sky"
        self.profile_config_path = self.data_dir / "camera_profile.json"
        self._custom_db_override = self.db_path.resolve() != DEFAULT_DB_PATH.resolve()
        self.active_profile_id: str = self._load_saved_profile_id()
        self._solve_lock = threading.Lock()
        self._profile_switch_lock = asyncio.Lock()

        self.pwa_dir = Path(pwa_dir).resolve()
        self.requested_simulate = bool(simulate)
        self.solve_interval = max(0.15, float(solve_interval))
        self.ssl_cert_path: Optional[Path] = ssl_cert
        self.ssl_key_path: Optional[Path] = ssl_key
        self.ssl_port: Optional[int] = ssl_port
        self.https_active: bool = False

        self.state = ServerState.IDLE
        self.last_error: Optional[str] = None
        self.clients: Set[web.WebSocketResponse] = set()
        self._preview_clients: Set[web.WebSocketResponse] = set()

        self.camera: Optional[CameraCapture] = None
        self.solver: Optional[PlateSolver] = None
        self._solver_cache: Dict[str, PlateSolver] = {}
        self.test_solve_timeout_ms: float = 12000.0
        self.slew_threshold_dps: float = float(slew_threshold_dps)
        self.imu = MPU6050Reader(
            bus=1,
            address=0x68,
            poll_hz=25.0,
            slew_threshold_dps=self.slew_threshold_dps,
        )
        self._imu_anchor: Optional[Dict[str, float]] = None
        self._last_valid_solve: Optional[Tuple[float, float]] = None
        self.aligned: bool = False
        self.auto_aligned: bool = False
        self.last_auto_align_ts: Optional[float] = None
        self.solve_source: Optional[str] = None
        self.constellation: Optional[str] = None
        self.constellation_abbr: Optional[str] = None
        self.center_object: Optional[Dict[str, Any]] = None
        self.manual_aligned: bool = False
        self.false_match_count: int = 0
        self._solve_task: Optional[asyncio.Task] = None
        self._imu_task: Optional[asyncio.Task] = None
        self._net_supervisor_task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()

        uart_cfg = UARTConfig.from_env()
        if uart_port:
            uart_cfg.port = uart_port
        if uart_baud:
            uart_cfg.baudrate = int(uart_baud)

        self.guider = Autoguider(
            guider_config=GuiderConfig.from_env(),
            uart_config=uart_cfg,
            force_mock_uart=self.requested_simulate,
            on_status_change=self.broadcast,
        )
        self.network = NetworkManagerController(
            repo_root=Path(__file__).resolve().parent.parent,
            simulate=self.requested_simulate,
        )

        # Optional StarDrive Motor Module (ESP32 + 2x TMC2209 via USB/NDJSON or Simulator)
        if motor_transport is not None:
            resolved_motor_transport = motor_transport
        elif self.requested_simulate:
            resolved_motor_transport = SimulatedMotorTransport(
                on_motion_step=self._on_sim_motor_step,
            )
        else:
            resolved_motor_transport = UsbSerialTransport(
                port=motor_port,
                baudrate=int(motor_baud),
            )
        self.motors = MotorController(
            transport=resolved_motor_transport,
            get_current_position=self._get_current_solve_position,
            force_plate_solve=self._force_immediate_plate_solve,
            get_observer_location=lambda: dict(self.observer_location),
            on_status_change=self.broadcast,
            is_aligned=self.is_aligned,
        )

        # Observer location state (updated by client via SET_LOCATION)
        self.observer_location: Dict[str, Any] = {
            "lat": 39.81,
            "lon": 16.20,
            "utc": datetime.now(timezone.utc).isoformat(),
        }
        self.last_telemetry: Dict[str, Any] = {
            "type": "TELEMETRY",
            "solved": False,
            "aligned": False,
            "auto_aligned": False,
            "last_auto_align_ts": None,
            "solve_source": None,
            "constellation": None,
            "constellation_abbr": None,
            "center_object": None,
            "ra": None,
            "dec": None,
            "roll": None,
            "stars": 0,
            "matches": 0,
            "fov_deg": float(CAMERA_PROFILES[self.active_profile_id]["fov_deg"]),
            "camera_profile": self.active_profile_id,
            "camera_source": "camera",
            "test_image_name": None,
            "slewing": False,
            "slew_rate_dps": 0.0,
            "false_matches": 0,
            "solve_ms": 0,
            "exposure_ms": 800,
            "gain": 8.0,
            "threshold_sigma": 6.0,
            "mode": "simulate" if simulate else "live",
            "state": self.state.value,
            "error": "Initializing StarFinder...",
            "version": APP_VERSION,
        }

    def _load_saved_profile_id(self) -> str:
        try:
            if self.profile_config_path.is_file():
                data = json.loads(self.profile_config_path.read_text(encoding="utf-8"))
                pid = str(data.get("profile", "")).strip()
                if pid in CAMERA_PROFILES:
                    return pid
        except Exception as exc:
            logger.warning("Could not read %s (%s); defaulting to fov60.", self.profile_config_path, exc)
        return "fov60"

    def _save_profile_id(self, profile_id: str) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        prof = CAMERA_PROFILES[profile_id]
        payload = {
            "profile": profile_id,
            "fov_deg": float(prof["fov_deg"]),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self.profile_config_path.write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8"
        )

    def get_camera_profile_info(self) -> Dict[str, Any]:
        prof = CAMERA_PROFILES[self.active_profile_id]
        profiles_list = []
        for pid in ("fov30", "fov60", "fov77"):
            p = CAMERA_PROFILES[pid]
            db_file = self.data_dir / str(p["db_filename"])
            fov_min = float(p["fov_min_deg"])
            fov_max = float(p["fov_max_deg"])
            profiles_list.append(
                {
                    "id": pid,
                    "label": str(p["label"]),
                    "short_label": str(p["short_label"]),
                    "fov_deg": float(p["fov_deg"]),
                    "fov_min_deg": fov_min,
                    "fov_max_deg": fov_max,
                    "fov_range": f"{fov_min:.0f}°–{fov_max:.0f}°",
                    "db_filename": str(p["db_filename"]),
                    "db_exists": db_file.is_file(),
                }
            )
        active_min = float(prof["fov_min_deg"])
        active_max = float(prof["fov_max_deg"])
        return {
            "ok": True,
            "active_profile": self.active_profile_id,
            "fov_deg": float(prof["fov_deg"]),
            "fov_min_deg": active_min,
            "fov_max_deg": active_max,
            "fov_range": f"{active_min:.0f}°–{active_max:.0f}°",
            "db_filename": str(prof["db_filename"]),
            "solver_backend": getattr(self.solver, "_backend", "unknown") if self.solver else "none",
            "test_solve_timeout_ms": int(round(self.test_solve_timeout_ms)),
            "label": str(prof["label"]),
            "short_label": str(prof["short_label"]),
            "profiles": profiles_list,
        }

    def transition_to(self, next_state: ServerState, reason: str = "") -> bool:
        if next_state not in _ALLOWED_SERVER_TRANSITIONS.get(self.state, set()):
            logger.warning(
                "Invalid Server FSM transition %s -> %s (blocked)",
                self.state.value,
                next_state.value,
            )
            return False
        if self.state != next_state:
            logger.info(
                "Server FSM: %s -> %s%s",
                self.state.value,
                next_state.value,
                f" ({reason})" if reason else "",
            )
        self.state = next_state
        return True

    @property
    def preview_enabled(self) -> bool:
        return len(self._preview_clients) > 0

    @property
    def mode(self) -> str:
        if self.camera is not None and self.camera.backend == "simulator":
            return "simulate"
        return "simulate" if self.requested_simulate else "live"

    async def initialize(self) -> None:
        self.transition_to(ServerState.INITIALIZING, "loading star DB and camera")
        try:
            prof = CAMERA_PROFILES[self.active_profile_id]
            if not self._custom_db_override:
                self.db_path = self.data_dir / str(prof["db_filename"])

            if not self.db_path.exists():
                logger.info(
                    "Star DB missing at %s (profile=%s); building automatically...",
                    self.db_path,
                    self.active_profile_id,
                )
                if self._custom_db_override:
                    await asyncio.to_thread(build_database, self.db_path)
                else:
                    await asyncio.to_thread(
                        build_database_for_profile,
                        self.active_profile_id,
                        self.data_dir,
                    )

            fov_est = float(prof["fov_deg"])
            fov_err = float(prof["fov_max_error"])

            self.solver = await asyncio.to_thread(
                PlateSolver,
                self.db_path,
                fov_est,
                fov_err,
                0.005,
                12000.0,
                True,  # enable quaternion smoothing for steady Push-To readout
                5,     # min_inliers (with strict <0.30° RMSE + IMU stability gate)
                22,    # max_stars cap for fast Pi 2 pattern matching
            )
            self._solver_cache[self.active_profile_id] = self.solver
            self.camera = await asyncio.to_thread(
                CameraCapture,
                640,
                480,
                800.0,
                8.0,
                6.0,
                self.requested_simulate,
                self.db_path,
                None,
                fov_est,
                1.0 / max(0.25, self.solve_interval),
            )

            self.last_telemetry["fov_deg"] = fov_est
            self.last_telemetry["camera_profile"] = self.active_profile_id
            self.last_error = None
            if self.camera.backend == "simulator":
                self.transition_to(ServerState.SIMULATING, f"backend={self.camera.backend}")
            else:
                self.transition_to(ServerState.LIVE, f"backend={self.camera.backend}")
        except Exception as exc:
            self.last_error = f"Initialization failed: {exc}"
            logger.exception("Server initialization failed")
            self.transition_to(ServerState.ERROR, self.last_error)

    async def set_camera_profile(self, profile_id: str) -> Dict[str, Any]:
        """Persist profile choice and hot-reload the matching star database in PlateSolver."""
        pid = (profile_id or "").strip()
        if pid not in CAMERA_PROFILES:
            raise ValueError(f"Profilo ottica non valido: {pid!r}. Valori ammessi: fov30, fov60, fov77.")

        async with self._profile_switch_lock:
            prof = CAMERA_PROFILES[pid]
            target_db = self.data_dir / str(prof["db_filename"])
            if not target_db.exists():
                logger.info("Building missing star DB %s for profile=%s...", target_db, pid)
                await asyncio.to_thread(build_database_for_profile, pid, self.data_dir)

            fov_est = float(prof["fov_deg"])
            fov_err = float(prof["fov_max_error"])
            new_solver = await asyncio.to_thread(
                PlateSolver,
                target_db,
                fov_est,
                fov_err,
                0.005,
                12000.0,
                True,
                5,
                22,
            )

            with self._solve_lock:
                self.solver = new_solver
                self._solver_cache[pid] = new_solver
                self.db_path = target_db
                self.active_profile_id = pid
                self._custom_db_override = False
                self._last_valid_solve = None
                self._imu_anchor = None
                if self.camera is not None and self.camera._renderer is not None:
                    self.camera.fov_deg = fov_est
                    self.camera._renderer.fov_deg = fov_est

            await asyncio.to_thread(self._save_profile_id, pid)

            self.last_telemetry["fov_deg"] = fov_est
            self.last_telemetry["camera_profile"] = pid
            await self.broadcast(self.last_telemetry)

            # If a static test sky image is active, re-solve immediately with the newly loaded DB
            if self.camera is not None and getattr(self.camera, "source", "camera") == "test_image":
                wait_timeout = max(24.0, (self.test_solve_timeout_ms / 1000.0) * 2.0 + 4.0)
                await self._force_immediate_plate_solve(timeout_s=wait_timeout)
                await self.broadcast(self.motors.get_status())

            logger.info("Hot-switched camera profile -> %s (FOV=%.1f°, DB=%s)", pid, fov_est, target_db.name)
            return self.get_camera_profile_info()

    async def start_background_loop(self, _app: web.Application) -> None:
        await self.initialize()
        await asyncio.to_thread(self.imu.start)
        self.guider.start(asyncio.get_running_loop())
        await self.motors.start()
        self._stop_event.clear()
        self._solve_task = asyncio.create_task(self._solve_loop(), name="starfinder-solve-loop")
        if self.imu.present:
            self._imu_task = asyncio.create_task(self._imu_loop(), name="starfinder-imu-loop")
        self._net_supervisor_task = asyncio.create_task(
            self.network.run_network_supervisor(
                boot_wait_s=15.0,
                hotspot_idle_scan_s=180.0,
                client_loss_fallback_s=20.0,
                poll_interval_s=5.0,
            ),
            name="starfinder-net-supervisor",
        )

    async def stop_background_loop(self, _app: web.Application) -> None:
        self._stop_event.set()
        for task_attr in ("_net_supervisor_task", "_imu_task", "_solve_task"):
            task = getattr(self, task_attr)
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                setattr(self, task_attr, None)

        await self.motors.shutdown()
        await self.guider.shutdown()
        self.imu.stop()

        for ws in list(self.clients):
            try:
                await ws.close(code=1001, message=b"Server shutting down")
            except Exception:
                pass
        self.clients.clear()

        if self.camera is not None:
            self.camera.close()
        self.transition_to(ServerState.IDLE, "shutdown complete")

    def _get_test_image_profile_order(self, _test_image_name: Optional[str] = None) -> List[str]:
        """Select primary DB strictly from the active lens/camera preset FOV, using other DBs only as fallback."""
        if self.active_profile_id == "fov30":
            return ["fov30", "fov60", "fov77"]
        if self.active_profile_id == "fov77":
            return ["fov77", "fov60", "fov30"]
        return ["fov60", "fov77", "fov30"]

    def _get_or_load_profile_solver(self, profile_id: str) -> Optional[PlateSolver]:
        if profile_id == self.active_profile_id and self.solver is not None:
            return self.solver
        cached = self._solver_cache.get(profile_id)
        if cached is not None:
            return cached
        prof = CAMERA_PROFILES.get(profile_id)
        if not prof:
            return None
        db_file = self.data_dir / str(prof["db_filename"])
        if not db_file.is_file():
            return None
        solver = PlateSolver(
            db_path=db_file,
            fov_estimate=float(prof["fov_deg"]),
            fov_max_error=float(prof["fov_max_error"]),
            match_max_error=0.005,
            solve_timeout=self.test_solve_timeout_ms,
            enable_smoothing=False,
            min_inliers=5,
            max_stars=22,
        )
        self._solver_cache[profile_id] = solver
        return solver

    def _run_one_cycle_sync(self) -> Dict[str, Any]:
        """Execute one synchronous capture + plate-solve cycle in a worker thread with gyro slew rejection."""
        with self._solve_lock:
            assert self.camera is not None and self.solver is not None
            t0 = time.perf_counter()
            t_cap_start = time.monotonic()
            frame = self.camera.capture_frame()
            cam_cfg = self.camera.get_settings()
            prof_fov = float(CAMERA_PROFILES[self.active_profile_id]["fov_deg"])
            want_preview = self.preview_enabled
            preview_b64 = (
                _encode_preview_data_url(frame, max_w=480, max_h=360, quality=65)
                if want_preview
                else None
            )

            # Anti-motion-blur gyro check: skip plate solving if scope slewed > 3.0 deg/s during exposure
            cam_source = getattr(self.camera, "source", "camera")
            is_test_img = cam_source == "test_image"
            frame_solve_source = self._current_solve_source()
            peak_rate = (
                self.imu.get_peak_angular_rate_since(t_cap_start)
                if (self.imu.present and not is_test_img)
                else 0.0
            )
            if self.imu.present and not is_test_img and peak_rate > self.slew_threshold_dps:
                has_prev_valid = self._last_valid_solve is not None
                has_live_align = self._has_live_session_alignment()
                slew_payload: Dict[str, Any] = {
                    "type": "TELEMETRY",
                    "solved": bool(has_prev_valid and self.last_telemetry.get("solved", False)),
                    "aligned": self.is_aligned(),
                    "auto_aligned": has_live_align,
                    "last_auto_align_ts": self.last_auto_align_ts if has_live_align else None,
                    "solve_source": self.solve_source if has_live_align else None,
                    "constellation": self.constellation if has_live_align else None,
                    "constellation_abbr": self.constellation_abbr if has_live_align else None,
                    "center_object": self.center_object if has_live_align else None,
                    "ra": self.last_telemetry.get("ra") if has_prev_valid else None,
                    "dec": self.last_telemetry.get("dec") if has_prev_valid else None,
                    "roll": self.last_telemetry.get("roll") if has_prev_valid else None,
                    "stars": 0,
                    "matches": 0,
                    "fov": None,
                    "fov_deg": prof_fov,
                    "camera_profile": self.active_profile_id,
                    "camera_source": cam_source,
                    "test_image_name": None,
                    "slewing": True,
                    "slew_rate_dps": round(peak_rate, 2),
                    "solve_ms": 0,
                    "exposure_ms": int(round(cam_cfg["exposure_ms"])),
                    "gain": cam_cfg["gain"],
                    "threshold_sigma": cam_cfg["threshold_sigma"],
                    "mode": self.mode,
                    "state": self.state.value,
                    "version": APP_VERSION,
                }
                if want_preview:
                    slew_payload["preview_frame"] = preview_b64
                    slew_payload["solver_debug"] = {
                        "detected_stars": [],
                        "matched_stars": [],
                        "matched_asterisms": [],
                        "reasoning_steps": {
                            "status": "SLEWING",
                            "detected_count": 0,
                            "candidates_tested": 0,
                            "inliers": 0,
                            "min_inliers": self.solver.min_inliers,
                            "rmse_arcmin": None,
                            "extract_ms": 0.0,
                            "solve_ms": 0.0,
                            "reason": f"Telescopio in movimento ({peak_rate:.1f} °/s > {self.slew_threshold_dps:.1f} °/s): plate solving sospeso (anti-mosso).",
                        },
                    }
                return slew_payload

            imu_stable = bool(is_test_img or not self.imu.present or peak_rate <= 0.2)
            solve_kwargs: Dict[str, Any] = {
                "threshold_sigma": self.camera.threshold_sigma,
                "include_debug": want_preview,
                "imu_stable": imu_stable,
            }
            if is_test_img:
                order = self._get_test_image_profile_order(getattr(self.camera, "test_image_name", None))
                per_db_timeout = max(12000.0, float(self.test_solve_timeout_ms))
                res = None
                best_res = None
                for pid in order:
                    cand_solver = self._get_or_load_profile_solver(pid)
                    if cand_solver is None:
                        continue
                    cand_res = cand_solver.solve_image(
                        frame,
                        solve_timeout=per_db_timeout,
                        **solve_kwargs,
                    )
                    cand_res["solved_profile"] = pid
                    if cand_res.get("solved"):
                        res = cand_res
                        break
                    if best_res is None or int(cand_res.get("Matches") or 0) > int(best_res.get("Matches") or 0):
                        best_res = cand_res
                if res is None:
                    res = best_res if best_res is not None else self.solver.solve_image(
                        frame, solve_timeout=per_db_timeout, **solve_kwargs
                    )
            else:
                live_to = max(12000.0, float(getattr(self.solver, "solve_timeout", 12000.0)))
                res = self.solver.solve_image(frame, solve_timeout=live_to, **solve_kwargs)
            total_ms = int(round((time.perf_counter() - t0) * 1000.0))

            solved_fov = res.get("FOV")
            fov_deg = round(float(solved_fov), 2) if solved_fov is not None else prof_fov
            lat = float(self.observer_location["lat"])
            lon = float(self.observer_location["lon"])
            solved_alt: Optional[float] = None
            solved_az: Optional[float] = None
            field_ctx: Dict[str, Any] = {
                "constellation": None,
                "constellation_abbr": None,
                "center_object": None,
                "field_objects": [],
                "constellation_lines": [],
            }
            if res["solved"] and res["RA"] is not None and res["Dec"] is not None:
                now_utc = datetime.now(timezone.utc)
                alt_v, az_v = radec_to_altaz(float(res["RA"]), float(res["Dec"]), lat, lon, now_utc)
                solved_alt = round(alt_v, 2)
                solved_az = round(az_v, 2)
                frame_h, frame_w = frame.shape[:2]
                field_ctx = compute_field_context(
                    ra_deg=float(res["RA"]),
                    dec_deg=float(res["Dec"]),
                    roll_deg=float(res.get("Roll") or 0.0),
                    fov_deg=fov_deg,
                    width=int(frame_w),
                    height=int(frame_h),
                    utc_dt=now_utc,
                )
            payload: Dict[str, Any] = {
                "type": "TELEMETRY",
                "solved": bool(res["solved"]),
                "aligned": self.is_aligned(),
                "auto_aligned": False,
                "last_auto_align_ts": self.last_auto_align_ts if self._has_live_session_alignment() else None,
                "solve_source": frame_solve_source if res["solved"] else (self.solve_source if self._has_live_session_alignment() else None),
                "ra": round(float(res["RA"]), 4) if res["RA"] is not None else None,
                "dec": round(float(res["Dec"]), 4) if res["Dec"] is not None else None,
                "alt": solved_alt,
                "az": solved_az,
                "roll": round(float(res["Roll"]), 2) if res["Roll"] is not None else None,
                "stars": int(res["Stars"]),
                "matches": int(res["Matches"]),
                "fov": solved_fov,
                "fov_deg": fov_deg,
                "constellation": field_ctx["constellation"],
                "constellation_abbr": field_ctx["constellation_abbr"],
                "center_object": field_ctx["center_object"],
                "field_objects": field_ctx["field_objects"],
                "constellation_lines": field_ctx["constellation_lines"],
                "camera_profile": self.active_profile_id,
                "camera_source": cam_source,
                "test_image_name": getattr(self.camera, "test_image_name", None),
                "slewing": False,
                "slew_rate_dps": round(peak_rate, 2),
                "solve_ms": int(round(float(res["T_extract"]) + float(res["T_solve"]))) or total_ms,
                "exposure_ms": int(round(cam_cfg["exposure_ms"])),
                "gain": cam_cfg["gain"],
                "threshold_sigma": cam_cfg["threshold_sigma"],
                "mode": "test_image" if is_test_img else self.mode,
                "state": self.state.value,
                "version": APP_VERSION,
            }
            if want_preview:
                payload["preview_frame"] = preview_b64
                if "solver_debug" in res:
                    dbg_copy = dict(res["solver_debug"])
                    dbg_copy["field_objects"] = field_ctx["field_objects"]
                    dbg_copy["constellation_lines"] = field_ctx["constellation_lines"]
                    dbg_copy["constellation"] = field_ctx["constellation"]
                    dbg_copy["constellation_abbr"] = field_ctx["constellation_abbr"]
                    dbg_copy["center_object"] = field_ctx["center_object"]
                    payload["solver_debug"] = dbg_copy
            if res.get("error"):
                payload["error"] = str(res["error"])
            return payload

    def _validate_plate_solve(self, payload: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
        """
        Validate a plate-solve solution against physical constraints:
          1. Horizon & Gravity Accelerometer sanity check (Alt >= -5° and |Alt_solver - Alt_accel| <= 15°).
          2. Anti-teleport check (> 10° jump while IMU reports stationary telescope).
        """
        if not payload.get("solved") or payload.get("ra") is None or payload.get("dec") is None:
            return False, None

        # Static test sky images may come from any date/location/orientation: skip physical horizon & IMU gravity checks
        if self.camera is not None and getattr(self.camera, "source", "camera") == "test_image":
            return True, None

        ra = float(payload["ra"])
        dec = float(payload["dec"])
        lat = float(self.observer_location["lat"])
        lon = float(self.observer_location["lon"])
        now = datetime.now(timezone.utc)
        solve_alt, _ = radec_to_altaz(ra, dec, lat, lon, now)

        if solve_alt < -5.0:
            return (
                False,
                f"Falso positivo scartato: Alt solver {solve_alt:.1f}° sotto l'orizzonte (<-5°).",
            )

        imu = self.imu.get_sample()
        if imu["present"]:
            imu_alt = float(imu["pitch_deg"])
            if abs(solve_alt - imu_alt) > 15.0:
                return (
                    False,
                    f"Falso positivo scartato: Alt solver {solve_alt:.1f}° vs accelerometro {imu_alt:.1f}° (diff > 15°).",
                )

            if self._last_valid_solve is not None and not imu["moving"]:
                prev_ra, prev_dec = self._last_valid_solve
                jump_deg = angular_separation_deg(prev_ra, prev_dec, ra, dec)
                if jump_deg > 10.0:
                    return (
                        False,
                        f"Teletrasporto scartato: salto {jump_deg:.1f}° (>10°) con telescopio fermo.",
                    )

        return True, None

    def _current_solve_source(self) -> Optional[str]:
        """Return canonical solve source: 'live' ONLY for real hardware camera, never for sample/upload/test/sim."""
        if self.camera is None:
            return None
        source = getattr(self.camera, "source", "camera")
        if source == "test_image":
            return getattr(self.camera, "test_image_origin", None) or "test"
        backend = getattr(self.camera, "backend", "none")
        if backend in ("picamera2", "opencv"):
            return "live"
        if backend == "simulator":
            return "sim"
        if backend == "image_file":
            return "test"
        return None

    def _has_live_session_alignment(self) -> bool:
        """True ONLY after at least one valid Plate Solve from the real live camera in this session."""
        return bool(
            self.auto_aligned
            and self.last_auto_align_ts is not None
            and self.solve_source == "live"
        )

    def _apply_imu_fusion(self, payload: Dict[str, Any], from_plate_solve: bool) -> Dict[str, Any]:
        """
        Fuse real-time MPU-6050 orientation with the latest plate-solve anchor.
        Never fabricates a solved sky position or alignment before a real Plate Solve anchors the IMU.
        """
        imu = self.imu.get_sample()
        payload["imu"] = imu
        is_test_img = (
            payload.get("camera_source") == "test_image"
            or (self.camera is not None and getattr(self.camera, "source", "camera") == "test_image")
        )
        has_live_align = self._has_live_session_alignment()
        if is_test_img:
            payload["auto_aligned"] = False
            payload["last_auto_align_ts"] = None
            payload.setdefault("solve_source", self._current_solve_source() or "test")
        else:
            payload["auto_aligned"] = has_live_align
            payload["last_auto_align_ts"] = self.last_auto_align_ts if has_live_align else None
            payload["solve_source"] = payload.get("solve_source") or (self.solve_source if has_live_align else None)
            if not from_plate_solve and has_live_align and payload.get("solved") and not payload.get("error"):
                if payload.get("constellation") is None:
                    payload["constellation"] = self.constellation
                if payload.get("constellation_abbr") is None:
                    payload["constellation_abbr"] = self.constellation_abbr
                if payload.get("center_object") is None:
                    payload["center_object"] = self.center_object
            elif not from_plate_solve and (not has_live_align or not payload.get("solved") or payload.get("error")):
                payload["constellation"] = None
                payload["constellation_abbr"] = None
                payload["center_object"] = None

        payload["aligned"] = self.is_aligned()

        if not imu["present"] or is_test_img:
            payload.setdefault("slewing", False)
            payload.setdefault("slew_rate_dps", 0.0)
            return payload

        payload["slewing"] = bool(payload.get("slewing") or imu.get("slewing", False))
        payload["slew_rate_dps"] = round(
            max(float(payload.get("slew_rate_dps") or 0.0), float(imu.get("angular_rate_dps") or 0.0)),
            2,
        )

        lat = float(self.observer_location["lat"])
        lon = float(self.observer_location["lon"])
        now = datetime.now(timezone.utc)

        if from_plate_solve and payload.get("solved") and payload.get("ra") is not None and payload.get("dec") is not None:
            # In live mode, re-anchor on every stationary plate solve.
            # In simulate mode, anchor once so physical MPU-6050 movement is never overwritten.
            if self._imu_anchor is None or (self.mode == "live" and not imu["moving"]):
                alt, az = radec_to_altaz(float(payload["ra"]), float(payload["dec"]), lat, lon, now)
                self._imu_anchor = {
                    "alt": alt,
                    "az": az,
                    "pitch": float(imu["pitch_deg"]),
                    "yaw": float(imu["yaw_deg"]),
                }

        # Do NOT invent a fake anchor or force solved=True before a real Plate Solve has occurred
        if self._imu_anchor is None:
            return payload

        d_pitch = float(imu["pitch_deg"]) - self._imu_anchor["pitch"]
        d_yaw = ((float(imu["yaw_deg"]) - self._imu_anchor["yaw"] + 540.0) % 360.0) - 180.0
        live_alt = max(-89.9, min(89.9, self._imu_anchor["alt"] + d_pitch))
        live_az = (self._imu_anchor["az"] + d_yaw) % 360.0
        live_ra, live_dec = altaz_to_radec(live_alt, live_az, lat, lon, now)

        payload["solved"] = True
        payload["ra"] = round(live_ra, 4)
        payload["dec"] = round(live_dec, 4)
        payload["alt"] = round(live_alt, 2)
        payload["az"] = round(live_az, 2)
        payload["roll"] = round(float(imu["roll_deg"]), 2)
        return payload

    async def _imu_loop(self) -> None:
        """Broadcast live IMU-fused TELEMETRY at 10 Hz while the MPU-6050 is moving."""
        last_pitch = None
        last_yaw = None
        while not self._stop_event.is_set():
            try:
                await asyncio.sleep(0.1)
                if not self.imu.present:
                    continue
                imu = self.imu.get_sample()
                changed = (
                    imu["moving"]
                    or last_pitch is None
                    or abs(imu["pitch_deg"] - last_pitch) >= 0.05
                    or abs(imu["yaw_deg"] - last_yaw) >= 0.05
                )
                if changed and self.last_telemetry:
                    last_pitch = imu["pitch_deg"]
                    last_yaw = imu["yaw_deg"]
                    fused = self._apply_imu_fusion(dict(self.last_telemetry), from_plate_solve=False)
                    self.last_telemetry = fused
                    await self.broadcast(fused)
                    await self.guider.on_telemetry(fused)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("IMU broadcast loop error: %s", exc)

    def _on_sim_motor_step(self, d_az: float, d_alt: float) -> None:
        """Apply simulated StarDrive motor motion directly to the synthetic sky renderer."""
        if self.camera is None or self.camera.backend != "simulator":
            return
        lat = float(self.observer_location["lat"])
        lon = float(self.observer_location["lon"])
        now = datetime.now(timezone.utc)
        with self._solve_lock:
            cur_ra = float(getattr(self.camera, "sim_ra", 83.822))
            cur_dec = float(getattr(self.camera, "sim_dec", -5.391))
            cur_alt, cur_az = radec_to_altaz(cur_ra, cur_dec, lat, lon, now)
            next_alt = max(-89.5, min(89.5, cur_alt + float(d_alt)))
            next_az = (cur_az + float(d_az)) % 360.0
            next_ra, next_dec = altaz_to_radec(next_alt, next_az, lat, lon, now)
            self.camera.set_sim_target(next_ra, next_dec, None)
            self._imu_anchor = None
            if self.solver is not None and self.solver.smoother is not None:
                self.solver.smoother.reset()

    def _get_current_solve_position(self) -> Optional[Dict[str, Any]]:
        """Return latest solved telemetry snapshot for GoTo delta calculation."""
        if self.last_telemetry and self.last_telemetry.get("solved"):
            return dict(self.last_telemetry)
        return None

    def is_aligned(self) -> bool:
        """True when StarFinder has a valid Plate Solve or manual 1-Star Sync alignment."""
        if self.manual_aligned:
            return True
        if self._last_valid_solve is not None:
            return True
        return False

    def _finalize_solve_telemetry(self, telemetry: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
        """Validate solve telemetry, update session alignment ONLY for real live camera solves, and apply IMU fusion."""
        telemetry["false_matches"] = self.false_match_count
        is_test_img = telemetry.get("camera_source") == "test_image"
        frame_source = telemetry.get("solve_source") or self._current_solve_source()
        is_real_live = (not is_test_img) and (frame_source == "live")
        from_plate_solve = False

        if telemetry.get("solved") and not telemetry.get("slewing"):
            valid_solve, reject_reason = self._validate_plate_solve(telemetry)
            if valid_solve:
                if is_test_img:
                    # Never overwrite real telescope alignment / IMU anchor / last_auto_align_ts during test_image
                    telemetry["auto_aligned"] = False
                    telemetry["last_auto_align_ts"] = None
                    telemetry["solve_source"] = frame_source or "test"
                elif is_real_live:
                    self._last_valid_solve = (float(telemetry["ra"]), float(telemetry["dec"]))
                    self.aligned = True
                    self.auto_aligned = True
                    self.last_auto_align_ts = round(time.time(), 3)
                    self.solve_source = "live"
                    self.constellation = telemetry.get("constellation")
                    self.constellation_abbr = telemetry.get("constellation_abbr")
                    self.center_object = telemetry.get("center_object")
                    telemetry["auto_aligned"] = True
                    telemetry["last_auto_align_ts"] = self.last_auto_align_ts
                    telemetry["solve_source"] = "live"
                    from_plate_solve = True
                else:
                    # Simulator / non-live backend: permit simulated GoTo tests without marking real live auto_aligned
                    self._last_valid_solve = (float(telemetry["ra"]), float(telemetry["dec"]))
                    self.aligned = True
                    telemetry["auto_aligned"] = False
                    telemetry["last_auto_align_ts"] = None
                    telemetry["solve_source"] = frame_source or "sim"
                    from_plate_solve = True
            else:
                self.false_match_count += 1
                logger.warning("%s (false_matches=%d)", reject_reason, self.false_match_count)
                telemetry["solved"] = False
                telemetry["auto_aligned"] = False
                telemetry["last_auto_align_ts"] = self.last_auto_align_ts if self._has_live_session_alignment() else None
                telemetry["solve_source"] = self.solve_source if self._has_live_session_alignment() else None
                telemetry["ra"] = None
                telemetry["dec"] = None
                telemetry["roll"] = None
                telemetry["constellation"] = None
                telemetry["constellation_abbr"] = None
                telemetry["center_object"] = None
                telemetry["false_matches"] = self.false_match_count
                telemetry["rejected_reason"] = reject_reason
                telemetry["error"] = reject_reason
                if isinstance(telemetry.get("solver_debug"), dict):
                    dbg = telemetry["solver_debug"]
                    dbg["matched_stars"] = []
                    dbg["matched_asterisms"] = []
                    if isinstance(dbg.get("reasoning_steps"), dict):
                        dbg["reasoning_steps"]["status"] = (
                            "ANTI_TELEPORT"
                            if "Teletrasporto" in str(reject_reason)
                            else "SANITY_CHECK_ALT"
                        )
                        dbg["reasoning_steps"]["reason"] = str(reject_reason)
        elif not telemetry.get("slewing"):
            if not is_test_img:
                self.aligned = False
                self.auto_aligned = False
                self.last_auto_align_ts = None
                self.solve_source = None
                self.constellation = None
                self.constellation_abbr = None
                self.center_object = None
                self._last_valid_solve = None
            telemetry["aligned"] = False
            telemetry["auto_aligned"] = False
            telemetry["last_auto_align_ts"] = None
            telemetry["solve_source"] = (frame_source or "test") if is_test_img else None
            telemetry["constellation"] = None
            telemetry["constellation_abbr"] = None
            telemetry["center_object"] = None
        else:
            has_live = self._has_live_session_alignment()
            telemetry["auto_aligned"] = False if is_test_img else has_live
            telemetry["last_auto_align_ts"] = None if is_test_img else (self.last_auto_align_ts if has_live else None)
            telemetry["solve_source"] = (frame_source or "test") if is_test_img else (self.solve_source if has_live else None)

        telemetry = self._apply_imu_fusion(telemetry, from_plate_solve=from_plate_solve)
        return telemetry, is_test_img

    async def _force_immediate_plate_solve(self, timeout_s: float = 12.0) -> Optional[Dict[str, Any]]:
        """Trigger an immediate camera capture + plate solve for closed-loop optical verification."""
        if self.camera is None or self.solver is None:
            return {"solved": False, "error": "Camera o Plate Solver non inizializzati."}

        with self._solve_lock:
            if self.solver.smoother is not None:
                self.solver.smoother.reset()

        try:
            telemetry = await asyncio.wait_for(
                asyncio.to_thread(self._run_one_cycle_sync),
                timeout=max(0.5, float(timeout_s)),
            )
        except asyncio.TimeoutError:
            return {
                "solved": False,
                "error": f"Timeout acquisizione/plate solving ({timeout_s:.1f}s).",
            }
        except Exception as exc:
            return {"solved": False, "error": f"Errore plate solving: {exc}"}

        telemetry, is_test_img = self._finalize_solve_telemetry(telemetry)
        light_snapshot = {
            k: v for k, v in telemetry.items() if k not in ("preview_frame", "solver_debug")
        }
        if not is_test_img:
            self.last_telemetry = light_snapshot
        await self.broadcast(telemetry)
        return light_snapshot

    async def _solve_loop(self) -> None:
        consecutive_errors = 0
        while not self._stop_event.is_set():
            cycle_start = time.monotonic()

            if self.state == ServerState.ERROR:
                self.transition_to(ServerState.RECOVERY, "attempting automatic recovery")
                await asyncio.sleep(2.0)
                await self.initialize()
                continue

            if self.camera is None or self.solver is None:
                await asyncio.sleep(1.0)
                continue

            # Suspend plate solving while StarDrive is actively slewing/nudging/settling
            if self.motors.is_plate_solver_suspended:
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=0.15)
                except asyncio.TimeoutError:
                    pass
                continue

            try:
                telemetry = await asyncio.to_thread(self._run_one_cycle_sync)
                telemetry, is_test_img = self._finalize_solve_telemetry(telemetry)
                consecutive_errors = 0
                # Store lightweight telemetry snapshot without base64 preview so 10 Hz IMU loop stays tiny.
                # Never overwrite real session last_telemetry with test_image results.
                light_snapshot = {
                    k: v for k, v in telemetry.items() if k not in ("preview_frame", "solver_debug")
                }
                if not is_test_img:
                    self.last_telemetry = light_snapshot
                await self.broadcast(telemetry)
                if not is_test_img:
                    await self.guider.on_telemetry(light_snapshot)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                consecutive_errors += 1
                self.last_error = f"Capture/solve failure: {exc}"
                self.aligned = False
                self.auto_aligned = False
                self.last_auto_align_ts = None
                self.solve_source = None
                self.constellation = None
                self.constellation_abbr = None
                self.center_object = None
                self._last_valid_solve = None
                logger.error("Solve loop error (%d): %s", consecutive_errors, exc)
                err_payload = {
                    "type": "TELEMETRY",
                    "solved": False,
                    "aligned": False,
                    "auto_aligned": False,
                    "last_auto_align_ts": None,
                    "solve_source": None,
                    "constellation": None,
                    "constellation_abbr": None,
                    "center_object": None,
                    "ra": None,
                    "dec": None,
                    "roll": None,
                    "stars": 0,
                    "matches": 0,
                    "solve_ms": 0,
                    "exposure_ms": int(round(self.camera.exposure_ms)),
                    "gain": self.camera.gain,
                    "threshold_sigma": self.camera.threshold_sigma,
                    "mode": self.mode,
                    "state": ServerState.ERROR.value,
                    "error": self.last_error,
                    "version": APP_VERSION,
                }
                self.last_telemetry = err_payload
                await self.broadcast(err_payload)
                await self.guider.on_telemetry(err_payload)
                if consecutive_errors >= 3:
                    self.transition_to(ServerState.ERROR, self.last_error)

            elapsed = time.monotonic() - cycle_start
            wait_s = max(0.05, self.solve_interval - elapsed)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=wait_s)
            except asyncio.TimeoutError:
                pass

    async def broadcast(self, payload: Dict[str, Any]) -> None:
        if not self.clients:
            return
        msg = json.dumps(payload, separators=(",", ":"))
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_str(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)
            self._preview_clients.discard(ws)

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20.0)
        await ws.prepare(request)
        self.clients.add(ws)
        peer = request.remote
        logger.info("WebSocket client connected (%s) | total=%d", peer, len(self.clients))

        # Send latest telemetry, guider & motor status snapshot immediately so UI never starts blank
        try:
            await ws.send_str(json.dumps(self.last_telemetry, separators=(",", ":")))
            await ws.send_str(json.dumps(self.guider.get_status(), separators=(",", ":")))
            await ws.send_str(json.dumps(self.motors.get_status(), separators=(",", ":")))
        except Exception:
            pass

        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    await self._handle_client_message(ws, msg.data)
                elif msg.type == WSMsgType.ERROR:
                    logger.warning("WebSocket error from %s: %s", peer, ws.exception())
        finally:
            self.clients.discard(ws)
            self._preview_clients.discard(ws)
            logger.info("WebSocket client disconnected (%s) | total=%d", peer, len(self.clients))

        return ws

    async def _handle_client_message(self, ws: web.WebSocketResponse, raw: str) -> None:
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("Payload must be a JSON object")
        except Exception as exc:
            await ws.send_json({"type": "ERROR", "error": f"Invalid JSON message: {exc}"})
            return

        msg_type = str(data.get("type", "")).upper()

        if msg_type == "SET_PREVIEW":
            enabled = bool(data.get("enabled", False))
            if enabled:
                self._preview_clients.add(ws)
            else:
                self._preview_clients.discard(ws)
            logger.info(
                "Live camera preview %s (active preview clients=%d)",
                "ENABLED" if enabled else "DISABLED",
                len(self._preview_clients),
            )
            await ws.send_json(
                {
                    "type": "ACK",
                    "for": "SET_PREVIEW",
                    "enabled": enabled,
                    "preview_enabled": self.preview_enabled,
                }
            )
            return

        if msg_type == "SET_LOCATION":
            try:
                lat = float(data.get("lat", self.observer_location["lat"]))
                lon = float(data.get("lon", self.observer_location["lon"]))
                utc = str(data.get("utc") or datetime.now(timezone.utc).isoformat())
                lat = max(-90.0, min(90.0, lat))
                lon = max(-180.0, min(180.0, lon))
                self.observer_location = {"lat": lat, "lon": lon, "utc": utc}
                logger.info("Observer location updated: lat=%.4f, lon=%.4f, utc=%s", lat, lon, utc)
                await ws.send_json({"type": "ACK", "for": "SET_LOCATION", **self.observer_location})
            except Exception as exc:
                await ws.send_json({"type": "ERROR", "error": f"Invalid SET_LOCATION: {exc}"})
            return

        if msg_type == "SET_CAMERA":
            if self.camera is None:
                await ws.send_json({"type": "ERROR", "error": "Camera not initialized yet"})
                return
            try:
                exp = data.get("exposure_ms")
                gain = data.get("gain")
                sigma = data.get("threshold_sigma")
                if data.get("test_solve_timeout_ms") is not None:
                    self.test_solve_timeout_ms = max(
                        1000.0, min(15000.0, float(data["test_solve_timeout_ms"]))
                    )
                updated = self.camera.update_settings(
                    exposure_ms=float(exp) if exp is not None else None,
                    gain=float(gain) if gain is not None else None,
                    threshold_sigma=float(sigma) if sigma is not None else None,
                )
                updated["test_solve_timeout_ms"] = int(round(self.test_solve_timeout_ms))
                logger.info("Camera settings updated: %s", updated)
                await ws.send_json({"type": "ACK", "for": "SET_CAMERA", **updated})
            except Exception as exc:
                await ws.send_json({"type": "ERROR", "error": f"Invalid SET_CAMERA: {exc}"})
            return

        if msg_type == "SIM_SLEW":
            if self.camera is None or self.camera.backend != "simulator":
                await ws.send_json({"type": "ERROR", "error": "SIM_SLEW requires simulation mode"})
                return
            try:
                ra = float(data["ra"]) if "ra" in data and data["ra"] is not None else None
                dec = float(data["dec"]) if "dec" in data and data["dec"] is not None else None
                roll = float(data["roll"]) if "roll" in data and data["roll"] is not None else None
                new_ra, new_dec, new_roll = self.camera.set_sim_target(ra, dec, roll)
                self._imu_anchor = None
                if self.solver and self.solver.smoother:
                    self.solver.smoother.reset()
                logger.info("Simulator slewed to RA=%.3f Dec=%.3f Roll=%.1f", new_ra, new_dec, new_roll)
                await ws.send_json(
                    {"type": "ACK", "for": "SIM_SLEW", "ra": new_ra, "dec": new_dec, "roll": new_roll}
                )
            except Exception as exc:
                await ws.send_json({"type": "ERROR", "error": f"Invalid SIM_SLEW: {exc}"})
            return

        if msg_type == "SIM_DRIFT":
            if self.camera is None or self.camera.backend != "simulator":
                await ws.send_json({"type": "ERROR", "error": "SIM_DRIFT requires simulation mode"})
                return
            enabled = bool(data.get("enabled", True))
            self.camera.set_sim_drift(enabled)
            await ws.send_json({"type": "ACK", "for": "SIM_DRIFT", "enabled": enabled})
            return

        if msg_type in (
            "GUIDE_START",
            "GUIDE_STOP",
            "GUIDE_PAUSE",
            "GUIDE_RESUME",
            "GUIDE_CALIBRATE",
            "GUIDE_CONFIG",
            "GUIDE_PULSE",
            "GUIDE_STATUS",
        ):
            try:
                status = await self._dispatch_guide_command(msg_type, data)
                await ws.send_json({"type": "ACK", "for": msg_type, "guide": status})
            except Exception as exc:
                await ws.send_json({"type": "ERROR", "for": msg_type, "error": str(exc)})
            return

        if msg_type == "SET_ALIGNMENT":
            aligned = bool(data.get("aligned", False))
            self.manual_aligned = aligned
            self.motors.set_manual_aligned(aligned)
            logger.info("Manual alignment state updated: aligned=%s", aligned)
            await ws.send_json(
                {
                    "type": "ACK",
                    "for": "SET_ALIGNMENT",
                    "aligned": self.is_aligned(),
                    "motor": self.motors.get_status(),
                }
            )
            return

        if msg_type in (
            "GOTO_START",
            "DRIVE_TO",
            "SLEW",
            "GOTO_STOP",
            "MOTOR_CONNECT",
            "MOTOR_MOVE_REL",
            "MOTOR_JOYSTICK",
            "MOVE_REL",
            "MOTOR_TRACK",
            "MOTOR_ENABLE",
            "MOTOR_GET_CONFIG",
            "MOTOR_SET_CONFIG",
            "MOTOR_CALIBRATE_STEPS",
            "MOTOR_STATUS",
        ):
            try:
                result = await self._dispatch_motor_command(msg_type, data)
                await ws.send_json({"type": "ACK", "for": msg_type, "motor": result})
            except Exception as exc:
                await ws.send_json({"type": "ERROR", "for": msg_type, "error": str(exc)})
            return

        await ws.send_json({"type": "ERROR", "error": f"Unknown message type: {msg_type}"})

    async def _dispatch_motor_command(self, msg_type: str, data: Dict[str, Any]) -> Dict[str, Any]:
        if msg_type == "MOTOR_STATUS":
            return self.motors.get_status()
        if msg_type == "MOTOR_CONNECT":
            port = str(data.get("port")).strip() if data.get("port") is not None else None
            return await self.motors.reconnect(port=port)
        if msg_type in ("GOTO_START", "DRIVE_TO", "SLEW"):
            if data.get("ra") is None or data.get("dec") is None:
                raise ValueError("GOTO_START/DRIVE_TO richiede 'ra' e 'dec' del bersaglio.")
            return await self.motors.start_goto(
                target_ra=float(data["ra"]),
                target_dec=float(data["dec"]),
                target_name=str(data.get("name") or data.get("target_name") or ""),
                offset_az=float(data.get("offset_az") or 0.0),
                offset_alt=float(data.get("offset_alt") or 0.0),
                tolerance_deg=float(data["tolerance_deg"]) if data.get("tolerance_deg") is not None else None,
            )
        if msg_type in ("MOTOR_MOVE_REL", "MOTOR_JOYSTICK", "MOVE_REL"):
            d_az = float(data.get("d_az", 0.0))
            d_alt = float(data.get("d_alt", 0.0))
            mode = str(data.get("mode") or "nudge")
            spd = float(data["speed_deg_s"]) if data.get("speed_deg_s") is not None else None
            return await self.motors.manual_move_rel(
                d_az=d_az, d_alt=d_alt, mode=mode, speed_deg_s=spd
            )
        if msg_type == "GOTO_STOP":
            return await self.motors.emergency_stop(str(data.get("reason") or "Stop di emergenza da PWA"))
        if msg_type == "MOTOR_TRACK":
            enabled = bool(data.get("enabled", True))
            ra = float(data["ra"]) if data.get("ra") is not None else None
            dec = float(data["dec"]) if data.get("dec") is not None else None
            return await self.motors.toggle_tracking(
                enabled=enabled,
                target_ra=ra,
                target_dec=dec,
                target_name=str(data.get("name") or ""),
            )
        if msg_type == "MOTOR_ENABLE":
            enabled = bool(data.get("enabled", True))
            return await self.motors.set_motors_enabled(enabled)
        if msg_type == "MOTOR_GET_CONFIG":
            cfg = await self.motors.get_config()
            status = self.motors.get_status()
            status["config"] = cfg
            return status
        if msg_type == "MOTOR_SET_CONFIG":
            cfg = await self.motors.set_config(data)
            status = self.motors.get_status()
            status["config"] = cfg
            return status
        if msg_type == "MOTOR_CALIBRATE_STEPS":
            test_az = float(data.get("test_deg_az", 5.0))
            test_alt = float(data.get("test_deg_alt", 5.0))
            report = await self.motors.calibrate_steps_from_sky(
                test_deg_az=test_az,
                test_deg_alt=test_alt,
            )
            status = self.motors.get_status()
            status["calibration_report"] = report
            return status
        raise ValueError(f"Comando motore non supportato: {msg_type}")

    async def _dispatch_guide_command(self, msg_type: str, data: Dict[str, Any]) -> Dict[str, Any]:
        if msg_type == "GUIDE_STATUS":
            return self.guider.get_status()
        if msg_type == "GUIDE_START":
            ra = float(data["ra"]) if data.get("ra") is not None else None
            dec = float(data["dec"]) if data.get("dec") is not None else None
            return await self.guider.start_guiding(target_ra=ra, target_dec=dec)
        if msg_type == "GUIDE_STOP":
            return await self.guider.stop_guiding(str(data.get("reason") or "Stopped via API"))
        if msg_type == "GUIDE_PAUSE":
            return await self.guider.pause_guiding(str(data.get("reason") or "Paused via API"))
        if msg_type == "GUIDE_RESUME":
            return await self.guider.resume_guiding()
        if msg_type == "GUIDE_CALIBRATE":
            pulse_ms = int(data.get("pulse_ms", 300))
            return await self.guider.start_calibration(test_pulse_ms=pulse_ms)
        if msg_type == "GUIDE_CONFIG":
            allowed = {
                k: data[k]
                for k in (
                    "deadband",
                    "deadband_arcsec",
                    "gain_ra",
                    "gain_dec",
                    "min_pulse_ms",
                    "max_pulse_ms",
                    "min_correction_interval_ms",
                    "max_missed_frames",
                    "invert_ra",
                    "invert_dec",
                )
                if k in data
            }
            return self.guider.update_config(**allowed)
        if msg_type == "GUIDE_PULSE":
            direction = str(data.get("direction", ""))
            duration_ms = int(data.get("duration_ms", 200))
            await self.guider.execute_pulse(direction=direction, duration_ms=duration_ms)
            return self.guider.get_status()
        raise ValueError(f"Unsupported guide command: {msg_type}")

    async def handle_api_status(self, _request: web.Request) -> web.Response:
        return web.json_response(
            {
                "version": APP_VERSION,
                "state": self.state.value,
                "mode": self.mode,
                "backend": self.camera.backend if self.camera else "none",
                "clients": len(self.clients),
                "observer": self.observer_location,
                "telemetry": self.last_telemetry,
                "false_matches": self.false_match_count,
                "camera_profile": self.get_camera_profile_info(),
                "camera_source": self.camera.get_source_info() if self.camera else {"source": "camera"},
                "imu": self.imu.get_sample(),
                "aligned": self.is_aligned(),
                "auto_aligned": self.auto_aligned,
                "last_auto_align_ts": self.last_auto_align_ts,
                "solve_source": self.solve_source,
                "constellation": self.constellation,
                "center_object": self.center_object,
                "guide": self.guider.get_status(),
                "motor": self.motors.get_status(),
                "https": {
                    "enabled": self.https_active,
                    "port": self.ssl_port if self.https_active else None,
                    "cert_url": "/starfinder.crt" if self.ssl_cert_path and self.ssl_cert_path.is_file() else None,
                },
                "error": self.last_error,
            }
        )

    def list_sample_sky_images(self) -> Dict[str, Any]:
        """List available static sky test images in `tests/sample_sky/` with optional metadata.json."""
        meta_map: Dict[str, Dict[str, Any]] = {}
        meta_path = self.sample_sky_dir / "metadata.json"
        if meta_path.is_file():
            try:
                raw_meta = json.loads(meta_path.read_text(encoding="utf-8"))
                for item in raw_meta.get("images", []):
                    if isinstance(item, dict) and item.get("filename"):
                        meta_map[str(item["filename"])] = item
            except Exception as exc:
                logger.warning("Could not parse %s: %s", meta_path, exc)

        items = []
        if self.sample_sky_dir.is_dir():
            for p in sorted(self.sample_sky_dir.iterdir()):
                if not p.is_file() or p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".fits", ".fit"):
                    continue
                m = meta_map.get(p.name, {})
                items.append(
                    {
                        "filename": p.name,
                        "label": str(m.get("label") or p.name),
                        "fov_deg": m.get("fov_deg"),
                        "notes": str(m.get("notes") or ""),
                        "size_bytes": p.stat().st_size,
                    }
                )
        return {
            "ok": True,
            "source": self.camera.source if self.camera else "camera",
            "test_image_name": self.camera.test_image_name if self.camera else None,
            "test_solve_timeout_ms": int(round(self.test_solve_timeout_ms)),
            "images": items,
        }

    async def handle_camera_test_images_get(self, _request: web.Request) -> web.Response:
        return web.json_response(self.list_sample_sky_images())

    async def handle_camera_test_image_post(self, request: web.Request) -> web.Response:
        """
        Activate static test sky image mode from either:
          - multipart/form-data upload (`file` + optional `fov_deg`)
          - JSON payload: `{"sample": "filename"}` or `{"image_base64": "...", "filename": "..."}`
            or `{"source": "camera"}` / `{"clear": true}` to restore live camera.
        Runs immediate plate solving and broadcasts updated TELEMETRY + MOTOR_STATUS.
        """
        if self.camera is None or self.solver is None:
            return web.json_response({"ok": False, "error": "Camera o Plate Solver non inizializzati."}, status=503)

        try:
            ct = (request.content_type or "").lower()
            if ct.startswith("multipart/"):
                reader = await request.multipart()
                file_bytes = b""
                filename = "uploaded_sky.png"
                fov_deg = None
                while True:
                    part = await reader.next()
                    if part is None:
                        break
                    if part.name == "file":
                        filename = Path(part.filename or filename).name
                        chunks = []
                        total = 0
                        while True:
                            chunk = await part.read_chunk(65536)
                            if not chunk:
                                break
                            total += len(chunk)
                            if total > 15 * 1024 * 1024:
                                raise ValueError("Immagine troppo grande (max 15 MB).")
                            chunks.append(chunk)
                        file_bytes = b"".join(chunks)
                    elif part.name == "fov_deg":
                        raw_fov = (await part.text()).strip()
                        if raw_fov:
                            fov_deg = float(raw_fov)
                    elif part.name in ("solve_timeout_ms", "test_solve_timeout_ms"):
                        raw_to = (await part.text()).strip()
                        if raw_to:
                            self.test_solve_timeout_ms = max(1000.0, min(15000.0, float(raw_to)))
                if not file_bytes:
                    raise ValueError("Nessun file immagine ricevuto nel campo 'file'.")
                with self._solve_lock:
                    src_info = self.camera.set_test_image_from_bytes(file_bytes, name=filename, fov_deg=fov_deg)
            else:
                data = await request.json()
                if not isinstance(data, dict):
                    raise ValueError("Il payload JSON deve essere un oggetto.")
                if data.get("clear") or str(data.get("source", "")).lower() == "camera":
                    with self._solve_lock:
                        src_info = self.camera.clear_test_image()
                        if self.solver.smoother is not None:
                            self.solver.smoother.reset()
                    telemetry = await self._force_immediate_plate_solve(timeout_s=10.0)
                    await self.broadcast(self.motors.get_status())
                    return web.json_response({"ok": True, "camera_source": src_info, "telemetry": telemetry})

                fov_deg = float(data["fov_deg"]) if data.get("fov_deg") is not None else None
                if data.get("solve_timeout_ms") is not None:
                    self.test_solve_timeout_ms = max(1000.0, min(15000.0, float(data["solve_timeout_ms"])))
                elif data.get("test_solve_timeout_ms") is not None:
                    self.test_solve_timeout_ms = max(1000.0, min(15000.0, float(data["test_solve_timeout_ms"])))
                if data.get("sample"):
                    sample_name = Path(str(data["sample"])).name
                    target = (self.sample_sky_dir / sample_name).resolve()
                    target.relative_to(self.sample_sky_dir.resolve())
                    if not target.is_file():
                        raise ValueError(f"Immagine di test non trovata in tests/sample_sky/: {sample_name}")
                    with self._solve_lock:
                        src_info = self.camera.set_test_image_from_path(target, name=sample_name, fov_deg=fov_deg)
                elif data.get("image_base64"):
                    b64_raw = str(data["image_base64"])
                    if "," in b64_raw and b64_raw.startswith("data:"):
                        b64_raw = b64_raw.split(",", 1)[1]
                    raw_bytes = base64.b64decode(b64_raw)
                    fname = Path(str(data.get("filename") or "uploaded_sky.png")).name
                    with self._solve_lock:
                        src_info = self.camera.set_test_image_from_bytes(raw_bytes, name=fname, fov_deg=fov_deg)
                else:
                    raise ValueError("Specificare 'sample', 'image_base64', upload 'file' oppure 'source: camera'.")

            wait_timeout = max(24.0, (self.test_solve_timeout_ms / 1000.0) * 2.0 + 4.0)
            telemetry = await self._force_immediate_plate_solve(timeout_s=wait_timeout)
            await self.broadcast(self.motors.get_status())
            return web.json_response(
                {
                    "ok": True,
                    "camera_source": src_info,
                    "test_solve_timeout_ms": int(round(self.test_solve_timeout_ms)),
                    "telemetry": telemetry,
                    "aligned": self.is_aligned(),
                }
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:
            logger.exception("Failed loading test sky image")
            return web.json_response({"ok": False, "error": f"Errore caricamento immagine di test: {exc}"}, status=500)

    async def handle_camera_source_post(self, request: web.Request) -> web.Response:
        if self.camera is None:
            return web.json_response({"ok": False, "error": "Camera non inizializzata."}, status=503)
        try:
            data = await request.json()
            source = str(data.get("source") or data.get("set_camera_mode") or "camera").strip().lower()
            if source in ("camera", "live") or bool(data.get("exit_test_mode")):
                with self._solve_lock:
                    info = self.camera.clear_test_image()
                    if self.solver and self.solver.smoother:
                        self.solver.smoother.reset()
                telemetry = await self._force_immediate_plate_solve(timeout_s=10.0)
                await self.broadcast(self.motors.get_status())
                return web.json_response({"ok": True, "camera_source": info, "telemetry": telemetry})
            raise ValueError("Per attivare 'test_image' usa POST /api/camera/test-image.")
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_camera_profile_get(self, _request: web.Request) -> web.Response:
        return web.json_response(self.get_camera_profile_info())

    async def handle_camera_profile_post(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError("Il corpo JSON deve essere un oggetto.")
            profile_id = str(data.get("profile", "")).strip()
            info = await self.set_camera_profile(profile_id)
            return web.json_response(info)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:
            logger.exception("Camera profile switch failed")
            return web.json_response({"ok": False, "error": f"Errore cambio ottica: {exc}"}, status=500)

    async def handle_guide_status(self, _request: web.Request) -> web.Response:
        return web.json_response(self.guider.get_status())

    async def handle_guide_command(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError("Request body must be a JSON object")
            cmd = str(data.get("type") or data.get("command") or "").upper()
            if not cmd.startswith("GUIDE_"):
                cmd = f"GUIDE_{cmd}" if cmd else ""
            status = await self._dispatch_guide_command(cmd, data)
            return web.json_response({"ok": True, "guide": status})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_motor_status(self, _request: web.Request) -> web.Response:
        return web.json_response(self.motors.get_status())

    async def handle_motor_config_get(self, _request: web.Request) -> web.Response:
        try:
            cfg = await self.motors.get_config()
            return web.json_response({"ok": True, "config": cfg, "motor": self.motors.get_status()})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_motor_config_post(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError("Il payload JSON deve essere un oggetto.")
            cfg = await self.motors.set_config(data)
            return web.json_response({"ok": True, "config": cfg, "motor": self.motors.get_status()})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_motor_command(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError("Il payload JSON deve essere un oggetto.")
            cmd = str(data.get("type") or data.get("command") or "").upper()
            status = await self._dispatch_motor_command(cmd, data)
            return web.json_response({"ok": True, "motor": status})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_stardrive_connect(self, request: web.Request) -> web.Response:
        try:
            port: Optional[str] = None
            if request.can_read_body:
                try:
                    data = await request.json()
                    if isinstance(data, dict) and data.get("port") is not None:
                        port = str(data["port"]).strip() or None
                except Exception:
                    pass
            status = await self.motors.reconnect(port=port)
            ok = bool(status.get("connected"))
            return web.json_response(
                {
                    "ok": ok,
                    "motor": status,
                    "error": None if ok else status.get("last_error") or "StarDrive non rilevato su USB.",
                },
                status=200 if ok else 503,
            )
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def handle_stardrive_slew(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError("Il payload JSON deve essere un oggetto.")
            status = await self._dispatch_motor_command("GOTO_START", data)
            return web.json_response({"ok": True, "motor": status})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_stardrive_nudge(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError("Il payload JSON deve essere un oggetto.")
            status = await self._dispatch_motor_command("MOTOR_MOVE_REL", data)
            return web.json_response({"ok": True, "motor": status})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_stardrive_stop(self, request: web.Request) -> web.Response:
        reason = "Stop di emergenza da REST API"
        if request.can_read_body:
            try:
                data = await request.json()
                if isinstance(data, dict) and data.get("reason"):
                    reason = str(data["reason"])
            except Exception:
                pass
        status = await self.motors.emergency_stop(reason)
        return web.json_response({"ok": True, "motor": status})

    async def handle_network_status(self, _request: web.Request) -> web.Response:
        return web.json_response(await self.network.get_status())

    async def handle_wifi_scan(self, _request: web.Request) -> web.Response:
        res = await self.network.scan_wifi()
        return web.json_response(res, status=200 if res.get("ok") else 500)

    async def handle_wifi_connect(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError("Payload JSON non valido")
            ssid = str(data.get("ssid") or "").strip()
            password = str(data.get("password") or "")
            res = await self.network.request_connect_wifi(ssid=ssid, password=password)
            status_code = 409 if res.get("status") == "busy" else 200
            return web.json_response(res, status=status_code)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_network_hotspot(self, _request: web.Request) -> web.Response:
        res = await self.network.request_hotspot_mode()
        status_code = 409 if res.get("status") == "busy" else 200
        return web.json_response(res, status=status_code)

    async def handle_system_update_check(self, _request: web.Request) -> web.Response:
        res = await self.network.check_system_update()
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def handle_system_update(self, _request: web.Request) -> web.Response:
        res = await self.network.run_system_update()
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def handle_static(self, request: web.Request) -> web.StreamResponse:
        """
        Serve static PWA files from `../pwa-client` safely with exact MIME types.
        Serves `index.html` at `/` and `/.well-known/assetlinks.json` directly.
        """
        rel_path = request.match_info.get("path", "").lstrip("/")
        if rel_path == "":
            rel_path = "index.html"

        try:
            target = (self.pwa_dir / rel_path).resolve()
            target.relative_to(self.pwa_dir)
        except Exception:
            raise web.HTTPForbidden(text="Access denied")

        if target.is_dir():
            target = target / "index.html"

        if not target.is_file():
            raise web.HTTPNotFound(text=f"Asset not found: /{rel_path}")

        content_type, _ = mimetypes.guess_type(str(target))
        if target.name == "assetlinks.json" or target.suffix == ".json":
            content_type = "application/json"
        elif target.suffix == ".webmanifest":
            content_type = "application/manifest+json"

        headers = {"Cache-Control": "no-cache" if target.name in ("sw.js", "index.html") else "public, max-age=3600"}
        if content_type:
            headers["Content-Type"] = content_type

        return web.FileResponse(path=target, headers=headers)

    async def handle_cert_download(self, _request: web.Request) -> web.StreamResponse:
        """Serve the public self-signed X.509 certificate for easy iOS/Android trust installation."""
        if not self.ssl_cert_path or not self.ssl_cert_path.is_file():
            raise web.HTTPNotFound(text="SSL certificate not configured on this server")
        return web.FileResponse(
            path=self.ssl_cert_path,
            headers={
                "Content-Type": "application/x-x509-ca-cert",
                "Content-Disposition": 'attachment; filename="starfinder.crt"',
                "Cache-Control": "no-cache",
            },
        )

    async def handle_captive_portal(self, request: web.Request) -> web.StreamResponse:
        """Redirect OS captive-portal connectivity checks directly to the StarFinder PWA."""
        host = request.host or "192.168.4.1"
        if host not in ("192.168.4.1", "starfinder.local") and not host.startswith("localhost") and not host.startswith("127.0.0.1"):
            target = "http://192.168.4.1/"
        else:
            target = "/"
        raise web.HTTPFound(location=target)

    def create_app(self) -> web.Application:
        @web.middleware
        async def cors_middleware(request: web.Request, handler):
            if request.method == "OPTIONS" and request.path.startswith("/api/"):
                resp = web.Response(status=204)
            else:
                resp = await handler(request)
            if request.path.startswith("/api/"):
                resp.headers["Access-Control-Allow-Origin"] = "*"
                resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
                resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
                resp.headers["Cache-Control"] = "no-store"
            return resp

        app = web.Application(middlewares=[cors_middleware])
        app.on_startup.append(self.start_background_loop)
        app.on_shutdown.append(self.stop_background_loop)

        app.router.add_get("/ws", self.handle_ws)
        app.router.add_get("/api/status", self.handle_api_status)
        app.router.add_get("/api/camera/profile", self.handle_camera_profile_get)
        app.router.add_post("/api/camera/profile", self.handle_camera_profile_post)
        app.router.add_get("/api/camera/test-images", self.handle_camera_test_images_get)
        app.router.add_post("/api/camera/test-image", self.handle_camera_test_image_post)
        app.router.add_post("/api/camera/source", self.handle_camera_source_post)
        app.router.add_get("/api/guide/status", self.handle_guide_status)
        app.router.add_post("/api/guide/command", self.handle_guide_command)
        app.router.add_get("/api/motor/status", self.handle_motor_status)
        app.router.add_get("/api/motor/config", self.handle_motor_config_get)
        app.router.add_post("/api/motor/config", self.handle_motor_config_post)
        app.router.add_post("/api/motor/command", self.handle_motor_command)
        app.router.add_get("/api/stardrive/status", self.handle_motor_status)
        app.router.add_post("/api/stardrive/connect", self.handle_stardrive_connect)
        app.router.add_get("/api/stardrive/config", self.handle_motor_config_get)
        app.router.add_post("/api/stardrive/config", self.handle_motor_config_post)
        app.router.add_post("/api/stardrive/slew", self.handle_stardrive_slew)
        app.router.add_post("/api/stardrive/nudge", self.handle_stardrive_nudge)
        app.router.add_post("/api/stardrive/stop", self.handle_stardrive_stop)
        app.router.add_get("/api/network/status", self.handle_network_status)
        app.router.add_get("/api/wifi/scan", self.handle_wifi_scan)
        app.router.add_post("/api/wifi/connect", self.handle_wifi_connect)
        app.router.add_post("/api/network/hotspot", self.handle_network_hotspot)
        app.router.add_get("/api/update/check", self.handle_system_update_check)
        app.router.add_get("/api/system/update/check", self.handle_system_update_check)
        app.router.add_post("/api/system/update", self.handle_system_update)
        app.router.add_get("/cert", self.handle_cert_download)
        app.router.add_get("/starfinder.crt", self.handle_cert_download)
        # Captive-portal probe endpoints (Android / iOS / macOS / Windows)
        for probe in (
            "/generate_204",
            "/gen_204",
            "/hotspot-detect.html",
            "/library/test/success.html",
            "/connecttest.txt",
            "/ncsi.txt",
            "/redirect",
        ):
            app.router.add_get(probe, self.handle_captive_portal)
        app.router.add_get("/", self.handle_static)
        app.router.add_get("/{path:.*}", self.handle_static)
        return app


def parse_args() -> argparse.Namespace:
    base_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(
        description="StarFinder v0.1.0 WebSocket Telemetry & PWA Static Server"
    )
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8080, help="HTTP/WS port (default: 8080)")
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="Run with built-in synthetic night-sky starfield renderer",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"Path to star database .npz (default: {DEFAULT_DB_PATH})",
    )
    parser.add_argument(
        "--pwa-dir",
        type=Path,
        default=base_dir.parent / "pwa-client",
        help="Directory containing PWA static files (default: ../pwa-client)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="Target night solve cycle interval in seconds (default: 1.0 = 1.0 FPS)",
    )
    parser.add_argument(
        "--uart-port",
        default=None,
        help="LX200 UART port override (e.g. /dev/serial0, /dev/ttyUSB0, mock)",
    )
    parser.add_argument(
        "--uart-baud",
        type=int,
        default=None,
        help="LX200 UART baud rate override (e.g. 9600, 115200)",
    )
    parser.add_argument(
        "--motor-port",
        default=None,
        help="StarDrive USB serial port override (e.g. /dev/starfinder_motors, /dev/ttyACM0, COM4)",
    )
    parser.add_argument(
        "--motor-baud",
        type=int,
        default=115200,
        help="StarDrive USB NDJSON baud rate (default: 115200)",
    )
    parser.add_argument(
        "--ssl-port",
        type=int,
        default=None,
        help="HTTPS/WSS port (default: 443 when --port 80 and cert exists; 0 to disable)",
    )
    parser.add_argument(
        "--ssl-cert",
        type=Path,
        default=None,
        help="Path to PEM SSL certificate (default: /etc/starfinder/ssl/cert.pem or ./ssl/cert.pem)",
    )
    parser.add_argument(
        "--ssl-key",
        type=Path,
        default=None,
        help="Path to PEM SSL private key (default: /etc/starfinder/ssl/key.pem or ./ssl/key.pem)",
    )
    return parser.parse_args()


def _resolve_ssl_files(
    cert_arg: Optional[Path], key_arg: Optional[Path]
) -> Tuple[Optional[Path], Optional[Path]]:
    """Locate existing cert.pem / key.pem from CLI, env vars, /etc/starfinder/ssl, or pi-server/ssl."""
    base_dir = Path(__file__).resolve().parent
    env_cert = os.environ.get("STARFINDER_SSL_CERT")
    env_key = os.environ.get("STARFINDER_SSL_KEY")

    candidates = []
    if cert_arg and key_arg:
        candidates.append((Path(cert_arg), Path(key_arg)))
    if env_cert and env_key:
        candidates.append((Path(env_cert), Path(env_key)))
    candidates.append((Path("/etc/starfinder/ssl/cert.pem"), Path("/etc/starfinder/ssl/key.pem")))
    candidates.append((base_dir / "ssl" / "cert.pem", base_dir / "ssl" / "key.pem"))

    for c_path, k_path in candidates:
        if c_path.is_file() and k_path.is_file():
            return c_path, k_path
    return None, None


async def _serve_dual(server: StarFinderServer, host: str, http_port: int, ssl_port: Optional[int]) -> None:
    app = server.create_app()
    runner = web.AppRunner(app)
    await runner.setup()

    sites = []
    try:
        http_site = web.TCPSite(runner, host=host, port=http_port)
        await http_site.start()
        sites.append(http_site)
        logger.info("HTTP/WS listening on http://%s:%d", host, http_port)

        if ssl_port and ssl_port > 0 and server.ssl_cert_path and server.ssl_key_path:
            try:
                ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ssl_ctx.load_cert_chain(str(server.ssl_cert_path), str(server.ssl_key_path))
                https_site = web.TCPSite(runner, host=host, port=ssl_port, ssl_context=ssl_ctx)
                await https_site.start()
                sites.append(https_site)
                server.https_active = True
                logger.info(
                    "HTTPS/WSS listening on https://%s:%d (cert=%s)",
                    host,
                    ssl_port,
                    server.ssl_cert_path,
                )
            except Exception as exc:
                server.https_active = False
                logger.error("Failed to start HTTPS/WSS on port %d: %s (HTTP remains active)", ssl_port, exc)

        stop_evt = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_evt.set)
            except (NotImplementedError, RuntimeError):
                pass

        await stop_evt.wait()
    finally:
        await runner.cleanup()


def main() -> int:
    args = parse_args()
    cert_path, key_path = _resolve_ssl_files(args.ssl_cert, args.ssl_key)
    ssl_port = args.ssl_port
    if ssl_port is None and cert_path and key_path:
        ssl_port = 443 if args.port == 80 else 8443

    server = StarFinderServer(
        db_path=args.db,
        pwa_dir=args.pwa_dir,
        simulate=args.simulate,
        solve_interval=args.interval,
        uart_port=args.uart_port,
        uart_baud=args.uart_baud,
        ssl_cert=cert_path,
        ssl_key=key_path,
        ssl_port=ssl_port,
        motor_port=args.motor_port,
        motor_baud=args.motor_baud,
    )
    logger.info(
        "Starting StarFinder %s (mode=%s, pwa=%s)",
        APP_VERSION,
        "simulate" if args.simulate else "live",
        args.pwa_dir.resolve(),
    )
    try:
        asyncio.run(_serve_dual(server, args.host, args.port, ssl_port))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
