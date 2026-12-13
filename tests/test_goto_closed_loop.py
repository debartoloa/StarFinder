#!/usr/bin/env python3
"""
StarFinder CLI Test — StarDrive Closed-Loop GoTo (Mock NDJSON & WS E2E).

Verifica:
1. Handshake NDJSON `ping` -> `hello` e transizione FSM `DISCONNECTED -> IDLE`.
2. Lettura e modifica a caldo configurazione denti pulegge (`get_config` / `config`).
3. Sequenza completa ad anello chiuso con wrap-around 360° sull'Azimut:
   `slew` -> `progress` -> `arrived` -> `SETTLING` -> `VERIFYING` -> `nudge` -> `TRACKING` (`track`).
4. Gestione esplicita errori: fallimento Plate Solver e superamento dei 3 tentativi `nudge`.
5. Stop di emergenza (`emergency_stop`) durante uno slew attivo (`{"cmd": "stop", "emergency": true}`).
6. Verifica trasporto `WifiMotorTransport` stub e `UsbSerialTransport` discovery/DTR-RTS safety.
7. Test end-to-end WebSocket con `ws_server.py --simulate` (`MOTOR_STATUS`, `goto_start`, `goto_stop`).
"""

from __future__ import annotations

import _venv_bootstrap  # noqa: F401
import asyncio
import math
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiohttp

REPO_ROOT = Path(__file__).resolve().parent.parent
PI_SERVER_DIR = REPO_ROOT / "pi-server"
if str(PI_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(PI_SERVER_DIR))

from imu_mpu6050 import altaz_to_radec, radec_to_altaz  # noqa: E402
from motor_controller import (  # noqa: E402
    GoToState,
    MotorController,
    compute_altaz_tracking_rates,
    wrap_delta_az,
)
from motor_transport import (  # noqa: E402
    MotorTransport,
    SimulatedMotorTransport,
    UsbSerialTransport,
    WifiMotorTransport,
)


class MockNDJSONTransport(MotorTransport):
    """Deterministic in-memory mock NDJSON transport for unit testing MotorController."""

    def __init__(self, auto_reply_moves: bool = True, move_delay_s: float = 0.02) -> None:
        super().__init__()
        self.auto_reply_moves = auto_reply_moves
        self.move_delay_s = move_delay_s
        self.sent: List[Dict[str, Any]] = []
        self.config: Dict[str, Any] = dict(MotorController.DEFAULT_CONFIG)
        self.on_move_rel = None  # optional hook(d_az, d_alt, mode)

    @property
    def transport_name(self) -> str:
        return "mock_ndjson"

    @property
    def port(self) -> Optional[str]:
        return "mock://ndjson"

    async def connect(self) -> bool:
        self._loop = asyncio.get_running_loop()
        self._connected = True
        return True

    async def disconnect(self) -> None:
        self._connected = False

    async def send_json(self, payload: Dict[str, Any]) -> bool:
        if not self._connected:
            return False
        self.sent.append(dict(payload))
        cmd = payload.get("cmd")
        if cmd == "ping":
            self._loop.call_soon(
                self._dispatch_event,
                {"id": payload.get("id"), "ok": True, "evt": "hello", "fw": "StarDrive-Mock v0.1.0", "protocol": 1, "enabled": True},
            )
        elif cmd == "get_config":
            self._loop.call_soon(self._dispatch_event, {"id": payload.get("id"), "evt": "config", "ok": True, **self.config})
        elif cmd in ("config", "set_config"):
            for k in list(self.config.keys()):
                if k in payload:
                    self.config[k] = payload[k]
            if "invert_az" in payload:
                self.config["invert_az"] = bool(payload["invert_az"])
                self.config["inv_az"] = self.config["invert_az"]
            if "invert_alt" in payload:
                self.config["invert_alt"] = bool(payload["invert_alt"])
                self.config["inv_alt"] = self.config["invert_alt"]
            self._loop.call_soon(self._dispatch_event, {"id": payload.get("id"), "evt": "config", "ok": True, **self.config})
        elif cmd == "enable":
            self._loop.call_soon(
                self._dispatch_event,
                {"evt": "enabled", "enabled": bool(payload.get("enabled", True))},
            )
        elif cmd == "stop":
            self._loop.call_soon(
                self._dispatch_event,
                {"evt": "stopped", "emergency": bool(payload.get("emergency", False))},
            )
        elif cmd == "track":
            self._loop.call_soon(
                self._dispatch_event,
                {
                    "evt": "track",
                    "enabled": bool(payload.get("enabled", False)),
                    "rate_az_arcsec": float(payload.get("rate_az_arcsec", 0.0)),
                    "rate_alt_arcsec": float(payload.get("rate_alt_arcsec", 0.0)),
                },
            )
        elif cmd == "move_rel":
            if self.on_move_rel is not None:
                self.on_move_rel(float(payload["d_az"]), float(payload["d_alt"]), str(payload["mode"]))
            if self.auto_reply_moves:
                asyncio.create_task(self._finish_move(payload))
        return True

    async def _finish_move(self, payload: Dict[str, Any]) -> None:
        await asyncio.sleep(self.move_delay_s / 2.0)
        self._dispatch_event(
            {
                "evt": "progress",
                "mode": payload["mode"],
                "rem_az": round(float(payload["d_az"]) * 0.5, 4),
                "rem_alt": round(float(payload["d_alt"]) * 0.5, 4),
            }
        )
        await asyncio.sleep(self.move_delay_s / 2.0)
        self._dispatch_event(
            {
                "evt": "arrived",
                "mode": payload["mode"],
                "moved_az": float(payload["d_az"]),
                "moved_alt": float(payload["d_alt"]),
            }
        )


