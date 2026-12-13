#!/usr/bin/env python3
"""
StarFinder — Abstract Motor Transport Layer for StarDrive (ESP32 + 2x TMC2209)

Provides a clean transport abstraction (`MotorTransport`) decoupling GoTo logic
from the underlying physical link:
  - `UsbSerialTransport`: wired USB/NDJSON at 115200 baud with auto-port scan,
    safe DTR/RTS handling (prevents unwanted ESP32 resets), and background
    auto-reconnection when the USB cable is hot-plugged.
  - `WifiMotorTransport`: stub prepared for future wireless StarDrive over
    StarFinder HotSpot (WebSocket/TCP NDJSON).
  - `SimulatedMotorTransport`: full virtual StarDrive ESP32 emulator speaking
    the exact NDJSON protocol for `--simulate` mode and CLI testing.
"""

from __future__ import annotations

import abc
import asyncio
import glob
import inspect
import json
import logging
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional

try:
    import serial  # type: ignore
    from serial.tools import list_ports  # type: ignore

    HAS_PYSERIAL = True
except ImportError:
    serial = None  # type: ignore
    list_ports = None  # type: ignore
    HAS_PYSERIAL = False

logger = logging.getLogger("starfinder.motor.transport")

EventCallback = Callable[[Dict[str, Any]], Any]
ConnectionCallback = Callable[[bool, str], Any]


class MotorTransport(abc.ABC):
    """Abstract base class for StarDrive motor controller transports."""

    def __init__(self) -> None:
        self._event_callback: Optional[EventCallback] = None
        self._connection_callback: Optional[ConnectionCallback] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._connected: bool = False
        self._last_error: Optional[str] = None

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def last_error(self) -> Optional[str]:
        return self._last_error

    @property
    @abc.abstractmethod
    def transport_name(self) -> str:
        """Short identifier for this transport (e.g. 'usb_serial', 'wifi_ws', 'simulated')."""

    @property
    def port(self) -> Optional[str]:
        return None

    def set_event_callback(self, fn: Optional[EventCallback]) -> None:
        """Register callback invoked with each decoded JSON dict received from StarDrive."""
        self._event_callback = fn

    def set_connection_callback(self, fn: Optional[ConnectionCallback]) -> None:
        """Register optional callback invoked on link state changes: fn(connected, detail)."""
        self._connection_callback = fn

    def _dispatch_event(self, event: Dict[str, Any]) -> None:
        cb = self._event_callback
        if cb is None:
            return
        try:
            res = cb(event)
            if inspect.isawaitable(res):
                loop = self._loop
                if loop is not None and loop.is_running():
                    asyncio.ensure_future(res, loop=loop)
        except Exception as exc:
            logger.warning("Motor event callback error: %s", exc)

    def _dispatch_connection_change(self, connected: bool, detail: str = "") -> None:
        cb = self._connection_callback
        if cb is None:
            return
        try:
            res = cb(connected, detail)
            if inspect.isawaitable(res):
                loop = self._loop
                if loop is not None and loop.is_running():
                    asyncio.ensure_future(res, loop=loop)
        except Exception as exc:
            logger.warning("Motor connection callback error: %s", exc)

    def get_info(self) -> Dict[str, Any]:
        return {
            "transport": self.transport_name,
            "connected": self._connected,
            "port": self.port,
            "last_error": self._last_error,
        }

    @abc.abstractmethod
    async def connect(self) -> bool:
        """Establish connection to StarDrive. Returns True if connected."""

    @abc.abstractmethod
    async def disconnect(self) -> None:
        """Close connection and stop any background reader."""

    @abc.abstractmethod
    async def send_json(self, payload: Dict[str, Any]) -> bool:
        """Serialize and transmit a single NDJSON command object."""


