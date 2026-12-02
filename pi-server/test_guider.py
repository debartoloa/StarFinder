#!/usr/bin/env python3
"""
StarFinder v0.2.0 - Autoguider, Meade LX200 UART & Watchdog Test Suite

Usage:
    python pi-server/test_guider.py
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import GuiderConfig, UARTConfig
from guider import Autoguider, GuideState


def _tx_cmds(guider: Autoguider) -> list[str]:
    return [cmd for _, cmd in guider.uart.tx_history]


async def test_fsm_and_lx200_pulses() -> None:
    g = Autoguider(
        guider_config=GuiderConfig(
            deadband_arcsec=5.0,
            gain_ra=10.0,
            gain_dec=10.0,
            min_pulse_ms=30,
            max_pulse_ms=250,
            min_correction_interval_ms=200,
            max_missed_frames=3,
        ),
        uart_config=UARTConfig(port="mock", baudrate=9600, poll_interval_ms=50),
        force_mock_uart=True,
    )
    g.start(asyncio.get_running_loop())
    try:
        assert g.state == GuideState.IDLE

        # 1. Start guiding -> emits :RG#
        await g.start_guiding(target_ra=83.822, target_dec=-5.391)
        assert g.state == GuideState.GUIDING
        assert ":RG#" in _tx_cmds(g), f"Missing :RG# in {_tx_cmds(g)}"

        # 2. Deadband filtering: 2 arcsec error (< 5 arcsec) -> no :M*# pulses
        g.uart.tx_history.clear()
        await g.on_telemetry({"solved": True, "ra": 83.822 - (2.0 / 3600.0), "dec": -5.391})
        await asyncio.sleep(0.05)
        assert not any(c.startswith(":M") for c in _tx_cmds(g)), f"Deadband failed: {_tx_cmds(g)}"

        # 3. Error above deadband: +10 arcsec RA & +10 arcsec Dec -> :Me#/:Qe# and :Mn#/:Qn#
        g.uart.tx_history.clear()
        await g.on_telemetry(
            {"solved": True, "ra": 83.822 - (10.0 / 3600.0), "dec": -5.391 - (10.0 / 3600.0)}
        )
        await asyncio.sleep(0.22)
        cmds = _tx_cmds(g)
        assert ":Me#" in cmds and ":Qe#" in cmds, f"Expected :Me#/:Qe# in {cmds}"
        assert ":Mn#" in cmds and ":Qn#" in cmds, f"Expected :Mn#/:Qn# in {cmds}"

        # 4. Cooldown check: immediate second telemetry within 200ms should not fire another pulse
        g.uart.tx_history.clear()
        await g.on_telemetry(
            {"solved": True, "ra": 83.822 + (12.0 / 3600.0), "dec": -5.391 + (12.0 / 3600.0)}
        )
        await asyncio.sleep(0.05)
        assert not any(c.startswith(":M") for c in _tx_cmds(g)), f"Cooldown failed: {_tx_cmds(g)}"

        # 5. Pause -> Resume -> Stop FSM transitions
        await g.pause_guiding("test pause")
        assert g.state == GuideState.PAUSED
        assert _tx_cmds(g)[-1] == ":Q#"

        await g.resume_guiding()
        assert g.state == GuideState.GUIDING

        await g.stop_guiding("test stop")
        assert g.state == GuideState.IDLE
        assert g.lock_ra is None and g.lock_dec is None
    finally:
        await g.shutdown()
    print("TEST_FSM_AND_LX200_PULSES: PASS")


async def test_watchdog_and_safety_stop() -> None:
    g = Autoguider(
        guider_config=GuiderConfig(
            deadband_arcsec=5.0,
            max_pulse_ms=150,
            max_missed_frames=3,
        ),
        uart_config=UARTConfig(port="mock", baudrate=9600, poll_interval_ms=40),
        force_mock_uart=True,
    )
    g.start(asyncio.get_running_loop())
    try:
        # 1. Pulse clamping to max_pulse_ms (150ms)
        t0 = time.monotonic()
        res = await g.execute_pulse("w", 5000)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        assert res["duration_ms"] == 150, res
        assert elapsed_ms < 400.0, f"Watchdog failed to clamp pulse ({elapsed_ms:.1f}ms)"
        assert ":Mw#" in _tx_cmds(g) and ":Qw#" in _tx_cmds(g)

        # 2. Mid-pulse emergency stop -> finally MUST emit :Qs# and :Q#
        g.uart.tx_history.clear()
        await g.start_guiding(target_ra=100.0, target_dec=20.0)
        pulse_task = asyncio.create_task(g.execute_pulse("s", 150))
        await asyncio.sleep(0.03)
        await g.emergency_stop("mid-pulse abort", target_state=GuideState.PAUSED)
        await asyncio.gather(pulse_task, return_exceptions=True)
        cmds = _tx_cmds(g)
        assert ":Ms#" in cmds and ":Qs#" in cmds and ":Q#" in cmds, f"Abort stop missing: {cmds}"
        assert g.state == GuideState.PAUSED

        # 3. Safety Stop after 3 consecutive unsolved frames
        await g.resume_guiding()
        g.uart.tx_history.clear()
        for _ in range(3):
            await g.on_telemetry({"solved": False, "ra": None, "dec": None})
        assert g.state == GuideState.PAUSED, f"Expected PAUSED after missed frames, got {g.state}"
        assert "Safety stop" in (g.stop_reason or ""), g.stop_reason
        assert ":Q#" in _tx_cmds(g)
    finally:
        await g.shutdown()
    print("TEST_WATCHDOG_AND_SAFETY_STOP: PASS")


async def test_inbound_lx200_commands() -> None:
    g = Autoguider(
        uart_config=UARTConfig(port="mock", baudrate=9600, poll_interval_ms=30),
        force_mock_uart=True,
    )
    g.start(asyncio.get_running_loop())
    try:
        await g.start_guiding(target_ra=83.822, target_dec=-5.391)
        g.uart.tx_history.clear()

        # Query :GVP# and :DPGSTAT#
        g.uart.inject_mock_rx(":GVP#")
        g.uart.inject_mock_rx(":DPGSTAT#")
        await asyncio.sleep(0.15)
        cmds = _tx_cmds(g)
        assert "StarFinder#" in cmds, f"Missing StarFinder# reply in {cmds}"
        assert any(c.startswith("GUIDING,RA=") and c.endswith("#") for c in cmds), cmds

        # External :Q# must immediately stop guiding
        g.uart.inject_mock_rx(":Q#")
        await asyncio.sleep(0.15)
        assert g.state == GuideState.PAUSED, f"External :Q# did not pause guider: {g.state}"
    finally:
        await g.shutdown()
    print("TEST_INBOUND_LX200_COMMANDS: PASS")


async def test_ws_server_e2e() -> None:
    proc = subprocess.Popen(
        [
            sys.executable,
            str(Path(__file__).resolve().parent / "ws_server.py"),
            "--simulate",
            "--port",
            "18085",
            "--host",
            "127.0.0.1",
            "--uart-port",
            "mock",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        await asyncio.sleep(1.5)
        async with aiohttp.ClientSession() as session:
            # HTTP GET /api/guide/status
            async with session.get("http://127.0.0.1:18085/api/guide/status") as r:
                assert r.status == 200
                st = await r.json()
                assert st["type"] == "GUIDE_STATUS"
                assert st["state"] == "IDLE"
                assert st["uart"]["mock"] is True

            # HTTP POST /api/guide/command -> GUIDE_CONFIG
            async with session.post(
                "http://127.0.0.1:18085/api/guide/command",
                json={"type": "GUIDE_CONFIG", "deadband": 7.5, "max_pulse_ms": 800},
            ) as r:
                assert r.status == 200
                body = await r.json()
                assert body["ok"] is True
                assert body["guide"]["config"]["deadband_arcsec"] == 7.5
                assert body["guide"]["config"]["max_pulse_ms"] == 800

            # WebSocket GUIDE_START -> GUIDE_PULSE -> GUIDE_STOP
            async with session.ws_connect("http://127.0.0.1:18085/ws") as ws:
                # Wait until at least one solved TELEMETRY arrives so last_solved_ra is populated
                for _ in range(10):
                    msg = await ws.receive_json(timeout=5.0)
                    if msg.get("type") == "TELEMETRY" and msg.get("solved"):
                        break

                await ws.send_json({"type": "GUIDE_START"})
                ack = None
                for _ in range(10):
                    msg = await ws.receive_json(timeout=5.0)
                    if msg.get("type") == "ACK" and msg.get("for") == "GUIDE_START":
                        ack = msg
                        break
                assert ack is not None and ack["guide"]["state"] == "GUIDING"

                await ws.send_json({"type": "GUIDE_PULSE", "direction": "e", "duration_ms": 60})
                ack_p = None
                for _ in range(10):
                    msg = await ws.receive_json(timeout=5.0)
                    if msg.get("type") == "ACK" and msg.get("for") == "GUIDE_PULSE":
                        ack_p = msg
                        break
                assert ack_p is not None and ack_p["guide"]["last_pulse"]["direction"] == "e"

                await ws.send_json({"type": "GUIDE_STOP"})
                ack_s = None
                for _ in range(10):
                    msg = await ws.receive_json(timeout=5.0)
                    if msg.get("type") == "ACK" and msg.get("for") == "GUIDE_STOP":
                        ack_s = msg
                        break
                assert ack_s is not None and ack_s["guide"]["state"] == "IDLE"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
    print("TEST_WS_SERVER_E2E: PASS")


async def main() -> int:
    await test_fsm_and_lx200_pulses()
    await test_watchdog_and_safety_stop()
    await test_inbound_lx200_commands()
    await test_ws_server_e2e()
    print("\n[OK] All StarFinder v0.2.0 Autoguider & Meade LX200 tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