async def test_handshake_and_config() -> None:
    transport = MockNDJSONTransport()
    ctrl = MotorController(transport=transport)
    assert ctrl.state == GoToState.DISCONNECTED

    ok = await ctrl.start()
    assert ok is True
    assert ctrl.state == GoToState.IDLE
    assert ctrl.firmware_version == "StarDrive-Mock v0.1.0"
    assert any(c.get("cmd") == "ping" and isinstance(c.get("id"), int) for c in transport.sent)

    # Update NVS + pulley config using set_config
    updated = await ctrl.set_config(
        {
            "steps_per_deg_az": 142.22,
            "steps_per_deg_alt": 124.44,
            "teeth_wheel_az": 320,
            "teeth_motor_az": 16,
            "teeth_wheel_alt": 280,
            "teeth_motor_alt": 20,
            "microsteps": 16,
            "max_speed_deg_s": 5.5,
            "accel_deg_s2": 10.0,
            "invert_az": True,
            "invert_alt": False,
        }
    )
    assert any(c.get("cmd") == "set_config" and isinstance(c.get("id"), int) for c in transport.sent)
    assert updated["steps_per_deg_az"] == 142.22
    assert updated["steps_per_deg_alt"] == 124.44
    assert updated["teeth_wheel_az"] == 320
    assert updated["teeth_motor_az"] == 16
    assert updated["teeth_wheel_alt"] == 280
    assert updated["invert_az"] is True
    assert updated["inv_az"] is True

    readback = await ctrl.get_config()
    assert readback["teeth_wheel_az"] == 320
    assert readback["steps_per_deg_az"] == 142.22
    assert readback["max_speed_deg_s"] == 5.5

    # Unlock motors (enable: false)
    await ctrl.set_motors_enabled(False)
    assert ctrl.motors_enabled is False
    assert any(c.get("cmd") == "enable" and c.get("enabled") is False for c in transport.sent)

    await ctrl.shutdown()
    print("[OK] 1. Handshake ping/hello, configurazione denti pulegge e enable/disable verificati.")


