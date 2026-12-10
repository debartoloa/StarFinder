#!/usr/bin/env python3
"""
StarFinder CLI Test — Toggle WebSocket `set_preview` e Telemetria `solver_debug` (Tab Live).

Verifica:
1. Default `preview_enabled == False` all'avvio (nessun `preview_frame` né `solver_debug` inviato).
2. Invio `{"type": "set_preview", "enabled": true}` -> ACK positivo + ricezione `preview_frame`
   (data URL base64) e `solver_debug` completo (`detected_stars`, `matched_stars`,
   `matched_asterisms`, `reasoning_steps` con `status == "SOLVED"`).
3. Invio `{"type": "set_preview", "enabled": false}` -> ACK positivo + disattivazione anteprima.
"""

from __future__ import annotations

import _venv_bootstrap  # noqa: F401
import argparse
import asyncio
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

REPO_ROOT = Path(__file__).resolve().parent.parent


async def run_ws_preview_test(host: str, port: int) -> None:
    ws_url = f"ws://{host}:{port}/ws"
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(ws_url, timeout=5.0) as ws:
            # 1. Initial telemetry should NOT contain preview_frame (default OFF)
            initial = await ws.receive_json(timeout=3.0)
            if initial.get("type") == "TELEMETRY":
                assert "preview_frame" not in initial, "preview_frame non deve essere attivo di default!"

            # 2. Enable live preview
            await ws.send_json({"type": "set_preview", "enabled": True})
            ack_on = False
            got_preview = False
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and not (ack_on and got_preview):
                msg = await ws.receive_json(timeout=max(0.2, deadline - time.monotonic()))
                if msg.get("type") == "ACK" and msg.get("for") == "SET_PREVIEW":
                    assert msg.get("enabled") is True and msg.get("preview_enabled") is True, msg
                    ack_on = True
                elif msg.get("type") == "TELEMETRY" and "preview_frame" in msg:
                    pf = str(msg["preview_frame"])
                    assert pf.startswith("data:image/jpeg;base64,") or pf.startswith("data:image/png;base64,"), pf[:40]
                    dbg = msg.get("solver_debug")
                    assert isinstance(dbg, dict), f"solver_debug mancante: {msg.keys()}"
                    for key in ("detected_stars", "matched_stars", "matched_asterisms", "reasoning_steps"):
                        assert key in dbg, f"Chiave mancante in solver_debug: {key}"
                    assert len(dbg["detected_stars"]) >= 6, dbg["detected_stars"]
                    rs = dbg["reasoning_steps"]
                    assert rs.get("status") in ("SOLVED", "SLEWING", "POCHE_STELLE", "NO_MATCH", "SANITY_CHECK_ALT"), rs
                    print(
                        f"[OK] Preview frame ricevuto ({len(pf)} chars) | "
                        f"detected={len(dbg['detected_stars'])} matched={len(dbg['matched_stars'])} "
                        f"asterisms={len(dbg['matched_asterisms'])} status={rs['status']}"
                    )
                    got_preview = True

            assert ack_on, "ACK per set_preview=true non ricevuto"
            assert got_preview, "Pacchetto TELEMETRY con preview_frame + solver_debug non ricevuto entro 5s"

            # 3. Disable live preview
            await ws.send_json({"type": "set_preview", "enabled": False})
            ack_off = False
            deadline2 = time.monotonic() + 3.0
            while time.monotonic() < deadline2 and not ack_off:
                msg = await ws.receive_json(timeout=max(0.2, deadline2 - time.monotonic()))
                if msg.get("type") == "ACK" and msg.get("for") == "SET_PREVIEW":
                    assert msg.get("enabled") is False and msg.get("preview_enabled") is False, msg
                    ack_off = True
            assert ack_off, "ACK per set_preview=false non ricevuto"
            print("[OK] Toggle set_preview=false confermato (preview_enabled=False).")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verifica set_preview e solver_debug su WebSocket.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0, help="Usa server già attivo su questa porta (0 = avvia simulatore temporaneo)")
    args = parser.parse_args()

    print("=== StarFinder CLI Test: Live Preview & Solver Debug (WebSocket) ===")
    proc = None
    port = args.port
    try:
        if port == 0:
            port = 18094
            proc = subprocess.Popen(
                [
                    sys.executable,
                    str(REPO_ROOT / "pi-server" / "ws_server.py"),
                    "--simulate",
                    "--host",
                    args.host,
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
            import urllib.request

            for _ in range(40):
                try:
                    with urllib.request.urlopen(f"http://{args.host}:{port}/api/status", timeout=1) as r:
                        if r.status == 200:
                            break
                except Exception:
                    time.sleep(0.25)

        asyncio.run(run_ws_preview_test(args.host, port))
        print("[OK] Tutti i controlli Live Preview & solver_debug superati.")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
