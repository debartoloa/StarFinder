#!/usr/bin/env python3
"""
StarFinder v0.2.0 - Centralized Hardware, UART (LX200) & Autoguider Configuration

Supports environment variable overrides for Raspberry Pi 2 Model B (1GB RAM)
and desktop simulation without editing source files:
  - STARFINDER_UART_PORT   (default: /dev/serial0; e.g. /dev/ttyAMA0, /dev/ttyUSB0, COM3, mock)
  - STARFINDER_UART_BAUD   (default: 9600; supports 9600, 115200)
  - STARFINDER_UART_POLL_MS (default: 150; 100-250 ms recommended for Pi 2)
  - STARFINDER_GUIDE_DEADBAND_ARCSEC (default: 5.0)
  - STARFINDER_GUIDE_GAIN_RA         (default: 15.0 ms/arcsec)
  - STARFINDER_GUIDE_GAIN_DEC        (default: 15.0 ms/arcsec)
  - STARFINDER_GUIDE_MAX_PULSE_MS    (default: 1500)
  - STARFINDER_GUIDE_MIN_INTERVAL_MS (default: 500)
  - STARFINDER_GUIDE_MAX_MISSED      (default: 5)
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from typing import Any, Dict


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class UARTConfig:
    """
    UART configuration for Meade LX200 output to DobsonPilot / external mount controllers.
    On Raspberry Pi 2 Model B, `/dev/serial0` maps to hardware UART `/dev/ttyAMA0`
    (GPIO 14 TX / GPIO 15 RX, 3.3V logic levels, 8N1).
    """

    port: str = "/dev/serial0"
    baudrate: int = 9600
    bytesize: int = 8
    parity: str = "N"
    stopbits: int = 1
    read_timeout_s: float = 0.05
    write_timeout_s: float = 0.25
    poll_interval_ms: int = 150  # 100-250 ms lightweight polling on Pi 2

    @classmethod
    def from_env(cls) -> "UARTConfig":
        baud = _env_int("STARFINDER_UART_BAUD", 9600)
        if baud not in (9600, 19200, 38400, 57600, 115200):
            baud = 9600
        poll_ms = max(50, min(500, _env_int("STARFINDER_UART_POLL_MS", 150)))
        return cls(
            port=os.environ.get("STARFINDER_UART_PORT", "/dev/serial0").strip() or "/dev/serial0",
            baudrate=baud,
            poll_interval_ms=poll_ms,
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class GuiderConfig:
    """Proportional guiding loop parameters with deadband and pulse safety limits."""

    deadband_arcsec: float = 5.0
    gain_ra: float = 15.0          # ms of guide pulse per arcsecond of RA error
    gain_dec: float = 15.0         # ms of guide pulse per arcsecond of Dec error
    min_pulse_ms: int = 40         # Ignore sub-40ms micro-pulses
    max_pulse_ms: int = 1500       # Strict watchdog upper limit per pulse
    min_correction_interval_ms: int = 500  # Minimum cooldown between corrections
    max_missed_frames: int = 5     # Consecutive unsolved frames before safety stop
    invert_ra: bool = False
    invert_dec: bool = False

    @classmethod
    def from_env(cls) -> "GuiderConfig":
        return cls(
            deadband_arcsec=max(0.5, min(120.0, _env_float("STARFINDER_GUIDE_DEADBAND_ARCSEC", 5.0))),
            gain_ra=max(0.5, min(200.0, _env_float("STARFINDER_GUIDE_GAIN_RA", 15.0))),
            gain_dec=max(0.5, min(200.0, _env_float("STARFINDER_GUIDE_GAIN_DEC", 15.0))),
            min_pulse_ms=max(10, min(500, _env_int("STARFINDER_GUIDE_MIN_PULSE_MS", 40))),
            max_pulse_ms=max(100, min(5000, _env_int("STARFINDER_GUIDE_MAX_PULSE_MS", 1500))),
            min_correction_interval_ms=max(
                100, min(10000, _env_int("STARFINDER_GUIDE_MIN_INTERVAL_MS", 500))
            ),
            max_missed_frames=max(1, min(30, _env_int("STARFINDER_GUIDE_MAX_MISSED", 5))),
            invert_ra=_env_bool("STARFINDER_GUIDE_INVERT_RA", False),
            invert_dec=_env_bool("STARFINDER_GUIDE_INVERT_DEC", False),
        )

    def update(self, **kwargs: Any) -> "GuiderConfig":
        """Validate and apply partial runtime parameter updates."""
        if "deadband" in kwargs and "deadband_arcsec" not in kwargs:
            kwargs["deadband_arcsec"] = kwargs["deadband"]

        if kwargs.get("deadband_arcsec") is not None:
            self.deadband_arcsec = round(max(0.5, min(120.0, float(kwargs["deadband_arcsec"]))), 2)
        if kwargs.get("gain_ra") is not None:
            self.gain_ra = round(max(0.5, min(200.0, float(kwargs["gain_ra"]))), 2)
        if kwargs.get("gain_dec") is not None:
            self.gain_dec = round(max(0.5, min(200.0, float(kwargs["gain_dec"]))), 2)
        if kwargs.get("min_pulse_ms") is not None:
            self.min_pulse_ms = max(10, min(500, int(round(float(kwargs["min_pulse_ms"])))))
        if kwargs.get("max_pulse_ms") is not None:
            self.max_pulse_ms = max(100, min(5000, int(round(float(kwargs["max_pulse_ms"])))))
        if self.min_pulse_ms > self.max_pulse_ms:
            self.min_pulse_ms = self.max_pulse_ms
        if kwargs.get("min_correction_interval_ms") is not None:
            self.min_correction_interval_ms = max(
                100, min(10000, int(round(float(kwargs["min_correction_interval_ms"]))))
            )
        if kwargs.get("max_missed_frames") is not None:
            self.max_missed_frames = max(1, min(30, int(round(float(kwargs["max_missed_frames"])))))
        if kwargs.get("invert_ra") is not None:
            self.invert_ra = bool(kwargs["invert_ra"])
        if kwargs.get("invert_dec") is not None:
            self.invert_dec = bool(kwargs["invert_dec"])
        return self

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