async def test_closed_loop_slew_nudge_track_with_wraparound() -> None:
    lat, lon = 45.4642, 9.1900
    now = datetime.now(timezone.utc)

    # Start at Az=355.0°, Alt=40.0°, target at Az=5.0°, Alt=46.0° -> shortest dAz MUST be +10.0° (not -350°)
    scope_state = {"az": 355.0, "alt": 40.0}
    target_ra, target_dec = altaz_to_radec(46.0, 5.0, lat, lon, now)

    transport = MockNDJSONTransport(auto_reply_moves=True, move_delay_s=0.03)
    observed_states: List[str] = []
    solver_suspended_during_slew = False

    def on_move(d_az: float, d_alt: float, mode: str) -> None:
        # Inject 4% mechanical gear error on initial slew so closed-loop MUST nudge
        factor = 0.96 if mode == "slew" else 1.0
        scope_state["az"] = (scope_state["az"] + d_az * factor) % 360.0
        scope_state["alt"] = max(-89.0, min(89.0, scope_state["alt"] + d_alt * factor))

    transport.on_move_rel = on_move

    def get_pos() -> Dict[str, Any]:
        ra, dec = altaz_to_radec(scope_state["alt"], scope_state["az"], lat, lon, datetime.now(timezone.utc))
        return {"solved": True, "ra": ra, "dec": dec, "alt": scope_state["alt"], "az": scope_state["az"]}

    async def force_solve(_timeout_s: float) -> Dict[str, Any]:
        return get_pos()

    def on_status(status: Dict[str, Any]) -> None:
        nonlocal solver_suspended_during_slew
        observed_states.append(status["state"])
        if status["state"] in ("SLEWING", "SETTLING", "NUDGING") and status["solver_suspended"]:
            solver_suspended_during_slew = True

    ctrl = MotorController(
        transport=transport,
        get_current_position=get_pos,
        force_plate_solve=force_solve,
        get_observer_location=lambda: {"lat": lat, "lon": lon},
        on_status_change=on_status,
        target_tolerance_deg=0.08,
        max_nudge_attempts=3,
        settle_time_s=0.02,
        tracking_update_s=0.15,
    )
    await ctrl.start()
    await ctrl.start_goto(target_ra=target_ra, target_dec=target_dec, target_name="Test WrapTarget")

    # Wait until TRACKING
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and ctrl.state != GoToState.TRACKING:
        await asyncio.sleep(0.02)

    assert ctrl.state == GoToState.TRACKING, f"Atteso TRACKING, ottenuto {ctrl.state} (err={ctrl.last_error})"
    assert solver_suspended_during_slew, "Plate solver doveva essere sospeso durante SLEWING/SETTLING/NUDGING"

    # Verify wrap-around slew command (~+10°, not -350°)
    slew_cmds = [c for c in transport.sent if c.get("cmd") == "move_rel" and c.get("mode") == "slew"]
    nudge_cmds = [c for c in transport.sent if c.get("cmd") == "move_rel" and c.get("mode") == "nudge"]
    assert len(slew_cmds) == 1, slew_cmds
    assert 8.0 < slew_cmds[0]["d_az"] < 12.0, f"Wrap-around Az errato: {slew_cmds[0]}"
    assert len(nudge_cmds) >= 1, "Attesa almeno 1 micro-correzione (nudge)"

    # Wait for at least 2 tracking updates
    await asyncio.sleep(0.25)
    track_cmds = [
        c for c in transport.sent
        if c.get("cmd") == "track" and (c.get("enable") is True or c.get("enabled") is True)
    ]
    assert len(track_cmds) >= 2, f"Attesi >= 2 aggiornamenti tracking, trovati {len(track_cmds)}"
    assert "rate_az_arcsec" in track_cmds[0] and "rate_alt_arcsec" in track_cmds[0]

    for required in ("SLEWING", "SETTLING", "VERIFYING", "NUDGING", "TRACKING"):
        assert required in observed_states, f"Stato {required} mancante in {observed_states}"

    await ctrl.shutdown()
    print(
        f"[OK] 2. Sequenza chiusa slew (dAz={slew_cmds[0]['d_az']:+.2f}°) -> arrived -> "
        f"nudge ({len(nudge_cmds)}x) -> tracking ({len(track_cmds)} update) verificata."
    )


