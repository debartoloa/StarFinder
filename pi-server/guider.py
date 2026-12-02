#!/usr/bin/env python3
"""
StarFinder v0.2.0 - Non-Blocking Async Autoguider & Meade LX200 UART Controller

Designed for Raspberry Pi 2 Model B (ARMv7 quad-core, 1 GB RAM):
- Explicit Finite State Machine (`GuideState`): IDLE, CALIBRATING, GUIDING, PAUSED, ERROR.
- Dedicated lightweight non-blocking UART worker thread (`LX200SerialWorker`) with
  thread-safe TX queue and 100-250 ms polling interval (zero asyncio loop blocking).
- Standard Meade LX200 commands terminated by `#`:
    * `:RG#` guide rate on session start
    * `:Mn#`, `:Ms#`, `:Me#`, `:Mw#` paired with `:Qn#`, `:Qs#`, `:Qe#`, `:Qw#`
    * `:Q#` immediate all-axis emergency halt
    * Inbound queries: `:GVP#` -> `StarFinder#`, `:Q#` -> immediate stop, `:DPGSTAT#` -> guide status
- Dual-layer Pulse Watchdog:
    1. Every pulse is clamped to `max_pulse_ms` and wrapped in `try / finally` so
       `:Q<dir>#` (and `:Q#` on fault/timeout/cancel) is ALWAYS emitted.
    2. Independent deadline watchdog in the serial worker kills any motion active
       beyond `max_pulse_ms + 200 ms` with `:Q#`.
- Safety Stop on consecutive unsolved/invalid frames (`max_missed_frames`).
"""

from __future__ import annotations

import asyncio
import logging
import math
import queue
import threading
import time
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

from config import GuiderConfig, UARTConfig

logger = logging.getLogger("starfinder.guider")

VALID_DIRECTIONS = ("n", "s", "e", "w")


class GuideState(str, Enum):
    IDLE = "IDLE"
    CALIBRATING = "CALIBRATING"
    GUIDING = "GUIDING"
    PAUSED = "PAUSED"
    ERROR = "ERROR"


_ALLOWED_GUIDE_TRANSITIONS = {
    GuideState.IDLE: {
        GuideState.CALIBRATING,
        GuideState.GUIDING,
        GuideState.ERROR,
        GuideState.IDLE,
    },
    GuideState.CALIBRATING: {
        GuideState.IDLE,
        GuideState.GUIDING,
        GuideState.PAUSED,
        GuideState.ERROR,
    },
    GuideState.GUIDING: {
        GuideState.PAUSED,
        GuideState.IDLE,
        GuideState.ERROR,
    },
    GuideState.PAUSED: {
        GuideState.GUIDING,
        GuideState.IDLE,
        GuideState.CALIBRATING,
        GuideState.ERROR,
    },
    GuideState.ERROR: {
        GuideState.IDLE,
        GuideState.PAUSED,
        GuideState.GUIDING,
    },
}


def shortest_delta_deg(current_deg: float, target_deg: float) -> float:
    """Return shortest signed angular delta (target - current) in [-180, +180]."""
    return ((target_deg - current_deg + 540.0) % 360.0) - 180.0


