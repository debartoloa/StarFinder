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
import json
import logging
import mimetypes
import os
import signal
import ssl
import sys
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

from aiohttp import WSMsgType, web

from build_db import APP_VERSION, DEFAULT_OUTPUT as DEFAULT_DB_PATH, build_database
from camera_capture import CameraCapture
from config import GuiderConfig, UARTConfig
from guider import Autoguider
from imu_mpu6050 import MPU6050Reader, altaz_to_radec, radec_to_altaz
from network_manager import NetworkManagerController
from plate_solver import PlateSolver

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
        solve_interval: float = 0.5,
        uart_port: Optional[str] = None,
        uart_baud: Optional[int] = None,
        ssl_cert: Optional[Path] = None,
        ssl_key: Optional[Path] = None,
        ssl_port: Optional[int] = None,
    ) -> None:
        self.db_path = Path(db_path)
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

        self.camera: Optional[CameraCapture] = None
        self.solver: Optional[PlateSolver] = None
        self.imu = MPU6050Reader(bus=1, address=0x68, poll_hz=25.0)
        self._imu_anchor: Optional[Dict[str, float]] = None
        self._solve_task: Optional[asyncio.Task] = None
        self._imu_task: Optional[asyncio.Task] = None
        self._boot_net_task: Optional[asyncio.Task] = None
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

        # Observer location state (updated by client via SET_LOCATION)
        self.observer_location: Dict[str, Any] = {
            "lat": 39.81,
            "lon": 16.20,
            "utc": datetime.now(timezone.utc).isoformat(),
        }
        self.last_telemetry: Dict[str, Any] = {
            "type": "TELEMETRY",
            "solved": False,
            "ra": None,
            "dec": None,
            "roll": None,
            "stars": 0,
            "matches": 0,
            "solve_ms": 0,
            "exposure_ms": 600,
            "gain": 4.0,
            "threshold_sigma": 6.0,
            "mode": "simulate" if simulate else "live",
            "state": self.state.value,
            "error": "Initializing StarFinder...",
            "version": APP_VERSION,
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
    def mode(self) -> str:
        if self.camera is not None and self.camera.backend == "simulator":
            return "simulate"
        return "simulate" if self.requested_simulate else "live"

    async def initialize(self) -> None:
        self.transition_to(ServerState.INITIALIZING, "loading star DB and camera")
        try:
            if not self.db_path.exists():
                logger.info("Star DB missing at %s; building automatically...", self.db_path)
                await asyncio.to_thread(build_database, self.db_path)

            self.solver = await asyncio.to_thread(
                PlateSolver,
                self.db_path,
                60.0,
                6.0,
                0.005,
                1000.0,
                True,  # enable quaternion smoothing for steady Push-To readout
            )
            self.camera = await asyncio.to_thread(
                CameraCapture,
                640,
                480,
                600.0,
                4.0,
                6.0,
                self.requested_simulate,
                self.db_path,
            )

            self.last_error = None
            if self.camera.backend == "simulator":
                self.transition_to(ServerState.SIMULATING, f"backend={self.camera.backend}")
            else:
                self.transition_to(ServerState.LIVE, f"backend={self.camera.backend}")
        except Exception as exc:
            self.last_error = f"Initialization failed: {exc}"
            logger.exception("Server initialization failed")
            self.transition_to(ServerState.ERROR, self.last_error)

    async def start_background_loop(self, _app: web.Application) -> None:
        await self.initialize()
        await asyncio.to_thread(self.imu.start)
        self.guider.start(asyncio.get_running_loop())
        self._stop_event.clear()
        self._solve_task = asyncio.create_task(self._solve_loop(), name="starfinder-solve-loop")
        if self.imu.present:
            self._imu_task = asyncio.create_task(self._imu_loop(), name="starfinder-imu-loop")
        self._boot_net_task = asyncio.create_task(
            self.network.ensure_boot_connectivity(wait_seconds=15.0),
            name="starfinder-boot-network",
        )

    async def stop_background_loop(self, _app: web.Application) -> None:
        self._stop_event.set()
        for task_attr in ("_boot_net_task", "_imu_task", "_solve_task"):
            task = getattr(self, task_attr)
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                setattr(self, task_attr, None)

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

    def _run_one_cycle_sync(self) -> Dict[str, Any]:
        """Execute one synchronous capture + plate-solve cycle in a worker thread."""
        assert self.camera is not None and self.solver is not None
        t0 = time.perf_counter()
        frame = self.camera.capture_frame()
        res = self.solver.solve_image(frame, threshold_sigma=self.camera.threshold_sigma)
        total_ms = int(round((time.perf_counter() - t0) * 1000.0))

        cam_cfg = self.camera.get_settings()
        payload: Dict[str, Any] = {
            "type": "TELEMETRY",
            "solved": bool(res["solved"]),
            "ra": round(float(res["RA"]), 4) if res["RA"] is not None else None,
            "dec": round(float(res["Dec"]), 4) if res["Dec"] is not None else None,
            "roll": round(float(res["Roll"]), 2) if res["Roll"] is not None else None,
            "stars": int(res["Stars"]),
            "matches": int(res["Matches"]),
            "fov": res["FOV"],
            "solve_ms": int(round(float(res["T_extract"]) + float(res["T_solve"]))) or total_ms,
            "exposure_ms": int(round(cam_cfg["exposure_ms"])),
            "gain": cam_cfg["gain"],
            "threshold_sigma": cam_cfg["threshold_sigma"],
            "mode": self.mode,
            "state": self.state.value,
            "version": APP_VERSION,
        }
        if res.get("error"):
            payload["error"] = str(res["error"])
        return payload

    def _apply_imu_fusion(self, payload: Dict[str, Any], from_plate_solve: bool) -> Dict[str, Any]:
        """
        Fuse real-time MPU-6050 orientation with the latest plate-solve anchor.
        Works in both `live` and `--simulate` modes whenever 0x68 is present on I2C1.
        """
        imu = self.imu.get_sample()
        payload["imu"] = imu
        if not imu["present"]:
            return payload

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

        if self._imu_anchor is None:
            self._imu_anchor = {
                "alt": max(0.0, min(89.9, abs(float(imu["pitch_deg"])))),
                "az": 180.0,
                "pitch": float(imu["pitch_deg"]),
                "yaw": float(imu["yaw_deg"]),
            }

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

            try:
                telemetry = await asyncio.to_thread(self._run_one_cycle_sync)
                telemetry = self._apply_imu_fusion(telemetry, from_plate_solve=True)
                consecutive_errors = 0
                self.last_telemetry = telemetry
                await self.broadcast(telemetry)
                await self.guider.on_telemetry(telemetry)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                consecutive_errors += 1
                self.last_error = f"Capture/solve failure: {exc}"
                logger.error("Solve loop error (%d): %s", consecutive_errors, exc)
                err_payload = {
                    "type": "TELEMETRY",
                    "solved": False,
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

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20.0)
        await ws.prepare(request)
        self.clients.add(ws)
        peer = request.remote
        logger.info("WebSocket client connected (%s) | total=%d", peer, len(self.clients))

        # Send latest telemetry & guider snapshot immediately so UI never starts blank
        try:
            await ws.send_str(json.dumps(self.last_telemetry, separators=(",", ":")))
            await ws.send_str(json.dumps(self.guider.get_status(), separators=(",", ":")))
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
                updated = self.camera.update_settings(
                    exposure_ms=float(exp) if exp is not None else None,
                    gain=float(gain) if gain is not None else None,
                    threshold_sigma=float(sigma) if sigma is not None else None,
                )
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

        await ws.send_json({"type": "ERROR", "error": f"Unknown message type: {msg_type}"})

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
                "imu": self.imu.get_sample(),
                "guide": self.guider.get_status(),
                "https": {
                    "enabled": self.https_active,
                    "port": self.ssl_port if self.https_active else None,
                    "cert_url": "/starfinder.crt" if self.ssl_cert_path and self.ssl_cert_path.is_file() else None,
                },
                "error": self.last_error,
            }
        )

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
            return web.json_response(res)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_network_hotspot(self, _request: web.Request) -> web.Response:
        return web.json_response(await self.network.request_hotspot_mode())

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
        app.router.add_get("/api/guide/status", self.handle_guide_status)
        app.router.add_post("/api/guide/command", self.handle_guide_command)
        app.router.add_get("/api/network/status", self.handle_network_status)
        app.router.add_get("/api/wifi/scan", self.handle_wifi_scan)
        app.router.add_post("/api/wifi/connect", self.handle_wifi_connect)
        app.router.add_post("/api/network/hotspot", self.handle_network_hotspot)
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
        default=0.5,
        help="Target solve cycle interval in seconds (default: 0.5)",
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