async def test_solver_failure_and_max_nudges_error() -> None:
    lat, lon = 45.4642, 9.1900
    now = datetime.now(timezone.utc)
    start_ra, start_dec = altaz_to_radec(40.0, 180.0, lat, lon, now)
    target_ra, target_dec = altaz_to_radec(50.0, 190.0, lat, lon, now)

    # Case A: Plate Solver fails during optical verification
    t_fail = MockNDJSONTransport(auto_reply_moves=True, move_delay_s=0.01)

    async def failing_solve(_timeout_s: float) -> Dict[str, Any]:
        return {"solved": False, "error": "Cielo coperto (0 stelle)"}

    ctrl_a = MotorController(
        transport=t_fail,
        get_current_position=lambda: {"solved": True, "ra": start_ra, "dec": start_dec},
        force_plate_solve=failing_solve,
        get_observer_location=lambda: {"lat": lat, "lon": lon},
        settle_time_s=0.01,
    )
    await ctrl_a.start()
    await ctrl_a.start_goto(target_ra=target_ra, target_dec=target_dec, target_name="CloudTest")
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and ctrl_a.state != GoToState.ERROR:
        await asyncio.sleep(0.02)
    assert ctrl_a.state == GoToState.ERROR, f"Atteso ERROR su solver fallito, ottenuto {ctrl_a.state}"
    assert ctrl_a.last_error and "Cielo coperto" in ctrl_a.last_error
    await ctrl_a.shutdown()

    # Case B: Residual error stays > 0.08° even after 3 nudges (stalled mount)
    t_stall = MockNDJSONTransport(auto_reply_moves=True, move_delay_s=0.01)

    async def stalled_solve(_timeout_s: float) -> Dict[str, Any]:
        # Always 1.5° off target
        ra_off, dec_off = altaz_to_radec(48.5, 189.0, lat, lon, datetime.now(timezone.utc))
        return {"solved": True, "ra": ra_off, "dec": dec_off}

    ctrl_b = MotorController(
        transport=t_stall,
        get_current_position=lambda: {"solved": True, "ra": start_ra, "dec": start_dec},
        force_plate_solve=stalled_solve,
        get_observer_location=lambda: {"lat": lat, "lon": lon},
        target_tolerance_deg=0.08,
        max_nudge_attempts=3,
        settle_time_s=0.01,
    )
    await ctrl_b.start()
    await ctrl_b.start_goto(target_ra=target_ra, target_dec=target_dec, target_name="StallTest")
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and ctrl_b.state != GoToState.ERROR:
        await asyncio.sleep(0.02)
    assert ctrl_b.state == GoToState.ERROR
    nudge_count = len([c for c in t_stall.sent if c.get("cmd") == "move_rel" and c.get("mode") == "nudge"])
    assert nudge_count == 3, f"Attesi esattamente 3 nudge prima di ERROR, ottenuti {nudge_count}"
    assert ctrl_b.last_error and "3 micro-correzioni" in ctrl_b.last_error
    await ctrl_b.shutdown()
    print("[OK] 3. Gestione errori (Plate Solver fallito e max 3 micro-correzioni) verificata.")


