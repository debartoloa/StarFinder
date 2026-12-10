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

import _venv_bootstrap  # noqa: F401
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


DEFAULT_LIVE_FPS = 10.0
MIN_LIVE_FPS = 0.5
MAX_LIVE_FPS = 30.0


def compute_exposure_us(target_fps: float, default_exposure_ms: float) -> int:
    """Adapt camera ExposureTime (µs) to target FPS when > 2 FPS so night exposure never caps framerate."""
    default_us = max(1000, int(round(default_exposure_ms * 1000.0)))
    if target_fps > 2.0:
        max_exposure_us = max(1000, int(1_000_000.0 / target_fps * 0.85))
        return min(default_us, max_exposure_us)
    return default_us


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
    .bar { margin-bottom: 12px; padding: 10px 12px; border: 1px solid #ccc; background: #f7f7f7; display: flex; flex-direction: column; gap: 8px; }
    .fps-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
    .fps-btn { padding: 4px 9px; font-family: monospace; font-size: 13px; border: 1px solid #888; background: #fff; color: #111; cursor: pointer; border-radius: 3px; }
    .fps-btn.active { background: #111; color: #fff; border-color: #111; font-weight: bold; }
    .fps-btn:disabled { opacity: 0.5; cursor: not-allowed; }
    .fps-custom { display: inline-flex; align-items: center; gap: 6px; margin-left: 6px; }
    .fps-custom input[type="number"] { width: 64px; padding: 3px 5px; font-family: monospace; font-size: 13px; }
    .fps-custom input[type="range"] { width: 110px; }
    #fps-msg { font-size: 12px; color: #333; }
    #fps-msg.err { color: #b00020; font-weight: bold; }
    img { max-width: 100%; height: auto; border: 1px solid #999; display: block; }
  </style>
</head>
<body>
  <div class="bar">
    <div id="status">In attesa del flusso video...</div>
    <div class="fps-controls">
      <span><strong>FPS Target:</strong></span>
      <button type="button" class="fps-btn" data-fps="1">1</button>
      <button type="button" class="fps-btn" data-fps="2">2</button>
      <button type="button" class="fps-btn" data-fps="5">5</button>
      <button type="button" class="fps-btn" data-fps="10">10</button>
      <button type="button" class="fps-btn" data-fps="15">15</button>
      <button type="button" class="fps-btn" data-fps="24">24</button>
      <span class="fps-custom">
        <input id="fps-slider" type="range" min="0.5" max="30" step="0.5" value="10" aria-label="Slider FPS">
        <input id="fps-input" type="number" min="0.5" max="30" step="0.5" value="10" aria-label="FPS personalizzati">
        <button id="fps-apply" type="button" class="fps-btn">Applica</button>
      </span>
      <span id="fps-msg"></span>
    </div>
  </div>
  <img src="/stream.mjpg" alt="StarFinder Camera Live Stream">
  <script>
    const buttons = Array.from(document.querySelectorAll('.fps-btn[data-fps]'));
    const slider = document.getElementById('fps-slider');
    const input = document.getElementById('fps-input');
    const applyBtn = document.getElementById('fps-apply');
    const msgEl = document.getElementById('fps-msg');
    let syncedOnce = false;
    let busy = false;

    function highlightPreset(fps) {
      buttons.forEach((b) => {
        const val = Number(b.dataset.fps);
        b.classList.toggle('active', Math.abs(val - fps) < 0.01);
      });
    }

    function setControlsDisabled(disabled) {
      busy = disabled;
      buttons.forEach((b) => { b.disabled = disabled; });
      applyBtn.disabled = disabled;
    }

    async function setTargetFps(fps) {
      const val = Number(fps);
      if (!Number.isFinite(val) || val < 0.5 || val > 30) {
        msgEl.className = 'err';
        msgEl.textContent = 'Valore FPS non valido (ammesso 0.5 – 30).';
        return;
      }
      setControlsDisabled(true);
      msgEl.className = '';
      msgEl.textContent = `Applicazione ${val} fps...`;
      try {
        const resp = await fetch('/api/fps', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ fps: val }),
        });
        const data = await resp.json();
        if (!resp.ok || !data.ok) {
          throw new Error(data.error || `HTTP ${resp.status}`);
        }
        slider.value = String(data.target_fps);
        input.value = String(data.target_fps);
        highlightPreset(data.target_fps);
        msgEl.className = '';
        msgEl.textContent = `OK: ${data.target_fps} fps (Exp max ${data.exposure_ms.toFixed(1)} ms)`;
      } catch (err) {
        msgEl.className = 'err';
        msgEl.textContent = `Errore cambio FPS: ${err.message}`;
      } finally {
        setControlsDisabled(false);
      }
    }

    buttons.forEach((b) => b.addEventListener('click', () => setTargetFps(b.dataset.fps)));
    slider.addEventListener('input', () => { input.value = slider.value; });
    slider.addEventListener('change', () => setTargetFps(slider.value));
    applyBtn.addEventListener('click', () => setTargetFps(input.value));
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') setTargetFps(input.value); });

    async function pollStatus() {
      try {
        const r = await fetch('/status.json', { cache: 'no-store' });
        const d = await r.json();
        document.getElementById('status').textContent =
          `Backend: ${d.backend} | Risoluzione: ${d.real_width}x${d.real_height} px ` +
          `(cfg ${d.configured_width}x${d.configured_height}) | ` +
          `FPS reali: ${d.real_fps.toFixed(2)} / target: ${d.target_fps.toFixed(2)} fps | ` +
          `Exp: ${d.exposure_ms.toFixed(1)} ms | Frame: ${d.frames}`;
        if (!syncedOnce && !busy) {
          syncedOnce = true;
          slider.value = String(d.target_fps);
          input.value = String(d.target_fps);
          highlightPreset(d.target_fps);
        }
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
    def __init__(self, defaults: Dict[str, Any], target_fps: float, simulate: bool) -> None:
        self.defaults = defaults
        self.simulate = simulate
        self.target_fps = float(target_fps)
        self.frame_interval = 1.0 / self.target_fps
        self.exposure_us = compute_exposure_us(self.target_fps, self.defaults["exposure_ms"])
        self.camera: CameraCapture | None = None
        self.real_width = defaults["width"]
        self.real_height = defaults["height"]
        self.real_fps = 0.0
        self.frames = 0
        self._latest_jpeg: bytes | None = None
        self._frame_cond = asyncio.Condition()
        self._stop_event = asyncio.Event()
        self._fps_wake_event = asyncio.Event()
        self._capture_task: asyncio.Task | None = None

    def _apply_picamera_controls_sync(self) -> None:
        if self.camera is None:
            return
        self.camera.exposure_ms = self.exposure_us / 1000.0
        picam = getattr(self.camera, "_picam", None)
        if picam is None:
            return
        frame_us = max(1000, int(round(1_000_000.0 / self.target_fps)))
        try:
            picam.set_controls(
                {
                    "AeEnable": False,
                    "AwbEnable": False,
                    "ExposureTime": int(self.exposure_us),
                    "AnalogueGain": float(self.camera.gain),
                    "FrameDurationLimits": (frame_us, frame_us),
                }
            )
        except Exception:
            try:
                picam.set_controls(
                    {
                        "AeEnable": False,
                        "AwbEnable": False,
                        "ExposureTime": int(self.exposure_us),
                        "AnalogueGain": float(self.camera.gain),
                    }
                )
            except Exception as exc:
                print(f"[WARN] Impossibile aggiornare controlli picamera2: {exc}", file=sys.stderr)

    async def set_target_fps(self, fps: float) -> Dict[str, Any]:
        fps_val = round(float(fps), 2)
        if fps_val < MIN_LIVE_FPS or fps_val > MAX_LIVE_FPS:
            raise ValueError(f"FPS fuori range ({MIN_LIVE_FPS} – {MAX_LIVE_FPS}): {fps_val}")
        self.target_fps = fps_val
        self.frame_interval = 1.0 / self.target_fps
        self.exposure_us = compute_exposure_us(self.target_fps, self.defaults["exposure_ms"])
        await asyncio.to_thread(self._apply_picamera_controls_sync)
        self._fps_wake_event.set()
        return {
            "ok": True,
            "target_fps": self.target_fps,
            "exposure_us": self.exposure_us,
            "exposure_ms": round(self.exposure_us / 1000.0, 2),
        }

    async def on_startup(self, _app: web.Application) -> None:
        self.camera = await asyncio.to_thread(
            CameraCapture,
            self.defaults["width"],
            self.defaults["height"],
            self.exposure_us / 1000.0,
            self.defaults["gain"],
            6.0,
            self.simulate,
        )
        await asyncio.to_thread(self._apply_picamera_controls_sync)
        self._capture_task = asyncio.create_task(self._capture_loop(), name="live-camera-capture")

    async def on_shutdown(self, _app: web.Application) -> None:
        self._stop_event.set()
        self._fps_wake_event.set()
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
        fps_window_start = time.monotonic()
        fps_count = 0

        while not self._stop_event.is_set():
            self._fps_wake_event.clear()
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
            wait_s = max(0.005, self.frame_interval - elapsed)
            try:
                await asyncio.wait_for(self._fps_wake_event.wait(), timeout=wait_s)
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
                "target_fps": self.target_fps,
                "real_fps": round(self.real_fps, 2),
                "exposure_us": self.exposure_us,
                "exposure_ms": round(self.exposure_us / 1000.0, 2),
                "frames": self.frames,
            }
        )

    async def handle_set_fps(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            if not isinstance(data, dict) or "fps" not in data:
                raise ValueError("Payload JSON deve contenere il campo 'fps'.")
            result = await self.set_target_fps(float(data["fps"]))
            return web.json_response(result)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:
            return web.json_response({"ok": False, "error": f"Errore aggiornamento FPS: {exc}"}, status=500)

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
    parser = argparse.ArgumentParser(description="Streaming live MJPEG camera OV5647 con controllo FPS a caldo.")
    parser.add_argument("--host", default="0.0.0.0", help="Indirizzo di bind (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8888, help="Porta HTTP MJPEG (default: 8888)")
    parser.add_argument(
        "--fps",
        type=float,
        default=DEFAULT_LIVE_FPS,
        help=f"Framerate target iniziale tra {MIN_LIVE_FPS} e {MAX_LIVE_FPS} fps (default: {DEFAULT_LIVE_FPS})",
    )
    parser.add_argument("--simulate", action="store_true", help="Usa il simulatore cielo sintetico")
    parser.add_argument("--force", action="store_true", help="Ignora il controllo di starfinder.service attivo")
    args = parser.parse_args()

    if args.fps < MIN_LIVE_FPS or args.fps > MAX_LIVE_FPS:
        print(f"[ERR] --fps deve essere compreso tra {MIN_LIVE_FPS} e {MAX_LIVE_FPS} (ricevuto: {args.fps}).", file=sys.stderr)
        return 2

    if not args.simulate and not args.force and _is_starfinder_service_active():
        print("[ERR] starfinder.service è attualmente ATTIVO e occupa la camera CSI OV5647.")
        print("      Fermalo prima di avviare lo streaming live:")
        print("        sudo systemctl stop starfinder")
        print("      Al termine riavvialo con:")
        print("        sudo systemctl start starfinder")
        return 1

    defaults = _read_starfinder_camera_defaults()
    init_exp_us = compute_exposure_us(args.fps, defaults["exposure_ms"])
    local_ip = _detect_local_ip()
    print("=== StarFinder Live Camera Test (MJPEG) ===")
    print(
        f"Parametri Live: {defaults['width']}x{defaults['height']} px | "
        f"Target: {args.fps:.2f} fps | Exp max: {init_exp_us / 1000.0:.1f} ms | Gain: {defaults['gain']:.1f}x"
    )
    print("Apri uno di questi URL dal browser:")
    print(f"  - http://{local_ip}:{args.port}/")
    print(f"  - http://192.168.4.1:{args.port}/")
    print(f"  - http://starfinder.local:{args.port}/")
    print("Premi Ctrl+C per fermare lo streaming.\n")

    streamer = LiveCameraStreamer(defaults=defaults, target_fps=args.fps, simulate=args.simulate)
    app = web.Application()
    app.on_startup.append(streamer.on_startup)
    app.on_shutdown.append(streamer.on_shutdown)
    app.router.add_get("/", streamer.handle_index)
    app.router.add_get("/stream.mjpg", streamer.handle_mjpeg)
    app.router.add_get("/status.json", streamer.handle_status)
    app.router.add_post("/api/fps", streamer.handle_set_fps)

    web.run_app(app, host=args.host, port=args.port, print=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
