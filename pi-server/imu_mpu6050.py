#!/usr/bin/env python3
"""
StarFinder v0.2.1 - Real-Time MPU-6050 I2C IMU Reader & Dead-Reckoning Fusion

Reads an MPU-6050 (GY-521) on Raspberry Pi I2C1 (/dev/i2c-1, address 0x68)
using `smbus2` (or `smbus` fallback). Always probes real hardware at 0x68
even when the server runs in `--simulate` mode for the camera/plate solver.

Features:
- Wakes MPU-6050 (`PWR_MGMT_1 = 0x00`), sets DLPF (~44 Hz), ±250°/s gyro, ±2g accel.
- Coherent 14-byte burst read (`0x3B..0x48`) in a lightweight ~25 Hz background thread.
- Startup gyro bias calibration + stationary deadband (inspired by PiFinder `imu_pi.py`).
- Complementary filter for smooth Altitude (pitch) + Gyro Z integration for Azimuth.
- Built-in J2000 RA/Dec <-> Local Alt/Az conversion (Meeus) so IMU motion updates
  `ra`/`dec`/`roll` in `TELEMETRY` in real time.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, Optional, Tuple

logger = logging.getLogger("starfinder.imu")

DEFAULT_MOUNT_CONFIG_PATH = Path(__file__).resolve().parent / "data" / "imu_mount.json"

# MPU-6050 Register Map
REG_PWR_MGMT_1 = 0x6B
REG_CONFIG = 0x1A
REG_GYRO_CONFIG = 0x1B
REG_ACCEL_CONFIG = 0x1C
REG_ACCEL_XOUT_H = 0x3B
REG_WHO_AM_I = 0x75

ACCEL_SCALE_2G = 16384.0  # LSB / g
GYRO_SCALE_250DPS = 131.0  # LSB / (deg/s)
DEFAULT_SLEW_THRESHOLD_DPS = 3.0  # deg/s above which stars streak during 800ms exposure


def _s16(hi: int, lo: int) -> int:
    val = (hi << 8) | lo
    return val - 65536 if val >= 32768 else val


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


# ---------------------------------------------------------------------------
# Astronomical Coordinate Helpers (J2000 RA/Dec <-> Local Alt/Az)
# ---------------------------------------------------------------------------

def _julian_day(dt: Optional[datetime] = None) -> float:
    if dt is None:
        dt = datetime.now(timezone.utc)
    elif dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)

    y = dt.year
    m = dt.month
    d = dt.day + (dt.hour + (dt.minute + (dt.second + dt.microsecond / 1e6) / 60.0) / 60.0) / 24.0
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + (a // 4)
    return int(365.25 * (y + 4716)) + int(30.6001 * (m + 1)) + d + b - 1524.5


def _lst_degrees(dt: Optional[datetime], lon_deg: float) -> float:
    jd = _julian_day(dt)
    t = (jd - 2451545.0) / 36525.0
    gmst = (
        280.46061837
        + 360.98564736629 * (jd - 2451545.0)
        + 0.000387933 * t * t
        - (t * t * t) / 38710000.0
    )
    return (gmst + lon_deg) % 360.0


def radec_to_altaz(
    ra_deg: float,
    dec_deg: float,
    lat_deg: float,
    lon_deg: float,
    dt: Optional[datetime] = None,
) -> Tuple[float, float]:
    """Convert J2000 RA/Dec (deg) to local (alt_deg, az_deg)."""
    lst = _lst_degrees(dt, lon_deg)
    ha = math.radians((lst - ra_deg) % 360.0)
    dec = math.radians(dec_deg)
    lat = math.radians(lat_deg)

    sin_alt = math.sin(dec) * math.sin(lat) + math.cos(dec) * math.cos(lat) * math.cos(ha)
    alt = math.asin(_clamp(sin_alt, -1.0, 1.0))

    cos_alt = math.cos(alt)
    if abs(cos_alt) < 1e-9:
        return math.degrees(alt), 0.0

    sin_az = -math.sin(ha) * math.cos(dec) / cos_alt
    cos_az = (math.sin(dec) - math.sin(alt) * math.sin(lat)) / (cos_alt * math.cos(lat) + 1e-12)
    az = math.degrees(math.atan2(sin_az, cos_az)) % 360.0
    return math.degrees(alt), az


def altaz_to_radec(
    alt_deg: float,
    az_deg: float,
    lat_deg: float,
    lon_deg: float,
    dt: Optional[datetime] = None,
) -> Tuple[float, float]:
    """Convert local (alt_deg, az_deg) to J2000 (ra_deg, dec_deg)."""
    lst = _lst_degrees(dt, lon_deg)
    alt = math.radians(alt_deg)
    az = math.radians(az_deg)
    lat = math.radians(lat_deg)

    sin_dec = math.sin(alt) * math.sin(lat) + math.cos(alt) * math.cos(lat) * math.cos(az)
    dec = math.asin(_clamp(sin_dec, -1.0, 1.0))

    cos_dec = math.cos(dec)
    if abs(cos_dec) < 1e-9:
        return 0.0, math.degrees(dec)

    sin_ha = -math.sin(az) * math.cos(alt) / cos_dec
    cos_ha = (math.sin(alt) - math.sin(dec) * math.sin(lat)) / (cos_dec * math.cos(lat) + 1e-12)
    ha_deg = math.degrees(math.atan2(sin_ha, cos_ha)) % 360.0
    ra_deg = (lst - ha_deg) % 360.0
    return ra_deg, math.degrees(dec)


class MPU6050Reader:
    """
    Lightweight non-blocking MPU-6050 I2C reader with complementary filter.
    Automatically falls back to inactive/simulated mode if no physical 0x68 device exists.
    """

    def __init__(
        self,
        bus: int = 1,
        address: int = 0x68,
        poll_hz: float = 25.0,
        gyro_deadband_dps: float = 0.35,
        slew_threshold_dps: float = DEFAULT_SLEW_THRESHOLD_DPS,
        mount_config_path: Optional[Path] = None,
    ) -> None:
        self.bus_num = int(bus)
        self.address = int(address)
        self.poll_period = 1.0 / max(5.0, min(100.0, float(poll_hz)))
        self.gyro_deadband_dps = float(gyro_deadband_dps)
        self.slew_threshold_dps = float(slew_threshold_dps)
        self.mount_config_path = Path(mount_config_path) if mount_config_path else DEFAULT_MOUNT_CONFIG_PATH

        self._bus: Any = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self.present: bool = False
        self.source: str = "none"
        self.last_error: Optional[str] = None
        self.error_count: int = 0

        # Mount calibration (pitch_offset_deg + yaw_sign)
        self.pitch_offset_deg: float = 0.0
        self.yaw_sign: int = 1
        self._load_mount_config()

        # Orientation & slew state (degrees / deg/s)
        self._raw_pitch_deg: float = 0.0
        self.pitch_deg: float = 0.0   # Calibrated Altitude (raw_pitch - pitch_offset)
        self.roll_deg: float = 0.0
        self.yaw_deg: float = 0.0     # Gravity-projected Azimuth [0..360)
        self.moving: bool = False
        self.angular_rate_dps: float = 0.0
        self.slewing: bool = False
        self._rate_history: Deque[Tuple[float, float]] = deque(maxlen=150)
        self.sample_count: int = 0
        self.last_update_ts: float = 0.0

        # Gyro bias offsets (deg/s)
        self._gx_bias: float = 0.0
        self._gy_bias: float = 0.0
        self._gz_bias: float = 0.0
        self._last_sample_t: float = 0.0

    def open(self) -> bool:
        """Probe `/dev/i2c-<bus>` at `0x68` and wake the MPU-6050."""
        smbus_cls = None
        try:
            from smbus2 import SMBus  # type: ignore

            smbus_cls = SMBus
        except ImportError:
            try:
                from smbus import SMBus  # type: ignore

                smbus_cls = SMBus
            except ImportError as exc:
                self.present = False
                self.source = "none"
                self.last_error = f"Neither smbus2 nor smbus installed: {exc}"
                logger.info("IMU disabled (%s)", self.last_error)
                return False

        try:
            bus = smbus_cls(self.bus_num)
            # Wake up MPU-6050 (clear SLEEP bit)
            bus.write_byte_data(self.address, REG_PWR_MGMT_1, 0x00)
            time.sleep(0.05)
            # Configure DLPF (~44 Hz), Gyro ±250°/s, Accel ±2g
            bus.write_byte_data(self.address, REG_CONFIG, 0x03)
            bus.write_byte_data(self.address, REG_GYRO_CONFIG, 0x00)
            bus.write_byte_data(self.address, REG_ACCEL_CONFIG, 0x00)

            who = bus.read_byte_data(self.address, REG_WHO_AM_I)
            self._bus = bus
            self.present = True
            self.source = "mpu6050"
            self.last_error = None

            self._calibrate_initial()
            logger.info(
                "MPU-6050 detected on /dev/i2c-%d @ 0x%02X (WHO_AM_I=0x%02X, pitch=%.2f°, roll=%.2f°)",
                self.bus_num,
                self.address,
                who,
                self.pitch_deg,
                self.roll_deg,
            )
            return True
        except Exception as exc:
            self.present = False
            self.source = "none"
            self.last_error = f"MPU-6050 not detected on /dev/i2c-{self.bus_num} @ 0x{self.address:02X}: {exc}"
            logger.warning("%s", self.last_error)
            return False

    def _read_raw_burst(self) -> Tuple[float, float, float, float, float, float]:
        """Read 14 bytes (0x3B..0x48) -> (ax_g, ay_g, az_g, gx_dps, gy_dps, gz_dps)."""
        data = self._bus.read_i2c_block_data(self.address, REG_ACCEL_XOUT_H, 14)
        ax = _s16(data[0], data[1]) / ACCEL_SCALE_2G
        ay = _s16(data[2], data[3]) / ACCEL_SCALE_2G
        az = _s16(data[4], data[5]) / ACCEL_SCALE_2G
        gx = _s16(data[8], data[9]) / GYRO_SCALE_250DPS
        gy = _s16(data[10], data[11]) / GYRO_SCALE_250DPS
        gz = _s16(data[12], data[13]) / GYRO_SCALE_250DPS
        return ax, ay, az, gx, gy, gz

    def _calibrate_initial(self) -> None:
        """Compute initial tilt (pitch/roll) and startup gyro bias from 15 samples."""
        gx_sum = gy_sum = gz_sum = 0.0
        ax_sum = ay_sum = az_sum = 0.0
        n = 15
        for _ in range(n):
            ax, ay, az, gx, gy, gz = self._read_raw_burst()
            ax_sum += ax
            ay_sum += ay
            az_sum += az
            gx_sum += gx
            gy_sum += gy
            gz_sum += gz
            time.sleep(0.01)

        self._gx_bias = gx_sum / n
        self._gy_bias = gy_sum / n
        self._gz_bias = gz_sum / n

        ax_avg = ax_sum / n
        ay_avg = ay_sum / n
        az_avg = az_sum / n
        self._raw_pitch_deg = math.degrees(math.atan2(ax_avg, math.hypot(ay_avg, az_avg)))
        self.pitch_deg = self._raw_pitch_deg - self.pitch_offset_deg
        self.roll_deg = math.degrees(math.atan2(ay_avg, az_avg))
        self._last_sample_t = time.monotonic()

    def _load_mount_config(self) -> None:
        try:
            if self.mount_config_path.is_file():
                data = json.loads(self.mount_config_path.read_text(encoding="utf-8"))
                self.pitch_offset_deg = float(data.get("pitch_offset_deg", 0.0))
                sign = int(data.get("yaw_sign", 1))
                self.yaw_sign = -1 if sign < 0 else 1
        except Exception as exc:
            logger.warning("Could not load %s (%s); using defaults.", self.mount_config_path, exc)

    def _save_mount_config(self) -> None:
        self.mount_config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pitch_offset_deg": round(self.pitch_offset_deg, 3),
            "yaw_sign": int(self.yaw_sign),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self.mount_config_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def calibrate_level(self, save: bool = True) -> Dict[str, Any]:
        """Zero out mechanical pitch offset when the telescope tube is horizontally leveled."""
        with self._lock:
            self.pitch_offset_deg = float(self._raw_pitch_deg)
            self.pitch_deg = 0.0
        if save:
            self._save_mount_config()
        logger.info("IMU level calibrated: pitch_offset_deg=%.2f°", self.pitch_offset_deg)
        return {
            "ok": True,
            "pitch_offset_deg": round(self.pitch_offset_deg, 3),
            "yaw_sign": int(self.yaw_sign),
        }

    def start(self) -> bool:
        if not self.present and not self.open():
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._poll_loop, name="starfinder-mpu6050", daemon=True
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._bus is not None:
            try:
                self._bus.close()
            except Exception:
                pass
            self._bus = None

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            t0 = time.monotonic()
            try:
                ax, ay, az, gx, gy, gz = self._read_raw_burst()
                now = time.monotonic()
                dt = max(0.001, min(0.25, now - self._last_sample_t))
                self._last_sample_t = now

                gx_c = gx - self._gx_bias
                gy_c = gy - self._gy_bias
                gz_c = gz - self._gz_bias

                accel_pitch = math.degrees(math.atan2(ax, math.hypot(ay, az)))
                accel_roll = math.degrees(math.atan2(ay, az))

                # Gravity unit vector g_hat for arbitrary 3D sensor orientation
                a_norm = math.sqrt(ax * ax + ay * ay + az * az)
                if a_norm > 0.1:
                    gh_x, gh_y, gh_z = ax / a_norm, ay / a_norm, az / a_norm
                else:
                    gh_x, gh_y, gh_z = 0.0, 0.0, 1.0

                # Azimuth angular rate: clockwise from above = -(omega . g_hat) * yaw_sign
                omega_az = self.yaw_sign * (-(gx_c * gh_x + gy_c * gh_y + gz_c * gh_z))

                # Complementary filter (96% gyro, 4% accelerometer) with wrap-around for inverted roll (~±180°)
                alpha = 0.96
                with self._lock:
                    self._raw_pitch_deg = alpha * (self._raw_pitch_deg - gy_c * dt) + (1.0 - alpha) * accel_pitch
                    self.pitch_deg = self._raw_pitch_deg - self.pitch_offset_deg

                    roll_pred = self.roll_deg + gx_c * dt
                    roll_err = ((accel_roll - roll_pred + 540.0) % 360.0) - 180.0
                    self.roll_deg = ((roll_pred + (1.0 - alpha) * roll_err + 180.0) % 360.0) - 180.0

                    # Deadband on gravity-projected Azimuth rate to avoid stationary yaw drift
                    if abs(omega_az) >= self.gyro_deadband_dps:
                        self.yaw_deg = (self.yaw_deg + omega_az * dt) % 360.0

                    gyro_mag = max(abs(gx_c), abs(gy_c), abs(gz_c))
                    angular_rate = math.sqrt(gx_c * gx_c + gy_c * gy_c + gz_c * gz_c)
                    self.angular_rate_dps = angular_rate
                    self.moving = gyro_mag >= self.gyro_deadband_dps
                    self.slewing = angular_rate > self.slew_threshold_dps
                    self._rate_history.append((now, angular_rate))
                    self.sample_count += 1
                    self.last_update_ts = now
                    self.last_error = None
            except Exception as exc:
                with self._lock:
                    self.error_count += 1
                    self.last_error = f"I2C read error: {exc}"
                if self.error_count in (1, 10, 50):
                    logger.error("MPU-6050 read error (%d): %s", self.error_count, exc)

            elapsed = time.monotonic() - t0
            sleep_s = self.poll_period - elapsed
            if sleep_s > 0:
                self._stop_event.wait(timeout=sleep_s)

    def get_peak_angular_rate_since(self, since_ts: float) -> float:
        """Return peak 3D angular velocity (deg/s) recorded since `since_ts` (monotonic clock)."""
        with self._lock:
            peak = self.angular_rate_dps
            for ts, rate in self._rate_history:
                if ts >= since_ts and rate > peak:
                    peak = rate
            return peak

    def get_sample(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "present": self.present,
                "source": self.source,
                "pitch_deg": round(self.pitch_deg, 2),
                "roll_deg": round(self.roll_deg, 2),
                "yaw_deg": round(self.yaw_deg, 2),
                "moving": self.moving,
                "angular_rate_dps": round(self.angular_rate_dps, 2),
                "slewing": self.slewing,
                "slew_threshold_dps": self.slew_threshold_dps,
                "samples": self.sample_count,
                "error_count": self.error_count,
                "last_error": self.last_error,
            }
