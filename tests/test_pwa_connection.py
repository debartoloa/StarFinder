#!/usr/bin/env python3
"""
StarFinder CLI Test — Connessione PWA (HTTP :80, HTTPS :443) e WebSocket (ws:// & wss://).

Uso:
    python tests/test_pwa_connection.py
    python tests/test_pwa_connection.py --host 127.0.0.1 --http-port 80 --https-port 443
"""

from __future__ import annotations

import _venv_bootstrap  # noqa: F401
import argparse
import asyncio
import time
from pathlib import Path
from typing import Any, Dict, Tuple

import aiohttp


def check_star_databases() -> Tuple[bool, str]:
    data_dir = Path(__file__).resolve().parent.parent / "pi-server" / "data"
    fov30 = data_dir / "starfinder_fov30.npz"
    fov60 = data_dir / "starfinder_fov60.npz"
    fov77 = data_dir / "starfinder_fov77.npz"
    missing = [p.name for p in (fov30, fov60, fov77) if not p.is_file()]
    if missing:
        return False, f"Database stellari mancanti in {data_dir}: {', '.join(missing)}"
    return (
        True,
        f"Database presenti: {fov30.name} ({fov30.stat().st_size // 1024} KB), "
        f"{fov60.name} ({fov60.stat().st_size // 1024} KB), "
        f"{fov77.name} ({fov77.stat().st_size // 1024} KB)",
    )


async def check_camera_profile_api(session: aiohttp.ClientSession, url: str, verify_ssl: bool) -> Tuple[bool, str]:
    t0 = time.perf_counter()
    try:
        async with session.get(url, ssl=verify_ssl, timeout=aiohttp.ClientTimeout(total=4)) as resp:
            ms = (time.perf_counter() - t0) * 1000.0
            if resp.status != 200:
                return False, f"HTTP {resp.status} ({ms:.0f} ms)"
            data = await resp.json()
            ids = {p.get("id") for p in data.get("profiles", []) if isinstance(p, dict)}
            active = data.get("active_profile")
            fov_deg = data.get("fov_deg")
            if not data.get("ok") or active not in ("fov30", "fov60", "fov77") or not {"fov30", "fov60", "fov77"}.issubset(ids):
                return False, f"Risposta /api/camera/profile incompleta: {data}"
            return True, f"active={active} (FOV {fov_deg}°) · profili={sorted(ids)} ({ms:.0f} ms)"
    except Exception as exc:
        return False, f"Errore /api/camera/profile: {exc}"


async def check_http_page(session: aiohttp.ClientSession, url: str, verify_ssl: bool) -> Tuple[bool, str]:
    t0 = time.perf_counter()
    try:
        async with session.get(url, ssl=verify_ssl, timeout=aiohttp.ClientTimeout(total=4)) as resp:
            body = await resp.text()
            ms = (time.perf_counter() - t0) * 1000.0
            if resp.status != 200:
                return False, f"HTTP {resp.status} ({ms:.0f} ms)"
            has_pwa = ("StarFinder" in body) and ("manifest.json" in body)
            if not has_pwa:
                return False, f"HTTP 200 ma index.html non contiene riferimenti PWA StarFinder ({ms:.0f} ms)"
            return True, f"HTTP 200 OK · PWA index.html verificato ({ms:.0f} ms)"
    except Exception as exc:
        return False, f"Connessione fallita: {exc}"


async def check_websocket(session: aiohttp.ClientSession, url: str, verify_ssl: bool, timeout_s: float = 3.0) -> Tuple[bool, str]:
    t0 = time.perf_counter()
    try:
        async with session.ws_connect(url, ssl=verify_ssl, timeout=timeout_s) as ws:
            deadline = time.monotonic() + timeout_s
            telemetry: Dict[str, Any] | None = None
            while time.monotonic() < deadline:
                rem = max(0.1, deadline - time.monotonic())
                msg = await ws.receive_json(timeout=rem)
                if isinstance(msg, dict) and msg.get("type") == "TELEMETRY":
                    telemetry = msg
                    break
            ms = (time.perf_counter() - t0) * 1000.0
            if telemetry is None:
                return False, f"Connesso ma nessun pacchetto TELEMETRY entro {timeout_s:.1f}s"
            summary = (
                f"mode={telemetry.get('mode')} solved={telemetry.get('solved')} "
                f"alt={telemetry.get('alt')} az={telemetry.get('az')} "
                f"ra={telemetry.get('ra')} dec={telemetry.get('dec')} "
                f"stars={telemetry.get('stars')} solve_ms={telemetry.get('solve_ms')}"
            )
            return True, f"TELEMETRY ricevuto in {ms:.0f} ms | {summary}"
    except Exception as exc:
        return False, f"Errore WebSocket: {exc}"


async def run_checks(host: str, http_port: int, https_port: int, skip_https: bool) -> int:
    print("=== StarFinder CLI Test: Connessione PWA & WebSocket ===")
    failures = 0

    ok_db, msg_db = check_star_databases()
    print(f"[{'OK' if ok_db else 'FAIL'}] DBs   (pi-server/data) : {msg_db}")
    if not ok_db:
        failures += 1

    async with aiohttp.ClientSession() as session:
        http_url = f"http://{host}:{http_port}/"
        ws_url = f"ws://{host}:{http_port}/ws"
        cam_url = f"http://{host}:{http_port}/api/camera/profile"

        ok, msg = await check_http_page(session, http_url, verify_ssl=True)
        print(f"[{'OK' if ok else 'FAIL'}] HTTP  ({http_url}) : {msg}")
        if not ok:
            failures += 1

        ok, msg = await check_camera_profile_api(session, cam_url, verify_ssl=True)
        print(f"[{'OK' if ok else 'FAIL'}] CAM   ({cam_url}) : {msg}")
        if not ok:
            failures += 1

        ok, msg = await check_websocket(session, ws_url, verify_ssl=True)
        print(f"[{'OK' if ok else 'FAIL'}] WS    ({ws_url}) : {msg}")
        if not ok:
            failures += 1

        if not skip_https and https_port > 0:
            https_url = f"https://{host}:{https_port}/"
            wss_url = f"wss://{host}:{https_port}/ws"

            ok, msg = await check_http_page(session, https_url, verify_ssl=False)
            print(f"[{'OK' if ok else 'FAIL'}] HTTPS ({https_url}) : {msg}")
            if not ok:
                failures += 1

            ok, msg = await check_websocket(session, wss_url, verify_ssl=False)
            print(f"[{'OK' if ok else 'FAIL'}] WSS   ({wss_url}) : {msg}")
            if not ok:
                failures += 1

    if failures == 0:
        print("[OK] Tutti i controlli PWA HTTP/HTTPS e WebSocket superati.")
        return 0
    print(f"[FAIL] {failures} controlli falliti.")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Verifica HTTP/HTTPS e WebSocket della PWA StarFinder.")
    parser.add_argument("--host", default="127.0.0.1", help="Host target (default: 127.0.0.1)")
    parser.add_argument("--http-port", type=int, default=80, help="Porta HTTP/WS (default: 80)")
    parser.add_argument("--https-port", type=int, default=443, help="Porta HTTPS/WSS (default: 443)")
    parser.add_argument("--skip-https", action="store_true", help="Salta i test HTTPS/WSS")
    args = parser.parse_args()
    return asyncio.run(run_checks(args.host, args.http_port, args.https_port, args.skip_https))


if __name__ == "__main__":
    raise SystemExit(main())
