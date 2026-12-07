#!/usr/bin/env python3
"""
StarFinder CLI Test — Streaming Live Camera OV5647 (MJPEG su porta 8888).

Replica esattamente i parametri di acquisizione di StarFinder (risoluzione e
frame rate letti da `pi-server/camera_capture.py` e `pi-server/ws_server.py`),
senza filtri né mirini sovrapposti, per verificare inquadratura, fuoco e FPS reali.

NOTA: Eseguire con `starfinder.service` fermo:
    sudo systemctl stop starfinder
    ~/StarFinder/pi-server/venv/bin/python ~/StarFinder/tests/test_camera_live.py
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import io
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict

from aiohttp import web

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "pi-server"))

from camera_capture import CameraCapture  # noqa: E402
from ws_server import StarFinderServer  # noqa: E402


def _read_starfinder_camera_defaults() -> Dict[str, Any]:
    """Read exact resolution, exposure, gain, and target FPS from StarFinder server defaults."""
    cam_sig = inspect.signature(CameraCapture.__init__)
    srv_sig = inspect.signature(StarFinderServer.__init__)
    width = int(cam_sig.parameters["width"].default)
    height = int(cam_sig.parameters["height"].default)
    exposure_ms = float(cam_sig.parameters["exposure_ms"].default)
    gain = float(cam_sig.parameters["gain"].default)
    solve_interval = float(srv_sig.parameters["solve_interval"].default)
    target_fps = round(1.0 / max(0.05, solve_interval), 2)
    return {
        "width": width,
        "height": height,
        "exposure_ms": exposure_ms,
        "gain": gain,
        "solve_interval": solve_interval,
        "target_fps": target_fps,
    }


def _is_starfinder_service_active() -> bool:
    if shutil.which("systemctl") is None:
        return False
    return (
        subprocess.call(
            ["systemctl", "is-active", "--quiet", "starfinder.service"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        == 0
    )


def _encode_jpeg(frame_gray) -> bytes:
    try:
        from PIL import Image  # type: ignore

        buf = io.BytesIO()
        Image.fromarray(frame_gray, mode="L").save(buf, format="JPEG", quality=85)
        return buf.getvalue()
    except ImportError:
        import cv2  # type: ignore

        ok, enc = cv2.imencode(".jpg", frame_gray, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if not ok:
            raise RuntimeError("cv2.imencode('.jpg') fallito")
        return enc.tobytes()


def _detect_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.4.1", 80))
            return s.getsockname()[0]
    except Exception:
        return "192.168.8.90"


INDEX_HTML = """<!DOCTYPE html>
<html lang="it">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>StarFinder Camera Live Test</title>
  <style>
    body { margin: 16px; font-family: monospace; background: #fff; color: #111; }
    .bar { margin-bottom: 12px; padding: 8px 10px; border: 1px solid #ccc; background: #f7f7f7; }
    img { max-width: 100%; height: auto; border: 1px solid #999; display: block; }
  </style>
</head>
<body>
  <div class="bar" id="status">In attesa del flusso video...</div>
  <img src="/stream.mjpg" alt="StarFinder Camera Live Stream">
  <script>
    async function pollStatus() {
      try {
        const r = await fetch('/status.json', { cache: 'no-store' });
        const d = await r.json();
        document.getElementById('status').textContent =
          `Backend: ${d.backend} | Risoluzione configurata: ${d.configured_width}x${d.configured_height} px | ` +
          `Risoluzione reale: ${d.real_width}x${d.real_height} px | ` +
          `FPS reali: ${d.real_fps.toFixed(2)} / target: ${d.target_fps.toFixed(2)} fps | Frame: ${d.frames}`;
      } catch (e) {
        document.getElementById('status').textContent = 'Errore lettura telemetria flusso.';
      }
    }
    pollStatus();
    setInterval(pollStatus, 500);
  </script>
</body>
</html>
"""


class LiveCameraStreamer:
    def __init__(self, defaults: Dict[str, Any], simulate: bool) -> None:
        self.defaults = defaults
        self.simulate = simulate
        self.camera: CameraCapture | None = None
        self.real_width = defaults["width"]
        self.real_height = defaults["height"]
        self.real_fps = 0.0
        self.frames = 0
        self._latest_jpeg: bytes | None = None
        self._frame_cond = asyncio.Condition()
        self._stop_event = asyncio.Event()
        self._capture_task: asyncio.Task | None = None

    async def on_startup(self, _app: web.Application) -> None:
        self.camera = await asyncio.to_thread(
            CameraCapture,
            self.defaults["width"],
            self.defaults["height"],
            self.defaults["exposure_ms"],
            self.defaults["gain"],
            6.0,
            self.simulate,
        )
        self._capture_task = asyncio.create_task(self._capture_loop(), name="live-camera-capture")

    async def on_shutdown(self, _app: web.Application) -> None:
        self._stop_event.set()
        if self._capture_task is not None:
            self._capture_task.cancel()
            try:
                await self._capture_task
            except asyncio.CancelledError:
                pass
        if self.camera is not None:
            self.camera.close()

    async def _capture_loop(self) -> None:
        assert self.camera is not None
        interval = self.defaults["solve_interval"]
        fps_window_start = time.monotonic()
        fps_count = 0

        while not self._stop_event.is_set():
            t0 = time.monotonic()
            try:
                frame = await asyncio.to_thread(self.camera.capture_frame)
                h, w = frame.shape[:2]
                self.real_width = int(w)
                self.real_height = int(h)
                jpeg = await asyncio.to_thread(_encode_jpeg, frame)

                self.frames += 1
                fps_count += 1
                now = time.monotonic()
                dt = now - fps_window_start
                if dt >= 1.0:
                    self.real_fps = fps_count / dt
                    fps_count = 0
                    fps_window_start = now

                async with self._frame_cond:
                    self._latest_jpeg = jpeg
                    self._frame_cond.notify_all()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"[ERR] Errore cattura/encoding JPEG: {exc}", file=sys.stderr)
                await asyncio.sleep(0.5)

            elapsed = time.monotonic() - t0
            wait_s = max(0.01, interval - elapsed)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=wait_s)
            except asyncio.TimeoutError:
                pass

    async def handle_index(self, _request: web.Request) -> web.Response:
        return web.Response(text=INDEX_HTML, content_type="text/html")

    async def handle_status(self, _request: web.Request) -> web.Response:
        return web.json_response(
            {
                "backend": self.camera.backend if self.camera else "none",
                "configured_width": self.defaults["width"],
                "configured_height": self.defaults["height"],
                "real_width": self.real_width,
                "real_height": self.real_height,
                "target_fps": self.defaults["target_fps"],
                "real_fps": round(self.real_fps, 2),
                "frames": self.frames,
            }
        )

    async def handle_mjpeg(self, request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(
            status=200,
            reason="OK",
            headers={
                "Content-Type": "multipart/x-mixed-replace; boundary=frame",
                "Cache-Control": "no-store",
            },
        )
        await resp.prepare(request)
        try:
            while not self._stop_event.is_set():
                async with self._frame_cond:
                    await self._frame_cond.wait()
                    jpeg = self._latest_jpeg
                if not jpeg:
                    continue
                header = (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(jpeg)}\r\n\r\n".encode("ascii")
                )
                await resp.write(header + jpeg + b"\r\n")
        except (asyncio.CancelledError, ConnectionResetError):
            pass
        return resp


def main() -> int:
    parser = argparse.ArgumentParser(description="Streaming live MJPEG camera OV5647 con parametri StarFinder.")
    parser.add_argument("--host", default="0.0.0.0", help="Indirizzo di bind (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8888, help="Porta HTTP MJPEG (default: 8888)")
    parser.add_argument("--simulate", action="store_true", help="Usa il simulatore cielo sintetico")
    parser.add_argument("--force", action="store_true", help="Ignora il controllo di starfinder.service attivo")
    args = parser.parse_args()

    if not args.simulate and not args.force and _is_starfinder_service_active():
        print("[ERR] starfinder.service è attualmente ATTIVO e occupa la camera CSI OV5647.")
        print("      Fermalo prima di avviare lo streaming live:")
        print("        sudo systemctl stop starfinder")
        print("      Al termine riavvialo con:")
        print("        sudo systemctl start starfinder")
        return 1

    defaults = _read_starfinder_camera_defaults()
    local_ip = _detect_local_ip()
    print("=== StarFinder Live Camera Test (MJPEG) ===")
    print(
        f"Parametri StarFinder: {defaults['width']}x{defaults['height']} px | "
        f"Target: {defaults['target_fps']} fps | Exp: {defaults['exposure_ms']:.0f} ms | Gain: {defaults['gain']:.1f}x"
    )
    print("Apri uno di questi URL dal browser:")
    print(f"  - http://{local_ip}:{args.port}/")
    print(f"  - http://192.168.4.1:{args.port}/")
    print(f"  - http://starfinder.local:{args.port}/")
    print("Premi Ctrl+C per fermare lo streaming.\n")

    streamer = LiveCameraStreamer(defaults=defaults, simulate=args.simulate)
    app = web.Application()
    app.on_startup.append(streamer.on_startup)
    app.on_shutdown.append(streamer.on_shutdown)
    app.router.add_get("/", streamer.handle_index)
    app.router.add_get("/stream.mjpg", streamer.handle_mjpeg)
    app.router.add_get("/status.json", streamer.handle_status)

    web.run_app(app, host=args.host, port=args.port, print=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