async def test_emergency_stop() -> None:
    lat, lon = 45.4642, 9.1900
    now = datetime.now(timezone.utc)
    start_ra, start_dec = altaz_to_radec(35.0, 140.0, lat, lon, now)
    target_ra, target_dec = altaz_to_radec(65.0, 210.0, lat, lon, now)

    # Do NOT auto-reply arrived so slew stays active until emergency stop
    transport = MockNDJSONTransport(auto_reply_moves=False)
    ctrl = MotorController(
        transport=transport,
        get_current_position=lambda: {"solved": True, "ra": start_ra, "dec": start_dec},
        get_observer_location=lambda: {"lat": lat, "lon": lon},
    )
    await ctrl.start()
    await ctrl.start_goto(target_ra=target_ra, target_dec=target_dec, target_name="AbortTarget")

    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and ctrl.state != GoToState.SLEWING:
        await asyncio.sleep(0.01)
    assert ctrl.state == GoToState.SLEWING

    status = await ctrl.emergency_stop("Stop test emergenza")
    assert status["state"] == "IDLE"
    assert any(c.get("cmd") == "stop" and c.get("emergency") is True for c in transport.sent)
    await ctrl.shutdown()
    print("[OK] 4. Stop di emergenza (`cmd: stop, emergency: true`) verificato.")


async def test_alignment_safety_lock_and_diagonal_joystick() -> None:
    lat, lon = 45.4642, 9.1900
    now = datetime.now(timezone.utc)
    start_ra, start_dec = altaz_to_radec(40.0, 180.0, lat, lon, now)
    target_ra, target_dec = altaz_to_radec(50.0, 190.0, lat, lon, now)

    transport = MockNDJSONTransport(auto_reply_moves=True, move_delay_s=0.02)
    aligned_flag = {"value": False}

    ctrl = MotorController(
        transport=transport,
        get_current_position=lambda: {"solved": aligned_flag["value"], "ra": start_ra, "dec": start_dec},
        force_plate_solve=None,
        get_observer_location=lambda: {"lat": lat, "lon": lon},
        is_aligned=lambda: aligned_flag["value"],
    )
    await ctrl.start()
    assert ctrl.aligned is False

    # 1. DRIVE TO MUST be rejected when aligned == False (no move_rel sent!)
    blocked = False
    try:
        await ctrl.start_goto(target_ra=target_ra, target_dec=target_dec, target_name="BlockedTarget")
    except RuntimeError as exc:
        assert "non allineato" in str(exc).lower(), str(exc)
        blocked = True
    assert blocked, "start_goto doveva essere bloccato con aligned == False!"
    assert not any(c.get("cmd") == "move_rel" for c in transport.sent), "Nessun move_rel doveva partire!"

    # 2. Diagonal manual joystick move MUST work even when aligned == False
    #    and emit ONE single move_rel with both d_az and d_alt + speed_deg_s populated
    await ctrl.manual_move_rel(d_az=-1.0, d_alt=1.0, mode="nudge", speed_deg_s=2.0)
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and ctrl.state != GoToState.IDLE:
        await asyncio.sleep(0.01)
    assert ctrl.state == GoToState.IDLE, f"Atteso IDLE dopo joystick diagonale, ottenuto {ctrl.state}"
    diag_cmds = [c for c in transport.sent if c.get("cmd") == "move_rel"]
    assert len(diag_cmds) == 1, f"Atteso esattamente 1 comando move_rel diagonale, trovati: {diag_cmds}"
    assert diag_cmds[0]["d_az"] == -1.0 and diag_cmds[0]["d_alt"] == 1.0, diag_cmds[0]
    assert diag_cmds[0].get("speed_deg_s") == 2.0, diag_cmds[0]

    # 3. Once aligned == True, DRIVE TO is permitted
    aligned_flag["value"] = True
    assert ctrl.aligned is True
    transport.auto_reply_moves = False
    status = await ctrl.start_goto(target_ra=target_ra, target_dec=target_dec, target_name="AllowedTarget")
    assert status["aligned"] is True
    deadline2 = time.monotonic() + 1.0
    while time.monotonic() < deadline2 and ctrl.state != GoToState.SLEWING:
        await asyncio.sleep(0.01)
    assert ctrl.state == GoToState.SLEWING, f"Atteso SLEWING con aligned == True, ottenuto {ctrl.state}"

    await ctrl.emergency_stop("Cleanup")
    await ctrl.shutdown()
    print("[OK] 4b. Blocco sicurezza DRIVE TO (aligned=False/True) e joystick diagonale simultaneo verificati.")