class UsbSerialTransport(MotorTransport):
    """
    Wired USB-Serial NDJSON transport (115200 baud, 8N1, '\\n'-delimited).

    Features:
    - Auto-scans `/dev/starfinder_motors`, `/dev/ttyACM*`, `/dev/ttyUSB*`
      (and USB serial COM ports on non-Linux hosts) while avoiding Pi GPIO UART.
    - Configures `DTR=False` and `RTS=False` BEFORE opening the port to avoid
      triggering an unwanted ESP32 bootloader reset.
    - Background auto-reconnect task detects hot-plugged StarDrive hardware.
    """

    DEFAULT_PATTERNS = (
        "/dev/starfinder_motors",
        "/dev/ttyACM*",
        "/dev/ttyUSB*",
    )

    def __init__(
        self,
        port: Optional[str] = None,
        baudrate: int = 115200,
        read_timeout_s: float = 0.1,
        write_timeout_s: float = 0.5,
        reconnect_interval_s: float = 3.0,
    ) -> None:
        super().__init__()
        self._requested_port: Optional[str] = (
            port.strip() if isinstance(port, str) and port.strip() else os.environ.get("STARFINDER_MOTOR_PORT", "").strip() or None
        )
        self._active_port: Optional[str] = None
        self.baudrate: int = int(baudrate)
        self.read_timeout_s: float = float(read_timeout_s)
        self.write_timeout_s: float = float(write_timeout_s)
        self.reconnect_interval_s: float = max(0.5, float(reconnect_interval_s))

        self._serial: Any = None
        self._write_lock = threading.Lock()
        self._reader_stop = threading.Event()
        self._reader_thread: Optional[threading.Thread] = None
        self._reconnect_task: Optional[asyncio.Task] = None
        self._auto_reconnect_enabled: bool = False

    @property
    def transport_name(self) -> str:
        return "usb_serial"

    @property
    def port(self) -> Optional[str]:
        return self._active_port or self._requested_port

    @classmethod
    def discover_ports(cls, requested_port: Optional[str] = None) -> List[str]:
        """Return ordered candidate serial ports for StarDrive."""
        candidates: List[str] = []
        if requested_port:
            candidates.append(requested_port)
            return candidates

        seen = set()
        for pattern in cls.DEFAULT_PATTERNS:
            for match in sorted(glob.glob(pattern)):
                if match not in seen:
                    seen.add(match)
                    candidates.append(match)

        if HAS_PYSERIAL and list_ports is not None:
            try:
                for info in sorted(list_ports.comports(), key=lambda p: p.device or ""):
                    dev = info.device or ""
                    if not dev or dev in seen:
                        continue
                    # Never hijack Raspberry Pi hardware GPIO UART (/dev/ttyAMA*, /dev/serial*)
                    if dev.startswith("/dev/ttyAMA") or dev.startswith("/dev/serial"):
                        continue
                    desc = f"{info.description or ''} {info.manufacturer or ''} {info.hwid or ''}".lower()
                    if any(
                        token in desc or token in dev.lower()
                        for token in ("usb", "acm", "esp", "cp210", "ch340", "ftdi", "silicon labs", "jtag")
                    ):
                        seen.add(dev)
                        candidates.append(dev)
            except Exception as exc:
                logger.debug("Serial port enumeration warning: %s", exc)

        return candidates

    def _open_port_sync(self, port_path: str) -> Any:
        """Open serial port with DTR/RTS explicitly disabled to prevent ESP32 auto-reset."""
        if not HAS_PYSERIAL or serial is None:
            raise RuntimeError("pyserial non installato (eseguire: pip install pyserial)")

        ser = serial.Serial()
        ser.port = port_path
        ser.baudrate = self.baudrate
        ser.bytesize = serial.EIGHTBITS
        ser.parity = serial.PARITY_NONE
        ser.stopbits = serial.STOPBITS_ONE
        ser.timeout = self.read_timeout_s
        ser.write_timeout = self.write_timeout_s
        ser.xonxoff = False
        ser.rtscts = False
        ser.dsrdtr = False
        # ESP32-S3 native USB CDC (/dev/ttyACM*) requires DTR=True to transmit/receive,
        # while keeping RTS=False avoids triggering the EN/IO0 bootloader reset circuit.
        try:
            ser.dtr = True
            ser.rts = False
        except Exception:
            pass
        ser.open()
        # Re-assert after open on drivers that latch on open()
        try:
            ser.dtr = True
            ser.rts = False
        except Exception:
            pass
        try:
            ser.reset_input_buffer()
        except Exception:
            pass
        return ser

    def set_port(self, port: Optional[str]) -> None:
        """Update target serial port (None or 'auto' enables automatic discovery)."""
        cleaned = (port or "").strip()
        self._requested_port = None if (not cleaned or cleaned.lower() == "auto") else cleaned

    def get_available_ports(self) -> List[str]:
        return self.discover_ports(None)

    async def connect(self) -> bool:
        self._loop = asyncio.get_running_loop()
        if self._connected and self._serial is not None and getattr(self._serial, "is_open", False):
            return True

        if not HAS_PYSERIAL:
            self._last_error = "Libreria pyserial non disponibile sul sistema."
            return False

        candidates = self.discover_ports(self._requested_port)
        if not candidates:
            self._last_error = "Nessuna porta USB StarDrive rilevata (/dev/starfinder_motors, /dev/ttyACM*, /dev/ttyUSB*)."
            return False

        last_exc: Optional[Exception] = None
        for candidate in candidates:
            try:
                ser = await asyncio.to_thread(self._open_port_sync, candidate)
                self._serial = ser
                self._active_port = candidate
                self._connected = True
                self._last_error = None
                self._start_reader_thread()
                logger.info("StarDrive USB connesso su %s @ %d baud", candidate, self.baudrate)
                self._dispatch_connection_change(True, f"USB connesso su {candidate}")
                return True
            except Exception as exc:
                last_exc = exc
                logger.debug("Impossibile aprire %s: %s", candidate, exc)

        self._last_error = f"Connessione USB fallita ({last_exc})" if last_exc else "Nessuna porta USB apribile."
        return False

    def _start_reader_thread(self) -> None:
        self._reader_stop.clear()
        self._reader_thread = threading.Thread(
            target=self._reader_loop,
            name="stardrive-usb-rx",
            daemon=True,
        )
        self._reader_thread.start()

    def _reader_loop(self) -> None:
        buf = bytearray()
        while not self._reader_stop.is_set():
            ser = self._serial
            if ser is None or not getattr(ser, "is_open", False):
                break
            try:
                chunk = ser.readline()
                if not chunk:
                    continue
                buf.extend(chunk)
                if not buf.endswith(b"\n"):
                    # Keep accumulating until newline or safety cap (16 KB)
                    if len(buf) > 16384:
                        buf.clear()
                    continue
                line = bytes(buf).decode("utf-8", errors="ignore").strip()
                buf.clear()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    logger.debug("StarDrive RX non-JSON ignorato: %s", line[:120])
                    continue
                if isinstance(obj, dict):
                    loop = self._loop
                    if loop is not None and loop.is_running():
                        loop.call_soon_threadsafe(self._dispatch_event, obj)
                    else:
                        self._dispatch_event(obj)
            except Exception as exc:
                if not self._reader_stop.is_set():
                    self._last_error = f"Cavo USB disconnesso o errore lettura ({exc})"
                    logger.warning("StarDrive USB disconnesso (%s): %s", self._active_port, exc)
                    self._handle_link_drop_from_thread(self._last_error)
                break

    def _handle_link_drop_from_thread(self, reason: str) -> None:
        self._connected = False
        ser = self._serial
        self._serial = None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._dispatch_connection_change, False, reason)
        else:
            self._dispatch_connection_change(False, reason)

    async def disconnect(self) -> None:
        self.stop_auto_reconnect()
        was_connected = self._connected
        self._reader_stop.set()
        self._connected = False
        ser = self._serial
        self._serial = None
        if ser is not None:
            try:
                await asyncio.to_thread(ser.close)
            except Exception:
                pass
        if self._reader_thread is not None and self._reader_thread.is_alive():
            await asyncio.to_thread(self._reader_thread.join, 1.0)
        self._reader_thread = None
        if was_connected:
            self._dispatch_connection_change(False, "Disconnesso")

    def _write_line_sync(self, raw_bytes: bytes) -> bool:
        with self._write_lock:
            ser = self._serial
            if ser is None or not getattr(ser, "is_open", False):
                return False
            ser.write(raw_bytes)
            ser.flush()
            return True

    async def send_json(self, payload: Dict[str, Any]) -> bool:
        if not self._connected or self._serial is None:
            self._last_error = "StarDrive USB non connesso."
            return False
        try:
            line = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
            ok = await asyncio.to_thread(self._write_line_sync, line)
            if not ok:
                self._last_error = "Porta seriale chiusa durante l'invio."
            return ok
        except Exception as exc:
            self._last_error = f"Errore scrittura USB: {exc}"
            logger.warning("StarDrive USB write error: %s", exc)
            self._handle_link_drop_from_thread(self._last_error)
            return False

    def start_auto_reconnect(self, on_connected: Optional[Callable[[], Any]] = None) -> None:
        """Start background task that scans and reconnects when StarDrive USB is hot-plugged."""
        self._auto_reconnect_enabled = True
        if self._reconnect_task is not None and not self._reconnect_task.done():
            return
        self._loop = asyncio.get_running_loop()
        self._reconnect_task = asyncio.create_task(
            self._auto_reconnect_loop(on_connected),
            name="stardrive-usb-reconnect",
        )

    def stop_auto_reconnect(self) -> None:
        self._auto_reconnect_enabled = False
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
            self._reconnect_task = None

    async def _auto_reconnect_loop(self, on_connected: Optional[Callable[[], Any]]) -> None:
        while self._auto_reconnect_enabled:
            try:
                if not self._connected:
                    ok = await self.connect()
                    if ok and on_connected is not None:
                        res = on_connected()
                        if inspect.isawaitable(res):
                            await res
                await asyncio.sleep(self.reconnect_interval_s)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("StarDrive auto-reconnect cycle error: %s", exc)
                await asyncio.sleep(self.reconnect_interval_s)


