#!/usr/bin/env python3
"""
StarFinder — StarDrive Motor Controller & Closed-Loop GoTo FSM

Manages NDJSON protocol communication with the external StarDrive module
(ESP32 + 2x TMC2209) over any `MotorTransport` (USB Serial today, Wi-Fi
tomorrow, or SimulatedMotorTransport) and implements the closed-loop GoTo
state machine:

  DISCONNECTED -> IDLE -> SLEWING -> SETTLING -> VERIFYING -> NUDGING (up to 3x) -> TRACKING
                                                                                \\-> ERROR

When StarDrive is not connected, StarFinder operates unmodified in Push-To mode.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import math
import time
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from imu_mpu6050 import radec_to_altaz
from motor_transport import MotorTransport, UsbSerialTransport

logger = logging.getLogger("starfinder.motor.controller")


class GoToState(str, Enum):
    DISCONNECTED = "DISCONNECTED"
    IDLE = "IDLE"
    SLEWING = "SLEWING"
    SETTLING = "SETTLING"
    VERIFYING = "VERIFYING"
    NUDGING = "NUDGING"
    TRACKING = "TRACKING"
    ERROR = "ERROR"


_ALLOWED_GOTO_TRANSITIONS = {
    GoToState.DISCONNECTED: {GoToState.IDLE, GoToState.ERROR},
    GoToState.IDLE: {
        GoToState.DISCONNECTED,
        GoToState.SLEWING,
        GoToState.TRACKING,
        GoToState.ERROR,
    },
    GoToState.SLEWING: {
        GoToState.DISCONNECTED,
        GoToState.SETTLING,
        GoToState.IDLE,
        GoToState.ERROR,
    },
    GoToState.SETTLING: {
        GoToState.DISCONNECTED,
        GoToState.VERIFYING,
        GoToState.IDLE,
        GoToState.ERROR,
    },
    GoToState.VERIFYING: {
        GoToState.DISCONNECTED,
        GoToState.NUDGING,
        GoToState.TRACKING,
        GoToState.IDLE,
        GoToState.ERROR,
    },
    GoToState.NUDGING: {
        GoToState.DISCONNECTED,
        GoToState.SETTLING,
        GoToState.IDLE,
        GoToState.ERROR,
    },
    GoToState.TRACKING: {
        GoToState.DISCONNECTED,
        GoToState.SLEWING,
        GoToState.IDLE,
        GoToState.ERROR,
    },
    GoToState.ERROR: {
        GoToState.DISCONNECTED,
        GoToState.IDLE,
        GoToState.SLEWING,
        GoToState.TRACKING,
    },
}


def wrap_delta_az(current_az: float, target_az: float) -> float:
    """Shortest angular path in Azimuth from current_az to target_az in (-180, +180]."""
    d = ((float(target_az) - float(current_az) + 540.0) % 360.0) - 180.0
    return 180.0 if d == -180.0 else d


def angular_separation_altaz(az1: float, alt1: float, az2: float, alt2: float) -> float:
    """Great-circle angular separation in degrees between two Alt/Az positions."""
    d_alt = math.radians(alt2 - alt1)
    d_az = math.radians(wrap_delta_az(az1, az2))
    a1 = math.radians(alt1)
    a2 = math.radians(alt2)
    h = math.sin(d_alt / 2.0) ** 2 + math.cos(a1) * math.cos(a2) * math.sin(d_az / 2.0) ** 2
    return math.degrees(2.0 * math.asin(min(1.0, math.sqrt(max(0.0, h)))))


def compute_altaz_tracking_rates(
    ra_deg: float,
    dec_deg: float,
    lat_deg: float,
    lon_deg: float,
    dt: Optional[datetime] = None,
    max_rate_arcsec_s: float = 600.0,
) -> Tuple[float, float]:
    """
    Compute instantaneous Alt-Az sidereal tracking rates (rate_az_arcsec_s, rate_alt_arcsec_s)
    for an equatorial target (RA, Dec) at observer (lat, lon) and UTC instant `dt`.
    Uses centered finite differences over +/- 0.5 s for exact consistency with `radec_to_altaz`.
    """
    t0 = dt or datetime.now(timezone.utc)
    if t0.tzinfo is None:
        t0 = t0.replace(tzinfo=timezone.utc)
    t_prev = t0 - timedelta(milliseconds=500)
    t_next = t0 + timedelta(milliseconds=500)

    alt1, az1 = radec_to_altaz(ra_deg, dec_deg, lat_deg, lon_deg, t_prev)
    alt2, az2 = radec_to_altaz(ra_deg, dec_deg, lat_deg, lon_deg, t_next)

    rate_alt = (alt2 - alt1) * 3600.0
    rate_az = wrap_delta_az(az1, az2) * 3600.0

    # Clamp near-zenith singularity safely
    rate_az = max(-max_rate_arcsec_s, min(max_rate_arcsec_s, rate_az))
    rate_alt = max(-max_rate_arcsec_s, min(max_rate_arcsec_s, rate_alt))
    return round(rate_az, 3), round(rate_alt, 3)


class MotorController:
    """
    High-level controller for StarDrive ESP32 motor module with closed-loop GoTo FSM.
    """

    DEFAULT_CONFIG: Dict[str, Any] = {
        "steps_per_deg_az": 88.8889,
        "steps_per_deg_alt": 88.8889,
        "teeth_wheel_az": 200,
        "teeth_motor_az": 20,
        "teeth_wheel_alt": 200,
        "teeth_motor_alt": 20,
        "microsteps": 16,
        "max_speed_deg_s": 4.0,
        "accel_deg_s2": 8.0,
        "invert_az": False,
        "invert_alt": False,
        "inv_az": False,
        "inv_alt": False,
        "steps_per_deg_override_az": None,
        "steps_per_deg_override_alt": None,
    }

    def __init__(
        self,
        transport: MotorTransport,
        get_current_position: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
        force_plate_solve: Optional[Callable[[float], Awaitable[Optional[Dict[str, Any]]]]] = None,
        get_observer_location: Optional[Callable[[], Dict[str, Any]]] = None,
        on_status_change: Optional[Callable[[Dict[str, Any]], Any]] = None,
        is_aligned: Optional[Callable[[], bool]] = None,
        target_tolerance_deg: float = 0.08,
        max_nudge_attempts: int = 3,
        settle_time_s: float = 0.6,
        verify_timeout_s: float = 12.0,
        move_timeout_s: float = 90.0,
        tracking_update_s: float = 2.0,
    ) -> None:
        self.transport = transport
        self._get_current_position = get_current_position
        self._force_plate_solve = force_plate_solve
        self._get_observer_location = get_observer_location
        self._on_status_change = on_status_change
        self._is_aligned_cb = is_aligned
        self._manual_aligned: bool = False
        self._cmd_id: int = 0

        self.target_tolerance_deg: float = max(0.01, float(target_tolerance_deg))
        self.max_nudge_attempts: int = max(1, int(max_nudge_attempts))
        self.settle_time_s: float = max(0.0, float(settle_time_s))
        self.verify_timeout_s: float = max(0.5, float(verify_timeout_s))
        self.move_timeout_s: float = max(1.0, float(move_timeout_s))
        self.tracking_update_s: float = max(0.2, float(tracking_update_s))

        self.state: GoToState = GoToState.DISCONNECTED
        self.firmware_version: Optional[str] = None
        self.motors_enabled: bool = True
        self.config: Dict[str, Any] = dict(self.DEFAULT_CONFIG)
        self.last_error: Optional[str] = None
        self.status_message: str = "StarDrive non connesso"
        self.busy: bool = False

        # Active GoTo / Tracking context
        self.target: Optional[Dict[str, Any]] = None  # {name, ra, dec, offset_az, offset_alt}
        self.progress: Dict[str, Any] = {
            "rem_az": 0.0,
            "rem_alt": 0.0,
            "mode": None,
            "nudge_attempt": 0,
            "max_nudge_attempts": self.max_nudge_attempts,
            "residual_error_deg": None,
            "residual_az_deg": None,
            "residual_alt_deg": None,
        }
        self.tracking: Dict[str, Any] = {
            "enabled": False,
            "rate_az_arcsec": 0.0,
            "rate_alt_arcsec": 0.0,
        }

        # Pending response futures & events
        self._pending_hello: Optional[asyncio.Future] = None
        self._pending_config: Optional[asyncio.Future] = None
        self._arrived_event: asyncio.Event = asyncio.Event()
        self._last_arrived_payload: Optional[Dict[str, Any]] = None

        self._goto_task: Optional[asyncio.Task] = None
        self._track_task: Optional[asyncio.Task] = None
        self._started: bool = False

        self.transport.set_event_callback(self._on_transport_event)
        self.transport.set_connection_callback(self._on_transport_connection)

    def _next_id(self) -> int:
        self._cmd_id += 1
        return self._cmd_id

    @property
    def is_connected(self) -> bool:
        return self.transport.connected and self.state != GoToState.DISCONNECTED

    @property
    def aligned(self) -> bool:
        """True when telescope has a valid Plate Solve or manual 1-Star Sync alignment."""
        if self._is_aligned_cb is not None:
            return bool(self._is_aligned_cb())
        if self._manual_aligned:
            return True
        if self._get_current_position is not None:
            pos = self._get_current_position()
            return bool(pos and pos.get("solved"))
        return False

    def set_manual_aligned(self, aligned: bool) -> None:
        self._manual_aligned = bool(aligned)
        self._emit_status()

    @property
    def is_plate_solver_suspended(self) -> bool:
        """True while mount is slewing, nudging, or settling to prevent streaked frames."""
        return self.state in (GoToState.SLEWING, GoToState.NUDGING, GoToState.SETTLING)

    def transition_to(self, next_state: GoToState, reason: str = "") -> bool:
        prev = self.state
        if prev == next_state:
            if reason:
                self.status_message = reason
            return True
        if next_state not in _ALLOWED_GOTO_TRANSITIONS.get(prev, set()):
            logger.warning("Invalid GoTo FSM transition %s -> %s (blocked)", prev.value, next_state.value)
            return False
        logger.info("GoTo FSM: %s -> %s%s", prev.value, next_state.value, f" ({reason})" if reason else "")
        self.state = next_state
        if reason:
            self.status_message = reason
        if next_state != GoToState.ERROR:
            self.last_error = None
        return True

    def _emit_status(self) -> None:
        cb = self._on_status_change
        if cb is None:
            return
        payload = self.get_status()
        try:
            res = cb(payload)
            if inspect.isawaitable(res):
                asyncio.ensure_future(res)
        except Exception as exc:
            logger.debug("MotorController status broadcast error: %s", exc)

    def get_status(self) -> Dict[str, Any]:
        transport_info = dict(self.transport.get_info())
        if hasattr(self.transport, "get_available_ports"):
            transport_info["available_ports"] = list(self.transport.get_available_ports())
        elif transport_info.get("port"):
            transport_info["available_ports"] = [str(transport_info["port"])]
        else:
            transport_info["available_ports"] = []

        return {
            "type": "MOTOR_STATUS",
            "connected": self.is_connected,
            "aligned": self.aligned,
            "state": self.state.value,
            "firmware": self.firmware_version,
            "motors_enabled": self.motors_enabled,
            "solver_suspended": self.is_plate_solver_suspended,
            "status_message": self.status_message,
            "last_error": self.last_error,
            "target": dict(self.target) if self.target else None,
            "progress": dict(self.progress),
            "tracking": dict(self.tracking),
            "tolerance_deg": self.target_tolerance_deg,
            "config": dict(self.config),
            "transport": transport_info,
        }

    # ------------------------------------------------------------------
    # Lifecycle & Handshake
    # ------------------------------------------------------------------

    async def start(self) -> bool:
        """Connect transport (if present), run handshake, and enable USB auto-reconnect."""
        self._started = True
        connected = await self.transport.connect()
        if connected:
            await self._on_connected_handshake()
        if isinstance(self.transport, UsbSerialTransport):
            self.transport.start_auto_reconnect(on_connected=self._on_connected_handshake)
        return self.is_connected

    async def reconnect(self, port: Optional[str] = None) -> Dict[str, Any]:
        """Disconnect, optionally switch serial port, reconnect and run ping/hello handshake."""
        await self._cancel_active_tasks()
        await self.transport.disconnect()
        if isinstance(self.transport, UsbSerialTransport):
            self.transport.set_port(port)
        self.state = GoToState.DISCONNECTED
        self.last_error = None
        self.status_message = "Connessione a StarDrive in corso..."
        self._emit_status()

        connected = await self.transport.connect()
        if connected:
            await self._on_connected_handshake()
        else:
            self.last_error = self.transport.last_error or "Nessun dispositivo StarDrive rilevato su USB."
            self.status_message = self.last_error
            self._emit_status()
        if isinstance(self.transport, UsbSerialTransport):
            self.transport.start_auto_reconnect(on_connected=self._on_connected_handshake)
        return self.get_status()

    async def shutdown(self) -> None:
        self._started = False
        await self._cancel_active_tasks()
        if self.transport.connected:
            try:
                await self.transport.send_json({"id": self._next_id(), "cmd": "stop", "emergency": True})
            except Exception:
                pass
        await self.transport.disconnect()
        self.transition_to(GoToState.DISCONNECTED, "Server arrestato")

    async def _on_connected_handshake(self) -> None:
        """Run ping/hello handshake and load StarDrive configuration after link comes up."""
        self.status_message = "Handshake StarDrive in corso..."
        self._emit_status()
        hello = await self.ping(timeout_s=2.0)
        if hello is None:
            self.last_error = "StarDrive non risponde al ping NDJSON (timeout handshake)."
            logger.warning("%s", self.last_error)
            self.transition_to(GoToState.ERROR, self.last_error)
            self._emit_status()
            return

        self.firmware_version = str(hello.get("fw") or "StarDrive")
        if "enabled" in hello:
            self.motors_enabled = bool(hello["enabled"])
        self.transition_to(GoToState.IDLE, f"Connesso ({self.firmware_version})")
        try:
            await self.get_config(timeout_s=2.0)
        except Exception as exc:
            logger.debug("Initial get_config warning: %s", exc)
        self._emit_status()

    def _on_transport_connection(self, connected: bool, detail: str) -> None:
        if not connected:
            self.firmware_version = None
            self.tracking["enabled"] = False
            self.last_error = detail or "StarDrive disconnesso"
            asyncio.ensure_future(self._cancel_active_tasks())
            self.state = GoToState.DISCONNECTED
            self.status_message = self.last_error
            self._emit_status()

    def _on_transport_event(self, event: Dict[str, Any]) -> None:
        evt = str(event.get("evt", "")).lower()

        if evt == "hello" or (event.get("ok") is True and self._pending_hello is not None and not self._pending_hello.done()):
            if "fw" in event:
                self.firmware_version = str(event["fw"])
            if "enabled" in event:
                self.motors_enabled = bool(event["enabled"])
            if self._pending_hello is not None and not self._pending_hello.done():
                self._pending_hello.set_result(event)
            return

        if evt == "config" or (
            event.get("ok") is True
            and self._pending_config is not None
            and not self._pending_config.done()
            and any(k in event for k in self.DEFAULT_CONFIG.keys())
        ):
            for key in list(self.DEFAULT_CONFIG.keys()):
                if key in event:
                    self.config[key] = event[key]
            # Keep invert_* and inv_* aliases synchronized
            if "invert_az" in event:
                self.config["inv_az"] = bool(event["invert_az"])
            elif "inv_az" in event:
                self.config["invert_az"] = bool(event["inv_az"])
            if "invert_alt" in event:
                self.config["inv_alt"] = bool(event["invert_alt"])
            elif "inv_alt" in event:
                self.config["invert_alt"] = bool(event["inv_alt"])
            if self._pending_config is not None and not self._pending_config.done():
                self._pending_config.set_result(dict(self.config))
            self._emit_status()
            return

        if evt == "progress":
            self.progress["rem_az"] = round(float(event.get("rem_az", 0.0)), 4)
            self.progress["rem_alt"] = round(float(event.get("rem_alt", 0.0)), 4)
            if "mode" in event:
                self.progress["mode"] = str(event["mode"])
            self._emit_status()
            return

        if evt == "arrived":
            self.progress["rem_az"] = 0.0
            self.progress["rem_alt"] = 0.0
            self._last_arrived_payload = dict(event)
            self._arrived_event.set()
            self._emit_status()
            return

        if evt == "track":
            en = event["enable"] if "enable" in event else event.get("enabled", False)
            self.tracking["enabled"] = bool(en)
            if "rate_az" in event:
                self.tracking["rate_az_arcsec"] = float(event["rate_az"])
            elif "rate_az_arcsec" in event:
                self.tracking["rate_az_arcsec"] = float(event["rate_az_arcsec"])
            if "rate_alt" in event:
                self.tracking["rate_alt_arcsec"] = float(event["rate_alt"])
            elif "rate_alt_arcsec" in event:
                self.tracking["rate_alt_arcsec"] = float(event["rate_alt_arcsec"])
            self._emit_status()
            return

        if evt == "enabled":
            self.motors_enabled = bool(event.get("enabled", True))
            self._emit_status()
            return

        if evt == "stopped":
            self.tracking["enabled"] = False
            self._emit_status()
            return

        if evt == "error":
            err_msg = str(event.get("error") or "Errore segnalato da StarDrive")
            self.last_error = err_msg
            self.transition_to(GoToState.ERROR, err_msg)
            self._emit_status()

    # ------------------------------------------------------------------
    # Low-Level NDJSON Commands
    # ------------------------------------------------------------------

    async def ping(self, timeout_s: float = 2.0) -> Optional[Dict[str, Any]]:
        if not self.transport.connected:
            return None
        loop = asyncio.get_running_loop()
        self._pending_hello = loop.create_future()
        ok = await self.transport.send_json({"id": self._next_id(), "cmd": "ping"})
        if not ok:
            self._pending_hello = None
            return None
        try:
            return await asyncio.wait_for(self._pending_hello, timeout=timeout_s)
        except asyncio.TimeoutError:
            return None
        finally:
            self._pending_hello = None

    async def get_config(self, timeout_s: float = 2.5) -> Dict[str, Any]:
        if not self.transport.connected:
            raise RuntimeError("StarDrive non connesso")
        loop = asyncio.get_running_loop()
        self._pending_config = loop.create_future()
        ok = await self.transport.send_json({"id": self._next_id(), "cmd": "get_config"})
        if not ok:
            self._pending_config = None
            raise RuntimeError(self.transport.last_error or "Invio get_config fallito")
        try:
            cfg = await asyncio.wait_for(self._pending_config, timeout=timeout_s)
            return dict(cfg)
        except asyncio.TimeoutError as exc:
            raise TimeoutError("Timeout attesa configurazione da StarDrive") from exc
        finally:
            self._pending_config = None

    async def set_config(self, updates: Dict[str, Any], timeout_s: float = 2.5) -> Dict[str, Any]:
        if not self.transport.connected:
            raise RuntimeError("StarDrive non connesso")
        payload: Dict[str, Any] = {"id": self._next_id(), "cmd": "set_config"}
        allowed_keys = set(self.DEFAULT_CONFIG.keys()) | {"steps_per_deg_override"}
        for k, v in updates.items():
            if k in allowed_keys:
                payload[k] = v
        # Normalize invert_az / invert_alt aliases so both firmware revisions accept them
        if "invert_az" in updates:
            payload["invert_az"] = bool(updates["invert_az"])
            payload["inv_az"] = bool(updates["invert_az"])
        elif "inv_az" in updates:
            payload["inv_az"] = bool(updates["inv_az"])
            payload["invert_az"] = bool(updates["inv_az"])
        if "invert_alt" in updates:
            payload["invert_alt"] = bool(updates["invert_alt"])
            payload["inv_alt"] = bool(updates["invert_alt"])
        elif "inv_alt" in updates:
            payload["inv_alt"] = bool(updates["inv_alt"])
            payload["invert_alt"] = bool(updates["inv_alt"])

        loop = asyncio.get_running_loop()
        self._pending_config = loop.create_future()
        ok = await self.transport.send_json(payload)
        if not ok:
            self._pending_config = None
            raise RuntimeError(self.transport.last_error or "Invio set_config fallito")
        try:
            cfg = await asyncio.wait_for(self._pending_config, timeout=timeout_s)
            return dict(cfg)
        except asyncio.TimeoutError as exc:
            raise TimeoutError("Timeout conferma config da StarDrive") from exc
        finally:
            self._pending_config = None

    async def send_slew(self, az: float, alt: float) -> bool:
        """Send an absolute slew command (`{"id": N, "cmd": "slew", "az": ..., "alt": ...}`)."""
        if not self.transport.connected:
            raise RuntimeError("StarDrive non connesso")
        self._arrived_event.clear()
        self._last_arrived_payload = None
        return await self.transport.send_json(
            {
                "id": self._next_id(),
                "cmd": "slew",
                "az": round(float(az), 5),
                "alt": round(float(alt), 5),
            }
        )

    async def move_rel(
        self,
        d_az: float,
        d_alt: float,
        mode: str = "slew",
        speed_deg_s: Optional[float] = None,
    ) -> bool:
        if not self.transport.connected:
            raise RuntimeError("StarDrive non connesso")
        self._arrived_event.clear()
        self._last_arrived_payload = None
        self.progress["rem_az"] = round(float(d_az), 4)
        self.progress["rem_alt"] = round(float(d_alt), 4)
        self.progress["mode"] = mode
        cmd_payload: Dict[str, Any] = {
            "id": self._next_id(),
            "cmd": "move_rel",
            "d_az": round(float(d_az), 5),
            "d_alt": round(float(d_alt), 5),
            "mode": str(mode),
        }
        if speed_deg_s is not None:
            cmd_payload["speed_deg_s"] = round(max(0.05, float(speed_deg_s)), 3)
        return await self.transport.send_json(cmd_payload)

    async def set_tracking(
        self,
        enabled: bool,
        rate_az_arcsec: float = 0.0,
        rate_alt_arcsec: float = 0.0,
    ) -> bool:
        if not self.transport.connected:
            raise RuntimeError("StarDrive non connesso")
        self.tracking["enabled"] = bool(enabled)
        r_az = round(float(rate_az_arcsec), 3)
        r_alt = round(float(rate_alt_arcsec), 3)
        self.tracking["rate_az_arcsec"] = r_az
        self.tracking["rate_alt_arcsec"] = r_alt
        return await self.transport.send_json(
            {
                "id": self._next_id(),
                "cmd": "track",
                "enable": bool(enabled),
                "enabled": bool(enabled),
                "rate_az": r_az,
                "rate_alt": r_alt,
                "rate_az_arcsec": r_az,
                "rate_alt_arcsec": r_alt,
            }
        )

    async def set_motors_enabled(self, enabled: bool) -> Dict[str, Any]:
        if not self.transport.connected:
            raise RuntimeError("StarDrive non connesso")
        enabled_b = bool(enabled)
        if not enabled_b:
            await self._cancel_active_tasks()
            self.tracking["enabled"] = False
            if self.state != GoToState.DISCONNECTED:
                self.transition_to(GoToState.IDLE, "Motori sbloccati (movimento manuale libero)")
        else:
            if self.state == GoToState.ERROR:
                self.transition_to(GoToState.IDLE, "Motori abilitati")
        ok = await self.transport.send_json({"id": self._next_id(), "cmd": "enable", "enabled": enabled_b})
        if not ok:
            raise RuntimeError(self.transport.last_error or "Invio comando enable fallito")
        self.motors_enabled = enabled_b
        self._emit_status()
        return self.get_status()

    async def emergency_stop(self, reason: str = "Stop di emergenza attivato") -> Dict[str, Any]:
        """Immediately halt any active GoTo/tracking and send emergency stop to ESP32."""
        await self._cancel_active_tasks()
        self.tracking["enabled"] = False
        self.tracking["rate_az_arcsec"] = 0.0
        self.tracking["rate_alt_arcsec"] = 0.0
        self.progress["rem_az"] = 0.0
        self.progress["rem_alt"] = 0.0
        self.progress["mode"] = None

        if self.transport.connected:
            await self.transport.send_json({"id": self._next_id(), "cmd": "stop", "emergency": True})
            self.transition_to(GoToState.IDLE, reason)
        else:
            self.state = GoToState.DISCONNECTED
            self.status_message = "StarDrive non connesso"
        self._emit_status()
        return self.get_status()

    async def toggle_tracking(
        self,
        enabled: bool,
        target_ra: Optional[float] = None,
        target_dec: Optional[float] = None,
        target_name: str = "",
    ) -> Dict[str, Any]:
        """Manually enable or disable sidereal Alt-Az tracking."""
        if not self.is_connected:
            raise RuntimeError("StarDrive non connesso")
        if not enabled:
            await self._cancel_track_task()
            await self.set_tracking(False, 0.0, 0.0)
            if self.state == GoToState.TRACKING:
                self.transition_to(GoToState.IDLE, "Inseguimento siderale disattivato")
            self._emit_status()
            return self.get_status()

        # Resolve target coordinates for tracking
        ra = target_ra
        dec = target_dec
        if ra is None or dec is None:
            if self.target is not None:
                ra = float(self.target["ra"])
                dec = float(self.target["dec"])
            elif self._get_current_position is not None:
                pos = self._get_current_position()
                if pos and pos.get("ra") is not None and pos.get("dec") is not None:
                    ra = float(pos["ra"])
                    dec = float(pos["dec"])
        if ra is None or dec is None:
            raise ValueError("Coordinate target (RA/Dec) non disponibili per avviare l'inseguimento.")

        self.target = {
            "name": target_name or (self.target["name"] if self.target else "Posizione corrente"),
            "ra": float(ra),
            "dec": float(dec),
            "offset_az": float(self.target.get("offset_az", 0.0)) if self.target else 0.0,
            "offset_alt": float(self.target.get("offset_alt", 0.0)) if self.target else 0.0,
        }
        await self._cancel_goto_task()
        self._start_tracking_loop()
        return self.get_status()

    # ------------------------------------------------------------------
    # Closed-Loop GoTo: Slew -> Plate Solve -> Nudge (<=3) -> Track
    # ------------------------------------------------------------------

    async def start_goto(
        self,
        target_ra: float,
        target_dec: float,
        target_name: str = "",
        offset_az: float = 0.0,
        offset_alt: float = 0.0,
        tolerance_deg: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Start closed-loop GoTo toward (target_ra, target_dec) with optional 1-Star offset."""
        if not self.is_connected:
            raise RuntimeError("StarDrive non connesso: impossibile avviare GoTo.")
        if not self.aligned:
            raise RuntimeError(
                "Telescopio non allineato: esegui prima un Plate Solve valido o la calibrazione Sync 1-Stella per abilitare DRIVE TO."
            )

        if tolerance_deg is not None:
            self.target_tolerance_deg = max(0.01, float(tolerance_deg))

        await self._cancel_active_tasks()
        self.last_error = None
        self.tracking["enabled"] = False
        self.target = {
            "name": str(target_name or f"RA {target_ra:.2f}° Dec {target_dec:+.2f}°"),
            "ra": float(target_ra),
            "dec": float(target_dec),
            "offset_az": float(offset_az),
            "offset_alt": float(offset_alt),
        }
        self.progress = {
            "rem_az": 0.0,
            "rem_alt": 0.0,
            "mode": "slew",
            "nudge_attempt": 0,
            "max_nudge_attempts": self.max_nudge_attempts,
            "residual_error_deg": None,
            "residual_az_deg": None,
            "residual_alt_deg": None,
        }

        self._goto_task = asyncio.create_task(
            self._run_closed_loop_goto(),
            name="stardrive-closed-loop-goto",
        )
        return self.get_status()

    def _get_observer_latlon(self) -> Tuple[float, float]:
        if self._get_observer_location is not None:
            loc = self._get_observer_location()
            return float(loc.get("lat", 39.81)), float(loc.get("lon", 16.20))
        return 39.81, 16.20

    def _solve_dict_to_effective_altaz(
        self,
        pos: Dict[str, Any],
        offset_az: float,
        offset_alt: float,
        now: datetime,
    ) -> Optional[Tuple[float, float]]:
        lat, lon = self._get_observer_latlon()
        if pos.get("ra") is not None and pos.get("dec") is not None:
            raw_alt, raw_az = radec_to_altaz(float(pos["ra"]), float(pos["dec"]), lat, lon, now)
        elif pos.get("alt") is not None and pos.get("az") is not None:
            raw_alt, raw_az = float(pos["alt"]), float(pos["az"])
        else:
            return None
        eff_alt = max(-90.0, min(90.0, raw_alt + offset_alt))
        eff_az = (raw_az + offset_az) % 360.0
        return eff_alt, eff_az

    async def _run_closed_loop_goto(self) -> None:
        assert self.target is not None
        target_ra = float(self.target["ra"])
        target_dec = float(self.target["dec"])
        offset_az = float(self.target.get("offset_az", 0.0))
        offset_alt = float(self.target.get("offset_alt", 0.0))

        try:
            # 1. Determine starting position (existing telemetry or immediate plate solve)
            cur_pos = self._get_current_position() if self._get_current_position else None
            if not cur_pos or not cur_pos.get("solved"):
                if self._force_plate_solve is not None:
                    self.transition_to(GoToState.VERIFYING, "Rilevamento posizione iniziale (Plate Solve)...")
                    self._emit_status()
                    cur_pos = await self._force_plate_solve(self.verify_timeout_s)

            now = datetime.now(timezone.utc)
            eff = (
                self._solve_dict_to_effective_altaz(cur_pos, offset_az, offset_alt, now)
                if cur_pos and cur_pos.get("solved")
                else None
            )
            if eff is None:
                self._fail_goto("Posizione iniziale non risolta dal Plate Solver: impossibile calcolare lo slew.")
                return

            curr_alt, curr_az = eff
            lat, lon = self._get_observer_latlon()
            tgt_alt, tgt_az = radec_to_altaz(target_ra, target_dec, lat, lon, now)

            if tgt_alt < -2.0:
                self._fail_goto(f"Bersaglio sotto l'orizzonte (Alt {tgt_alt:.1f}°): GoTo annullato per sicurezza.")
                return

            d_az = wrap_delta_az(curr_az, tgt_az)
            d_alt = tgt_alt - curr_alt

            # 2. Main Slew (mode: "slew")
            self.transition_to(
                GoToState.SLEWING,
                f"Slew verso {self.target['name']} (ΔAz {d_az:+.2f}°, ΔAlt {d_alt:+.2f}°)",
            )
            self._emit_status()

            ok = await self.move_rel(d_az=d_az, d_alt=d_alt, mode="slew")
            if not ok:
                self._fail_goto(f"Invio comando slew fallito: {self.transport.last_error or 'errore trasporto'}")
                return

            if not await self._wait_for_arrived(self.move_timeout_s):
                self._fail_goto(f"Timeout attesa completamento slew ({self.move_timeout_s:.0f}s) da StarDrive.")
                return

            # 3. Settle -> Optical Verification -> Up to N micro-corrections (nudge)
            while True:
                self.transition_to(GoToState.SETTLING, "Assestamento vibrazioni montatura...")
                self._emit_status()
                if self.settle_time_s > 0:
                    await asyncio.sleep(self.settle_time_s)

                self.transition_to(GoToState.VERIFYING, "Verifica ottica (Plate Solve)...")
                self._emit_status()

                if self._force_plate_solve is None:
                    self._fail_goto("Callback force_plate_solve non configurato sul server.")
                    return

                solve_res = await self._force_plate_solve(self.verify_timeout_s)
                if not solve_res or not solve_res.get("solved"):
                    reason = (solve_res or {}).get("error") or "nessuna corrispondenza stellare entro il timeout"
                    self._fail_goto(f"Verifica ottica fallita: Plate Solver non agganciato ({reason}).")
                    return

                now = datetime.now(timezone.utc)
                eff_now = self._solve_dict_to_effective_altaz(solve_res, offset_az, offset_alt, now)
                if eff_now is None:
                    self._fail_goto("Verifica ottica fallita: coordinate risolte non valide.")
                    return

                solved_alt, solved_az = eff_now
                tgt_alt, tgt_az = radec_to_altaz(target_ra, target_dec, lat, lon, now)
                err_az = wrap_delta_az(solved_az, tgt_az)
                err_alt = tgt_alt - solved_alt
                total_err = angular_separation_altaz(solved_az, solved_alt, tgt_az, tgt_alt)

                self.progress["residual_error_deg"] = round(total_err, 4)
                self.progress["residual_az_deg"] = round(err_az, 4)
                self.progress["residual_alt_deg"] = round(err_alt, 4)

                logger.info(
                    "GoTo optical verify: residual=%.4f° (dAz=%+.4f°, dAlt=%+.4f°, tol=%.3f°, attempt=%d/%d)",
                    total_err,
                    err_az,
                    err_alt,
                    self.target_tolerance_deg,
                    self.progress["nudge_attempt"],
                    self.max_nudge_attempts,
                )

                if total_err <= self.target_tolerance_deg:
                    # Centered! Enter sidereal tracking
                    self._start_tracking_loop()
                    return

                if self.progress["nudge_attempt"] >= self.max_nudge_attempts:
                    self._fail_goto(
                        f"Centramento non raggiunto dopo {self.max_nudge_attempts} micro-correzioni "
                        f"(errore residuo {total_err:.3f}° > soglia {self.target_tolerance_deg:.2f}°)."
                    )
                    return

                # 4. Micro-correction (mode: "nudge")
                self.progress["nudge_attempt"] += 1
                attempt = self.progress["nudge_attempt"]
                self.transition_to(
                    GoToState.NUDGING,
                    f"Micro-correzione {attempt}/{self.max_nudge_attempts} (ΔAz {err_az:+.3f}°, ΔAlt {err_alt:+.3f}°)",
                )
                self._emit_status()

                ok = await self.move_rel(d_az=err_az, d_alt=err_alt, mode="nudge")
                if not ok:
                    self._fail_goto(f"Invio micro-correzione {attempt} fallito: {self.transport.last_error}")
                    return

                if not await self._wait_for_arrived(min(30.0, self.move_timeout_s)):
                    self._fail_goto(f"Timeout attesa completamento micro-correzione {attempt}/{self.max_nudge_attempts}.")
                    return

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Unexpected error in closed-loop GoTo")
            self._fail_goto(f"Errore imprevisto GoTo: {exc}")

    async def _wait_for_arrived(self, timeout_s: float) -> bool:
        try:
            await asyncio.wait_for(self._arrived_event.wait(), timeout=timeout_s)
            return True
        except asyncio.TimeoutError:
            return False

    def _fail_goto(self, message: str) -> None:
        self.last_error = message
        logger.warning("GoTo failed: %s", message)
        self.transition_to(GoToState.ERROR, message)
        self._emit_status()

    def _start_tracking_loop(self) -> None:
        self.transition_to(
            GoToState.TRACKING,
            f"In target · Inseguimento siderale ({self.target['name'] if self.target else ''})".strip(),
        )
        self.tracking["enabled"] = True
        self._emit_status()
        if self._track_task is not None and not self._track_task.done():
            self._track_task.cancel()
        self._track_task = asyncio.create_task(self._tracking_loop(), name="stardrive-tracking-loop")

    async def _tracking_loop(self) -> None:
        """Update Alt-Az sidereal tracking rates dynamically every `tracking_update_s` (2s)."""
        while self.state == GoToState.TRACKING and self.is_connected and self.target is not None:
            try:
                lat, lon = self._get_observer_latlon()
                rate_az, rate_alt = compute_altaz_tracking_rates(
                    float(self.target["ra"]),
                    float(self.target["dec"]),
                    lat,
                    lon,
                )
                ok = await self.set_tracking(True, rate_az, rate_alt)
                if not ok:
                    self._fail_goto(f"Errore aggiornamento inseguimento: {self.transport.last_error}")
                    return
                self._emit_status()
                await asyncio.sleep(self.tracking_update_s)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._fail_goto(f"Errore calcolo inseguimento siderale: {exc}")
                return

    async def manual_move_rel(
        self,
        d_az: float,
        d_alt: float,
        mode: str = "nudge",
        speed_deg_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Execute a manual relative joystick/nudge move on Az and/or Alt.
        Always allowed when StarDrive is connected (even before alignment) so the user
        can center the first alignment star. Supports simultaneous diagonal (d_az, d_alt).
        """
        if not self.is_connected:
            raise RuntimeError("StarDrive non connesso: impossibile eseguire movimento manuale.")

        d_az_f = float(d_az)
        d_alt_f = float(d_alt)
        if abs(d_az_f) < 1e-6 and abs(d_alt_f) < 1e-6:
            return self.get_status()

        await self._cancel_active_tasks()
        self.tracking["enabled"] = False
        self.last_error = None
        self.motors_enabled = True

        self.transition_to(
            GoToState.SLEWING,
            f"Joystick manuale (ΔAz {d_az_f:+.2f}°, ΔAlt {d_alt_f:+.2f}°)",
        )
        self._emit_status()

        ok = await self.move_rel(
            d_az=d_az_f,
            d_alt=d_alt_f,
            mode=str(mode or "nudge"),
            speed_deg_s=speed_deg_s,
        )
        if not ok:
            err = f"Invio movimento manuale fallito: {self.transport.last_error or 'errore seriale'}"
            self._fail_goto(err)
            raise RuntimeError(err)

        self._goto_task = asyncio.create_task(
            self._wait_manual_move_complete(),
            name="stardrive-manual-move",
        )
        return self.get_status()

    async def _wait_manual_move_complete(self) -> None:
        try:
            arrived = await self._wait_for_arrived(min(30.0, self.move_timeout_s))
            if not arrived:
                self._fail_goto("Timeout attesa completamento movimento manuale da StarDrive.")
                return
            if self.is_connected:
                self.transition_to(GoToState.IDLE, "Movimento manuale completato")
                self._emit_status()
        except asyncio.CancelledError:
            raise

    # ------------------------------------------------------------------
    # Sky Step Calibration ("Calibra Passo da Cielo")
    # ------------------------------------------------------------------

    async def calibrate_steps_from_sky(
        self,
        test_deg_az: float = 5.0,
        test_deg_alt: float = 5.0,
    ) -> Dict[str, Any]:
        """
        Perform a controlled test move on Az and Alt, measure the true sky displacement
        via Plate Solver, compute calibrated `steps_per_deg_override` values, and push
        them to StarDrive via `config`.
        """
        if not self.is_connected:
            raise RuntimeError("StarDrive non connesso.")
        if self._force_plate_solve is None:
            raise RuntimeError("Plate Solver non disponibile per calibrazione passo da cielo.")

        await self._cancel_active_tasks()
        lat, lon = self._get_observer_latlon()

        # 1. Baseline solve
        self.transition_to(GoToState.VERIFYING, "Calibrazione passo: misura posizione iniziale...")
        self._emit_status()
        p0 = await self._force_plate_solve(self.verify_timeout_s)
        if not p0 or not p0.get("solved"):
            self._fail_goto("Calibrazione passo fallita: posizione iniziale non risolta dal Plate Solver.")
            raise RuntimeError(self.last_error)
        alt0, az0 = radec_to_altaz(float(p0["ra"]), float(p0["dec"]), lat, lon, datetime.now(timezone.utc))

        # 2. Execute test slew
        self.transition_to(
            GoToState.SLEWING,
            f"Calibrazione passo: spostamento test (ΔAz {test_deg_az:+.1f}°, ΔAlt {test_deg_alt:+.1f}°)",
        )
        self._emit_status()
        await self.move_rel(test_deg_az, test_deg_alt, mode="slew")
        if not await self._wait_for_arrived(self.move_timeout_s):
            self._fail_goto("Calibrazione passo fallita: timeout movimento di test.")
            raise RuntimeError(self.last_error)

        if self.settle_time_s > 0:
            self.transition_to(GoToState.SETTLING, "Calibrazione passo: assestamento...")
            self._emit_status()
            await asyncio.sleep(self.settle_time_s)

        # 3. Post-move solve
        self.transition_to(GoToState.VERIFYING, "Calibrazione passo: misura posizione finale...")
        self._emit_status()
        p1 = await self._force_plate_solve(self.verify_timeout_s)
        if not p1 or not p1.get("solved"):
            self._fail_goto("Calibrazione passo fallita: posizione finale non risolta dal Plate Solver.")
            raise RuntimeError(self.last_error)
        alt1, az1 = radec_to_altaz(float(p1["ra"]), float(p1["dec"]), lat, lon, datetime.now(timezone.utc))

        measured_az = wrap_delta_az(az0, az1)
        measured_alt = alt1 - alt0

        if abs(measured_az) < 0.2 or abs(measured_alt) < 0.2:
            self._fail_goto(
                f"Calibrazione passo fallita: spostamento misurato troppo piccolo "
                f"(ΔAz={measured_az:+.2f}°, ΔAlt={measured_alt:+.2f}°)."
            )
            raise RuntimeError(self.last_error)

        # Compute baseline steps/deg from current config (200 full steps/rev NEMA17)
        micro = float(self.config.get("microsteps", 16))
        base_az = self.config.get("steps_per_deg_override_az") or (
            (200.0 * micro * float(self.config.get("teeth_wheel_az", 200)))
            / (360.0 * max(1.0, float(self.config.get("teeth_motor_az", 20))))
        )
        base_alt = self.config.get("steps_per_deg_override_alt") or (
            (200.0 * micro * float(self.config.get("teeth_wheel_alt", 200)))
            / (360.0 * max(1.0, float(self.config.get("teeth_motor_alt", 20))))
        )

        # If commanded 5.0° moved only 4.8° on sky, we need more steps/deg: base * (cmd / measured)
        new_ov_az = round(abs(float(base_az) * (test_deg_az / measured_az)), 4)
        new_ov_alt = round(abs(float(base_alt) * (test_deg_alt / measured_alt)), 4)

        updated_cfg = await self.set_config(
            {
                "steps_per_deg_override_az": new_ov_az,
                "steps_per_deg_override_alt": new_ov_alt,
                "steps_per_deg_override": {"az": new_ov_az, "alt": new_ov_alt},
            }
        )
        self.transition_to(
            GoToState.IDLE,
            f"Calibrazione passo completata (Az={new_ov_az:.2f}, Alt={new_ov_alt:.2f} step/°)",
        )
        self._emit_status()
        return {
            "ok": True,
            "commanded_az": test_deg_az,
            "commanded_alt": test_deg_alt,
            "measured_az": round(measured_az, 4),
            "measured_alt": round(measured_alt, 4),
            "steps_per_deg_override_az": new_ov_az,
            "steps_per_deg_override_alt": new_ov_alt,
            "config": updated_cfg,
        }

    # ------------------------------------------------------------------
    # Task Cleanup
    # ------------------------------------------------------------------

    async def _cancel_goto_task(self) -> None:
        task = self._goto_task
        self._goto_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def _cancel_track_task(self) -> None:
        task = self._track_task
        self._track_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def _cancel_active_tasks(self) -> None:
        await self._cancel_goto_task()
        await self._cancel_track_task()