class LX200SerialWorker:
    """
    Non-blocking Meade LX200 UART worker running in a dedicated lightweight thread.
    Supports physical UART (`/dev/serial0`, `/dev/ttyAMA0`, `/dev/ttyUSB0`) via `pyserial`
    with automatic mock/loopback fallback in simulation mode or when no hardware UART exists.
    """

    def __init__(
        self,
        uart_config: UARTConfig,
        on_inbound_command: Callable[[str], Optional[str]],
        on_watchdog_trip: Callable[[str], None],
        force_mock: bool = False,
    ) -> None:
        self.config = uart_config
        self._on_inbound_command = on_inbound_command
        self._on_watchdog_trip = on_watchdog_trip
        self.force_mock = force_mock or (uart_config.port.lower() == "mock")

        self._tx_queue: "queue.Queue[str]" = queue.Queue(maxsize=128)
        self._mock_rx_queue: "queue.Queue[bytes]" = queue.Queue(maxsize=64)
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

        self._serial: Any = None
        self.is_mock: bool = self.force_mock
        self.connected: bool = False

        # Diagnostics
        self.tx_count: int = 0
        self.rx_count: int = 0
        self.error_count: int = 0
        self.last_error: Optional[str] = None
        self.last_tx: Optional[str] = None
        self.last_rx: Optional[str] = None
        self.tx_history: List[Tuple[float, str]] = []

        # Independent hardware-level motion deadline watchdog: {dir: monotonic_deadline}
        self._active_motion_deadlines: Dict[str, float] = {}
        self._rx_buffer = bytearray()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._open_transport()
        self._thread = threading.Thread(
            target=self._run_loop, name="starfinder-lx200-uart", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        try:
            self._write_raw_now(":Q#")
        except Exception:
            pass
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        self._close_transport()

    def _open_transport(self) -> None:
        if self.force_mock:
            self.is_mock = True
            self.connected = True
            self.last_error = None
            logger.info(
                "LX200 UART started in MOCK mode (configured port=%s @ %d baud 8N1)",
                self.config.port,
                self.config.baudrate,
            )
            return

        try:
            import serial  # type: ignore

            self._serial = serial.Serial(
                port=self.config.port,
                baudrate=self.config.baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=self.config.read_timeout_s,
                write_timeout=self.config.write_timeout_s,
            )
            self.is_mock = False
            self.connected = True
            self.last_error = None
            logger.info(
                "LX200 UART opened on %s @ %d baud (8N1, poll=%dms)",
                self.config.port,
                self.config.baudrate,
                self.config.poll_interval_ms,
            )
        except Exception as exc:
            self.is_mock = True
            self.connected = False
            self.error_count += 1
            self.last_error = f"UART open failed on {self.config.port}: {exc} (fallback mock)"
            logger.warning("%s", self.last_error)

    def _close_transport(self) -> None:
        with self._lock:
            if self._serial is not None:
                try:
                    self._serial.close()
                except Exception:
                    pass
                self._serial = None
            self.connected = False

    def send_command(self, cmd: str, priority_immediate: bool = False) -> bool:
        """
        Enqueue an LX200 command (auto-terminated with `#`) without blocking asyncio.
        If `priority_immediate=True` (e.g. `:Q#`), writes directly when possible.
        """
        if not cmd.endswith("#"):
            cmd = f"{cmd}#"

        if priority_immediate:
            return self._write_raw_now(cmd)

        try:
            self._tx_queue.put_nowait(cmd)
            return True
        except queue.Full:
            self.error_count += 1
            self.last_error = f"UART TX queue full; dropped {cmd}"
            logger.error("%s", self.last_error)
            return False

    def arm_motion_watchdog(self, direction: str, max_duration_ms: int) -> None:
        """Register an independent safety deadline for an active directional motion."""
        deadline = time.monotonic() + (max_duration_ms + 200) / 1000.0
        with self._lock:
            self._active_motion_deadlines[direction] = deadline

    def clear_motion_watchdog(self, direction: Optional[str] = None) -> None:
        with self._lock:
            if direction is None:
                self._active_motion_deadlines.clear()
            else:
                self._active_motion_deadlines.pop(direction, None)

    def inject_mock_rx(self, raw_cmd: str) -> None:
        """Inject an inbound LX200 command in mock/test mode (e.g. `:GVP#`, `:Q#`, `:DPGSTAT#`)."""
        self._mock_rx_queue.put_nowait(raw_cmd.encode("ascii", errors="ignore"))

    def _write_raw_now(self, cmd: str) -> bool:
        payload = cmd.encode("ascii", errors="ignore")
        with self._lock:
            try:
                if not self.is_mock and self._serial is not None and self._serial.is_open:
                    self._serial.write(payload)
                    self._serial.flush()
                self.tx_count += 1
                self.last_tx = cmd
                self.tx_history.append((time.monotonic(), cmd))
                if len(self.tx_history) > 100:
                    self.tx_history = self.tx_history[-100:]
                logger.debug("LX200 TX [%s]: %s", "MOCK" if self.is_mock else self.config.port, cmd)
                return True
            except Exception as exc:
                self.error_count += 1
                self.last_error = f"UART write error ({cmd}): {exc}"
                logger.error("%s", self.last_error)
                return False

    def _poll_rx(self) -> None:
        chunk = b""
        if not self.is_mock and self._serial is not None and self._serial.is_open:
            try:
                waiting = getattr(self._serial, "in_waiting", 0)
                if waiting and waiting > 0:
                    chunk = self._serial.read(min(int(waiting), 256))
            except Exception as exc:
                self.error_count += 1
                self.last_error = f"UART read error: {exc}"
                logger.error("%s", self.last_error)
                return
        else:
            chunks = []
            while True:
                try:
                    chunks.append(self._mock_rx_queue.get_nowait())
                except queue.Empty:
                    break
            if chunks:
                chunk = b"".join(chunks)

        if not chunk:
            return

        self._rx_buffer.extend(chunk)
        if len(self._rx_buffer) > 512:
            self._rx_buffer = self._rx_buffer[-256:]

        while b"#" in self._rx_buffer:
            idx = self._rx_buffer.index(b"#")
            raw = bytes(self._rx_buffer[: idx + 1])
            del self._rx_buffer[: idx + 1]
            cmd = raw.decode("ascii", errors="ignore").strip()
            if not cmd:
                continue
            self.rx_count += 1
            self.last_rx = cmd
            logger.debug("LX200 RX: %s", cmd)
            try:
                reply = self._on_inbound_command(cmd)
                if reply:
                    self._write_raw_now(reply)
            except Exception as exc:
                self.error_count += 1
                self.last_error = f"Inbound LX200 handler error ({cmd}): {exc}"
                logger.error("%s", self.last_error)

    def _check_motion_watchdog(self) -> None:
        now = time.monotonic()
        expired: List[str] = []
        with self._lock:
            for direction, deadline in list(self._active_motion_deadlines.items()):
                if now > deadline:
                    expired.append(direction)
            if expired:
                self._active_motion_deadlines.clear()

        if expired:
            msg = f"Pulse watchdog tripped for direction(s) {expired}: sending emergency :Q#"
            logger.error("%s", msg)
            self._write_raw_now(":Q#")
            try:
                self._on_watchdog_trip(msg)
            except Exception:
                pass

    def _run_loop(self) -> None:
        poll_s = max(0.02, self.config.poll_interval_ms / 1000.0)
        while not self._stop_event.is_set():
            drained = 0
            while drained < 16:
                try:
                    cmd = self._tx_queue.get_nowait()
                except queue.Empty:
                    break
                self._write_raw_now(cmd)
                drained += 1

            self._poll_rx()
            self._check_motion_watchdog()
            self._stop_event.wait(timeout=poll_s)

    def get_diagnostics(self) -> Dict[str, Any]:
        return {
            "connected": self.connected,
            "mock": self.is_mock,
            "port": self.config.port,
            "baudrate": self.config.baudrate,
            "poll_interval_ms": self.config.poll_interval_ms,
            "tx_count": self.tx_count,
            "rx_count": self.rx_count,
            "error_count": self.error_count,
            "last_error": self.last_error,
            "last_tx": self.last_tx,
            "last_rx": self.last_rx,
        }


class Autoguider:
    """
    Asynchronous, non-blocking Push-To/Autoguider controller with explicit FSM,
    Meade LX200 UART pulse output, deadband/cooldown filtering, and dual safety watchdogs.
    """

    def __init__(
        self,
        guider_config: Optional[GuiderConfig] = None,
        uart_config: Optional[UARTConfig] = None,
        force_mock_uart: bool = False,
        on_status_change: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> None:
        self.config = guider_config or GuiderConfig.from_env()
        self.uart_config = uart_config or UARTConfig.from_env()
        self._on_status_change = on_status_change

        self.state: GuideState = GuideState.IDLE
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._pulse_tasks: Dict[str, asyncio.Task] = {}
        self._cancel_pulse_event = asyncio.Event()
        self._calibration_task: Optional[asyncio.Task] = None

        self.lock_ra: Optional[float] = None
        self.lock_dec: Optional[float] = None
        self.last_solved_ra: Optional[float] = None
        self.last_solved_dec: Optional[float] = None
        self.error_ra_arcsec: float = 0.0
        self.error_dec_arcsec: float = 0.0
        self.total_error_arcsec: float = 0.0
        self.missed_frames: int = 0
        self.stop_reason: Optional[str] = None
        self.last_error: Optional[str] = None

        self._last_correction_ts: Dict[str, float] = {"ra": 0.0, "dec": 0.0}
        self.last_pulse: Optional[Dict[str, Any]] = None

        self.uart = LX200SerialWorker(
            uart_config=self.uart_config,
            on_inbound_command=self._handle_inbound_lx200,
            on_watchdog_trip=self._handle_watchdog_trip,
            force_mock=force_mock_uart,
        )

    def start(self, loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        self._loop = loop or asyncio.get_running_loop()
        self.uart.start()

    async def shutdown(self) -> None:
        await self.emergency_stop("Server shutting down", target_state=GuideState.IDLE)
        if self._calibration_task is not None and not self._calibration_task.done():
            self._calibration_task.cancel()
            try:
                await self._calibration_task
            except asyncio.CancelledError:
                pass
            self._calibration_task = None
        self.uart.stop()

    def transition_to(self, next_state: GuideState, reason: str = "") -> bool:
        if next_state not in _ALLOWED_GUIDE_TRANSITIONS.get(self.state, set()):
            logger.warning(
                "Invalid Guide FSM transition %s -> %s (blocked)",
                self.state.value,
                next_state.value,
            )
            return False
        if self.state != next_state:
            logger.info(
                "Guide FSM: %s -> %s%s",
                self.state.value,
                next_state.value,
                f" ({reason})" if reason else "",
            )
        self.state = next_state
        self._notify_status()
        return True

    def _notify_status(self) -> None:
        if self._on_status_change is None:
            return
        snapshot = self.get_status()
        try:
            res = self._on_status_change(snapshot)
            if asyncio.iscoroutine(res) and self._loop is not None and self._loop.is_running():
                self._loop.create_task(res)
        except Exception as exc:
            logger.debug("Status change callback error: %s", exc)

    def _handle_inbound_lx200(self, cmd: str) -> Optional[str]:
        if cmd == ":GVP#":
            return "StarFinder#"

        if cmd == ":DPGSTAT#":
            return (
                f"{self.state.value},"
                f"RA={self.error_ra_arcsec:+.1f},"
                f"DEC={self.error_dec_arcsec:+.1f},"
                f"MISS={self.missed_frames},"
                f"UERR={self.uart.error_count}#"
            )

        if cmd == ":Q#":
            logger.warning("Received external LX200 :Q# — triggering immediate safety stop")
            self.uart.clear_motion_watchdog()
            self.stop_reason = "External LX200 :Q# stop command"
            if self._loop is not None and self._loop.is_running():
                self._loop.call_soon_threadsafe(
                    lambda: asyncio.create_task(
                        self.emergency_stop(self.stop_reason or "External :Q#", GuideState.PAUSED)
                    )
                )
            else:
                self.transition_to(GuideState.PAUSED, self.stop_reason)
            return None

        return None

    def _handle_watchdog_trip(self, reason: str) -> None:
        self.last_error = reason
        self.stop_reason = reason
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(
                lambda: asyncio.create_task(self.emergency_stop(reason, GuideState.ERROR))
            )
        else:
            self.transition_to(GuideState.ERROR, reason)

    async def start_guiding(
        self,
        target_ra: Optional[float] = None,
        target_dec: Optional[float] = None,
    ) -> Dict[str, Any]:
        ra = target_ra if target_ra is not None else self.last_solved_ra
        dec = target_dec if target_dec is not None else self.last_solved_dec

        if ra is None or dec is None:
            self.last_error = "Cannot start guiding: no solved sky position or target RA/Dec available"
            self.stop_reason = self.last_error
            self._notify_status()
            raise ValueError(self.last_error)

        self.lock_ra = float(ra) % 360.0
        self.lock_dec = max(-90.0, min(90.0, float(dec)))
        self.missed_frames = 0
        self.last_error = None
        self.stop_reason = None
        self._cancel_pulse_event.clear()

        self.uart.send_command(":RG#", priority_immediate=True)
        self.transition_to(
            GuideState.GUIDING,
            f"locked RA={self.lock_ra:.4f} Dec={self.lock_dec:.4f}",
        )
        return self.get_status()

    async def pause_guiding(self, reason: str = "Paused by user") -> Dict[str, Any]:
        await self.emergency_stop(reason, target_state=GuideState.PAUSED)
        return self.get_status()

    async def resume_guiding(self) -> Dict[str, Any]:
        if self.state != GuideState.PAUSED:
            raise ValueError(f"Cannot resume from state {self.state.value} (must be PAUSED)")
        return await self.start_guiding(self.lock_ra, self.lock_dec)

    async def stop_guiding(self, reason: str = "Stopped by user") -> Dict[str, Any]:
        await self.emergency_stop(reason, target_state=GuideState.IDLE)
        self.lock_ra = None
        self.lock_dec = None
        self.error_ra_arcsec = 0.0
        self.error_dec_arcsec = 0.0
        self.total_error_arcsec = 0.0
        self._notify_status()
        return self.get_status()

    async def start_calibration(self, test_pulse_ms: int = 300) -> Dict[str, Any]:
        if self.state not in (GuideState.IDLE, GuideState.PAUSED):
            raise ValueError(f"Cannot calibrate from state {self.state.value}")

        self.last_error = None
        self.stop_reason = None
        self._cancel_pulse_event.clear()
        self.uart.send_command(":RG#", priority_immediate=True)
        self.transition_to(GuideState.CALIBRATING, "running LX200 axis calibration pulses")

        pulse_ms = max(self.config.min_pulse_ms, min(int(test_pulse_ms), self.config.max_pulse_ms))

        async def _calibrate_seq() -> None:
            try:
                for direction, axis in (("e", "ra"), ("w", "ra"), ("n", "dec"), ("s", "dec")):
                    if self.state != GuideState.CALIBRATING:
                        return
                    await self.execute_pulse(direction, pulse_ms, axis=axis)
                    await asyncio.sleep(0.15)
                if self.state == GuideState.CALIBRATING:
                    self.transition_to(GuideState.IDLE, "calibration completed")
            except asyncio.CancelledError:
                self.uart.send_command(":Q#", priority_immediate=True)
                raise
            except Exception as exc:
                self.last_error = f"Calibration error: {exc}"
                await self.emergency_stop(self.last_error, target_state=GuideState.ERROR)

        self._calibration_task = asyncio.create_task(_calibrate_seq(), name="starfinder-guide-cal")
        return self.get_status()

    def update_config(self, **kwargs: Any) -> Dict[str, Any]:
        self.config.update(**kwargs)
        logger.info("Guider config updated: %s", self.config.to_dict())
        self._notify_status()
        return self.get_status()

    async def emergency_stop(
        self,
        reason: str = "Emergency stop",
        target_state: GuideState = GuideState.PAUSED,
    ) -> None:
        """Immediately halt all active guide pulses, send `:Q#`, and transition safely."""
        self.stop_reason = reason
        self._cancel_pulse_event.set()

        tasks = list(self._pulse_tasks.values())
        self._pulse_tasks.clear()
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        self.uart.clear_motion_watchdog()
        self.uart.send_command(":Q#", priority_immediate=True)

        if self.state != target_state:
            self.transition_to(target_state, reason)
        else:
            self._notify_status()

    async def execute_pulse(
        self,
        direction: str,
        duration_ms: int,
        axis: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Execute a single Meade LX200 directional pulse (`:M<dir>#` -> sleep -> `:Q<dir>#`)
        strictly bounded by `config.max_pulse_ms` and protected by `try / finally`.
        """
        d = direction.lower().strip()
        if d not in VALID_DIRECTIONS:
            raise ValueError(f"Invalid LX200 direction '{direction}'; expected one of {VALID_DIRECTIONS}")

        clamped_ms = max(1, min(int(round(duration_ms)), self.config.max_pulse_ms))
        axis_name = axis or ("ra" if d in ("e", "w") else "dec")
        start_cmd = f":M{d}#"
        stop_cmd = f":Q{d}#"
        aborted = False

        self.uart.arm_motion_watchdog(d, clamped_ms)
        self.uart.send_command(start_cmd, priority_immediate=True)
        try:
            try:
                await asyncio.wait_for(
                    self._cancel_pulse_event.wait(),
                    timeout=clamped_ms / 1000.0,
                )
                aborted = True
            except asyncio.TimeoutError:
                pass
        except asyncio.CancelledError:
            aborted = True
            raise
        except Exception as exc:
            aborted = True
            self.last_error = f"Pulse execution error ({d}): {exc}"
            logger.error("%s", self.last_error)
            raise
        finally:
            self.uart.send_command(stop_cmd, priority_immediate=True)
            if aborted:
                self.uart.send_command(":Q#", priority_immediate=True)
            self.uart.clear_motion_watchdog(d)

        pulse_info = {
            "direction": d,
            "axis": axis_name,
            "duration_ms": clamped_ms,
            "aborted": aborted,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        self.last_pulse = pulse_info
        self._last_correction_ts[axis_name] = time.monotonic()
        self._notify_status()
        return pulse_info

    def _schedule_axis_pulse(self, axis: str, direction: str, duration_ms: int) -> None:
        existing = self._pulse_tasks.get(axis)
        if existing is not None and not existing.done():
            return

        async def _runner() -> None:
            try:
                await self.execute_pulse(direction, duration_ms, axis=axis)
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                self.last_error = f"Axis {axis} pulse failed: {exc}"
                await self.emergency_stop(self.last_error, target_state=GuideState.ERROR)
            finally:
                self._pulse_tasks.pop(axis, None)

        self._pulse_tasks[axis] = asyncio.create_task(
            _runner(), name=f"starfinder-pulse-{axis}-{direction}"
        )

    async def on_telemetry(self, telemetry: Dict[str, Any]) -> None:
        solved = bool(telemetry.get("solved"))
        ra = telemetry.get("ra")
        dec = telemetry.get("dec")

        if solved and ra is not None and dec is not None:
            self.last_solved_ra = float(ra)
            self.last_solved_dec = float(dec)

        if self.state != GuideState.GUIDING:
            return

        if not solved or ra is None or dec is None:
            self.missed_frames += 1
            logger.warning(
                "Guider missed frame (%d/%d)", self.missed_frames, self.config.max_missed_frames
            )
            if self.missed_frames >= self.config.max_missed_frames:
                reason = (
                    f"Safety stop: {self.missed_frames} consecutive unsolved/invalid frames"
                )
                logger.error("%s", reason)
                await self.emergency_stop(reason, target_state=GuideState.PAUSED)
            else:
                self._notify_status()
            return

        self.missed_frames = 0
        if self.lock_ra is None or self.lock_dec is None:
            return

        cos_dec = max(0.05, math.cos(math.radians(self.lock_dec)))
        d_ra_deg = shortest_delta_deg(float(ra), self.lock_ra)
        d_dec_deg = self.lock_dec - float(dec)

        self.error_ra_arcsec = round(d_ra_deg * cos_dec * 3600.0, 2)
        self.error_dec_arcsec = round(d_dec_deg * 3600.0, 2)
        self.total_error_arcsec = round(
            math.hypot(self.error_ra_arcsec, self.error_dec_arcsec), 2
        )

        now = time.monotonic()
        min_interval_s = self.config.min_correction_interval_ms / 1000.0

        if abs(self.error_ra_arcsec) >= self.config.deadband_arcsec:
            if (now - self._last_correction_ts["ra"]) >= min_interval_s:
                pulse_ra = int(round(abs(self.error_ra_arcsec) * self.config.gain_ra))
                if pulse_ra >= self.config.min_pulse_ms:
                    pulse_ra = min(pulse_ra, self.config.max_pulse_ms)
                    go_east = self.error_ra_arcsec > 0
                    if self.config.invert_ra:
                        go_east = not go_east
                    self._schedule_axis_pulse("ra", "e" if go_east else "w", pulse_ra)

        if abs(self.error_dec_arcsec) >= self.config.deadband_arcsec:
            if (now - self._last_correction_ts["dec"]) >= min_interval_s:
                pulse_dec = int(round(abs(self.error_dec_arcsec) * self.config.gain_dec))
                if pulse_dec >= self.config.min_pulse_ms:
                    pulse_dec = min(pulse_dec, self.config.max_pulse_ms)
                    go_north = self.error_dec_arcsec > 0
                    if self.config.invert_dec:
                        go_north = not go_north
                    self._schedule_axis_pulse("dec", "n" if go_north else "s", pulse_dec)

        self._notify_status()

    def get_status(self) -> Dict[str, Any]:
        return {
            "type": "GUIDE_STATUS",
            "state": self.state.value,
            "lock_ra": round(self.lock_ra, 4) if self.lock_ra is not None else None,
            "lock_dec": round(self.lock_dec, 4) if self.lock_dec is not None else None,
            "error_ra_arcsec": self.error_ra_arcsec,
            "error_dec_arcsec": self.error_dec_arcsec,
            "total_error_arcsec": self.total_error_arcsec,
            "last_pulse": self.last_pulse,
            "missed_frames": self.missed_frames,
            "max_missed_frames": self.config.max_missed_frames,
            "stop_reason": self.stop_reason,
            "last_error": self.last_error,
            "uart": self.uart.get_diagnostics(),
            "config": self.config.to_dict(),
        }