async def test_transports_and_math() -> None:
    assert abs(wrap_delta_az(359.0, 1.0) - 2.0) < 1e-6
    assert abs(wrap_delta_az(1.0, 359.0) + 2.0) < 1e-6

    r_az, r_alt = compute_altaz_tracking_rates(83.822, -5.391, 45.46, 9.19)
    assert math.isfinite(r_az) and math.isfinite(r_alt)

    wifi = WifiMotorTransport()
    assert wifi.transport_name == "wifi_ws"
    assert await wifi.connect() is False
    assert wifi.last_error is not None

    # Ensure GPIO UART is never picked up as StarDrive USB port
    ports = UsbSerialTransport.discover_ports()
    for p in ports:
        assert not p.startswith("/dev/ttyAMA") and not p.startswith("/dev/serial")

    print("[OK] 5. Matematica wrap-around/tracking, stub Wi-Fi e discovery USB verificati.")


async def test_ws_server_simulate_e2e() -> None:
    host = "127.0.0.1"
    port = 18096
    proc = subprocess.Popen(
        [
            sys.executable,
            str(PI_SERVER_DIR / "ws_server.py"),
            "--simulate",
            "--host",
            host,
            "--port",
            str(port),
            "--ssl-port",
            "0",
            "--interval",
            "0.4",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        import urllib.request

        ready = False
        for _ in range(40):
            try:
                with urllib.request.urlopen(f"http://{host}:{port}/api/status", timeout=1) as r:
                    if r.status == 200:
                        ready = True
                        break
            except Exception:
                await asyncio.sleep(0.25)
        assert ready, "ws_server --simulate non pronto entro 10s"

        ws_url = f"ws://{host}:{port}/ws"
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(ws_url, timeout=5.0) as ws:
                # Point simulated sky above horizon (Alt=45°, Az=180°) and disable random drift
                lat, lon = 39.81, 16.20
                start_ra, start_dec = altaz_to_radec(45.0, 180.0, lat, lon)
                await ws.send_json({"type": "SIM_DRIFT", "enabled": False})
                await ws.send_json({"type": "SIM_SLEW", "ra": start_ra, "dec": start_dec, "roll": 0.0})

                motor_ready = False
                solved_pos = None
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline and not (motor_ready and solved_pos):
                    msg = await ws.receive_json(timeout=max(0.2, deadline - time.monotonic()))
                    if msg.get("type") == "MOTOR_STATUS" and msg.get("connected") and msg.get("state") == "IDLE":
                        motor_ready = True
                    elif msg.get("type") == "TELEMETRY" and msg.get("solved"):
                        solved_pos = msg

                assert motor_ready, "MOTOR_STATUS IDLE non ricevuto dal server simulato"
                assert solved_pos is not None, "TELEMETRY solved non ricevuta dal server simulato"

                # Pick a target +4° Az, +3° Alt away from current simulated position
                alt0, az0 = radec_to_altaz(float(solved_pos["ra"]), float(solved_pos["dec"]), lat, lon)
                tgt_alt = max(15.0, min(75.0, alt0 + 3.0))
                tgt_az = (az0 + 4.0) % 360.0
                tgt_ra, tgt_dec = altaz_to_radec(tgt_alt, tgt_az, lat, lon)

                await ws.send_json(
                    {
                        "type": "goto_start",
                        "ra": tgt_ra,
                        "dec": tgt_dec,
                        "name": "E2E Sim Target",
                    }
                )

                reached_tracking = False
                saw_slew = False
                deadline2 = time.monotonic() + 12.0
                while time.monotonic() < deadline2 and not reached_tracking:
                    msg = await ws.receive_json(timeout=max(0.2, deadline2 - time.monotonic()))
                    if msg.get("type") == "MOTOR_STATUS":
                        if msg.get("state") == "SLEWING":
                            saw_slew = True
                        elif msg.get("state") == "TRACKING":
                            reached_tracking = True
                        elif msg.get("state") == "ERROR":
                            raise AssertionError(f"E2E GoTo terminato in ERROR: {msg.get('last_error')}")

                assert saw_slew, "Stato SLEWING non osservato via WebSocket"
                assert reached_tracking, "Stato TRACKING non raggiunto via WebSocket"

                # Test REST /api/stardrive/* endpoints
                async with session.get(f"http://{host}:{port}/api/stardrive/status") as r:
                    assert r.status == 200
                    st_data = await r.json()
                    assert st_data["connected"] is True and "available_ports" in st_data["transport"]

                async with session.post(f"http://{host}:{port}/api/stardrive/config", json={"steps_per_deg_az": 100.5, "invert_az": True}) as r:
                    assert r.status == 200
                    cfg_data = await r.json()
                    assert cfg_data["ok"] is True and cfg_data["config"]["steps_per_deg_az"] == 100.5

                async with session.post(f"http://{host}:{port}/api/stardrive/nudge", json={"d_az": -0.5, "d_alt": 0.5, "speed_deg_s": 2.0}) as r:
                    assert r.status == 200
                    nudge_data = await r.json()
                    assert nudge_data["ok"] is True

                async with session.post(f"http://{host}:{port}/api/stardrive/stop", json={"reason": "REST test"}) as r:
                    assert r.status == 200
                    stop_data = await r.json()
                    assert stop_data["ok"] is True and stop_data["motor"]["state"] == "IDLE"

                # Test diagonal joystick move over WebSocket
                await ws.send_json({"type": "motor_move_rel", "d_az": -0.5, "d_alt": 0.5, "speed_deg_s": 1.5, "mode": "nudge"})
                joy_ack = False
                deadline_joy = time.monotonic() + 4.0
                while time.monotonic() < deadline_joy and not joy_ack:
                    msg = await ws.receive_json(timeout=max(0.2, deadline_joy - time.monotonic()))
                    if msg.get("type") == "ACK" and msg.get("for") == "MOTOR_MOVE_REL":
                        joy_ack = True
                assert joy_ack, "ACK MOTOR_MOVE_REL diagonale non ricevuto"

                # Stop via goto_stop
                await ws.send_json({"type": "goto_stop"})
                stopped = False
                deadline3 = time.monotonic() + 3.0
                while time.monotonic() < deadline3 and not stopped:
                    msg = await ws.receive_json(timeout=max(0.2, deadline3 - time.monotonic()))
                    if msg.get("type") == "ACK" and msg.get("for") == "GOTO_STOP":
                        assert msg["motor"]["state"] == "IDLE"
                        stopped = True
                assert stopped, "ACK GOTO_STOP non ricevuto"
                print("[OK] 6. Test E2E WebSocket (`ws_server.py --simulate` -> goto_start -> TRACKING -> goto_stop) superato.")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


async def run_all() -> None:
    await test_handshake_and_config()
    await test_closed_loop_slew_nudge_track_with_wraparound()
    await test_solver_failure_and_max_nudges_error()
    await test_emergency_stop()
    await test_alignment_safety_lock_and_diagonal_joystick()
    await test_transports_and_math()
    await test_ws_server_simulate_e2e()


def main() -> int:
    print("=== StarFinder CLI Test: StarDrive Closed-Loop GoTo ===")
    try:
        asyncio.run(run_all())
        print("[OK] Tutti i test StarDrive Closed-Loop GoTo superati senza errori.")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