class WifiMotorTransport(MotorTransport):
    """
    Stub transport for future wireless StarDrive connectivity over the
    StarFinder HotSpot (WebSocket/TCP NDJSON) without altering GoTo logic.
    """

    def __init__(self, host: str = "192.168.4.50", port: int = 81, ws_path: str = "/ws") -> None:
        super().__init__()
        self.host = host
        self.ws_port = int(port)
        self.ws_path = ws_path

    @property
    def transport_name(self) -> str:
        return "wifi_ws"

    @property
    def port(self) -> Optional[str]:
        return f"ws://{self.host}:{self.ws_port}{self.ws_path}"

    async def connect(self) -> bool:
        self._last_error = (
            "Trasporto Wi-Fi StarDrive non ancora attivo in questa versione (usare USB NDJSON)."
        )
        logger.info("WifiMotorTransport.connect() stub called for %s", self.port)
        return False

    async def disconnect(self) -> None:
        self._connected = False

    async def send_json(self, payload: Dict[str, Any]) -> bool:
        self._last_error = "WifiMotorTransport non connesso (stub futuro)."
        return False


class SimulatedMotorTransport(MotorTransport):
    """
    Virtual StarDrive ESP32 emulator speaking the exact NDJSON protocol.
    Used in `--simulate` mode and automated CLI tests to exercise the full
    Slew -> Plate Solve -> Nudge -> Track loop without physical hardware.
    """

    def __init__(
        self,
        on_motion_step: Optional[Callable[[float, float], Any]] = None,
        step_interval_s: float = 0.08,
        slew_error_fraction: float = 0.03,
        max_slew_duration_s: float = 1.6,
        max_nudge_duration_s: float = 0.45,
    ) -> None:
        super().__init__()
        self._on_motion_step = on_motion_step
        self.step_interval_s = max(0.01, float(step_interval_s))
        self.slew_error_fraction = float(slew_error_fraction)
        self.max_slew_duration_s = max(0.05, float(max_slew_duration_s))
        self.max_nudge_duration_s = max(0.05, float(max_nudge_duration_s))

        self.fw_version = "StarDrive-Sim v0.1.0"
        self.motors_enabled: bool = True
        self.tracking_enabled: bool = False
        self.track_rate_az_arcsec: float = 0.0
        self.track_rate_alt_arcsec: float = 0.0
        self.config: Dict[str, Any] = {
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
        self._move_task: Optional[asyncio.Task] = None
        self.tx_log: List[Dict[str, Any]] = []

    @property
    def transport_name(self) -> str:
        return "simulated"

    @property
    def port(self) -> Optional[str]:
        return "sim://stardrive-esp32"

    async def connect(self) -> bool:
        self._loop = asyncio.get_running_loop()
        self._connected = True
        self._last_error = None
        self._dispatch_connection_change(True, "StarDrive Simulatore connesso")
        return True

    async def disconnect(self) -> None:
        if self._move_task is not None and not self._move_task.done():
            self._move_task.cancel()
            try:
                await self._move_task
            except asyncio.CancelledError:
                pass
            self._move_task = None
        was = self._connected
        self._connected = False
        if was:
            self._dispatch_connection_change(False, "StarDrive Simulatore disconnesso")

    async def send_json(self, payload: Dict[str, Any]) -> bool:
        if not self._connected:
            self._last_error = "StarDrive Simulatore non connesso."
            return False

        self.tx_log.append(dict(payload))
        cmd = str(payload.get("cmd", "")).lower()

        if cmd == "ping":
            self._emit_soon(
                {
                    "id": payload.get("id"),
                    "ok": True,
                    "evt": "hello",
                    "fw": self.fw_version,
                    "protocol": 1,
                    "axes": ["az", "alt"],
                    "enabled": self.motors_enabled,
                }
            )
            return True

        if cmd == "get_config":
            self._emit_soon({"id": payload.get("id"), "evt": "config", "ok": True, **self.config})
            return True

        if cmd in ("config", "set_config"):
            for k in list(self.config.keys()):
                if k in payload:
                    self.config[k] = payload[k]
            if "invert_az" in payload:
                self.config["invert_az"] = bool(payload["invert_az"])
                self.config["inv_az"] = self.config["invert_az"]
            elif "inv_az" in payload:
                self.config["inv_az"] = bool(payload["inv_az"])
                self.config["invert_az"] = self.config["inv_az"]
            if "invert_alt" in payload:
                self.config["invert_alt"] = bool(payload["invert_alt"])
                self.config["inv_alt"] = self.config["invert_alt"]
            elif "inv_alt" in payload:
                self.config["inv_alt"] = bool(payload["inv_alt"])
                self.config["invert_alt"] = self.config["inv_alt"]
            if "steps_per_deg_override" in payload:
                ov = payload["steps_per_deg_override"]
                if isinstance(ov, dict):
                    if "az" in ov:
                        self.config["steps_per_deg_override_az"] = ov["az"]
                        self.config["steps_per_deg_az"] = ov["az"]
                    if "alt" in ov:
                        self.config["steps_per_deg_override_alt"] = ov["alt"]
                        self.config["steps_per_deg_alt"] = ov["alt"]
                elif ov is not None:
                    self.config["steps_per_deg_override_az"] = ov
                    self.config["steps_per_deg_override_alt"] = ov
            self._emit_soon({"id": payload.get("id"), "evt": "config", "ok": True, **self.config})
            return True

        if cmd == "enable":
            self.motors_enabled = bool(payload.get("enabled", True))
            if not self.motors_enabled:
                self._cancel_move()
                self.tracking_enabled = False
            self._emit_soon({"evt": "enabled", "enabled": self.motors_enabled})
            return True

        if cmd == "stop":
            self._cancel_move()
            self.tracking_enabled = False
            self._emit_soon({"evt": "stopped", "emergency": bool(payload.get("emergency", False))})
            return True

        if cmd == "track":
            en = payload["enable"] if "enable" in payload else payload.get("enabled", False)
            self.tracking_enabled = bool(en)
            self.track_rate_az_arcsec = float(payload.get("rate_az", payload.get("rate_az_arcsec", 0.0)))
            self.track_rate_alt_arcsec = float(payload.get("rate_alt", payload.get("rate_alt_arcsec", 0.0)))
            if self.tracking_enabled:
                self.motors_enabled = True
            self._emit_soon(
                {
                    "id": payload.get("id"),
                    "ok": True,
                    "evt": "track",
                    "enable": self.tracking_enabled,
                    "enabled": self.tracking_enabled,
                    "rate_az": self.track_rate_az_arcsec,
                    "rate_alt": self.track_rate_alt_arcsec,
                    "rate_az_arcsec": self.track_rate_az_arcsec,
                    "rate_alt_arcsec": self.track_rate_alt_arcsec,
                }
            )
            return True

        if cmd == "slew":
            self._cancel_move()
            self.motors_enabled = True
            d_az = float(payload.get("d_az", payload.get("az", 0.0)))
            d_alt = float(payload.get("d_alt", payload.get("alt", 0.0)))
            self._move_task = asyncio.create_task(
                self._simulate_move(d_az=d_az, d_alt=d_alt, mode="slew"),
                name="stardrive-sim-slew",
            )
            return True

        if cmd == "move_rel":
            self._cancel_move()
            self.motors_enabled = True
            d_az = float(payload.get("d_az", 0.0))
            d_alt = float(payload.get("d_alt", 0.0))
            mode = str(payload.get("mode", "slew"))
            self._move_task = asyncio.create_task(
                self._simulate_move(d_az=d_az, d_alt=d_alt, mode=mode),
                name=f"stardrive-sim-move-{mode}",
            )
            return True

        self._emit_soon({"evt": "error", "error": f"Unknown command: {cmd}"})
        return True

    def _cancel_move(self) -> None:
        if self._move_task is not None and not self._move_task.done():
            self._move_task.cancel()
        self._move_task = None

    def _emit_soon(self, event: Dict[str, Any]) -> None:
        loop = self._loop or asyncio.get_running_loop()
        loop.call_soon(self._dispatch_event, event)

    async def _simulate_move(self, d_az: float, d_alt: float, mode: str) -> None:
        # Simulate slight mechanical backlash/gear error on coarse slew so closed-loop nudge runs
        err_factor = (1.0 - self.slew_error_fraction) if mode == "slew" else 1.0
        actual_az = d_az * err_factor
        actual_alt = d_alt * err_factor

        speed = max(0.5, float(self.config.get("max_speed_deg_s", 4.0)))
        max_axis = max(abs(d_az), abs(d_alt))
        cap = self.max_slew_duration_s if mode == "slew" else self.max_nudge_duration_s
        duration = min(cap, max(self.step_interval_s * 2.0, max_axis / speed))
        steps = max(2, int(round(duration / self.step_interval_s)))

        step_az = actual_az / steps
        step_alt = actual_alt / steps

        try:
            for i in range(1, steps + 1):
                await asyncio.sleep(self.step_interval_s)
                if self._on_motion_step is not None:
                    res = self._on_motion_step(step_az, step_alt)
                    if inspect.isawaitable(res):
                        await res
                frac_rem = max(0.0, 1.0 - (i / steps))
                self._dispatch_event(
                    {
                        "evt": "progress",
                        "mode": mode,
                        "rem_az": round(d_az * frac_rem, 4),
                        "rem_alt": round(d_alt * frac_rem, 4),
                    }
                )

            self._dispatch_event(
                {
                    "evt": "arrived",
                    "mode": mode,
                    "moved_az": round(actual_az, 4),
                    "moved_alt": round(actual_alt, 4),
                }
            )
        except asyncio.CancelledError:
            raise
