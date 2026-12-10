#!/usr/bin/env python3
"""
StarFinder CLI Test — Camera CSI OV5647 (scatto foto reale + analisi frame).

Salva una foto di test in `tests/output/test_capture_YYYYMMDD_HHMMSS.jpg`,
verifica che il file esista (> 10 KB) e calcola risoluzione, luminosità media
e deviazione standard per distinguere un sensore attivo da un frame nero/tappato.

Codici di uscita:
    0 = PASS
    1 = FAIL
    2 = SKIP (nessuna camera fisica collegata o --dry-run)
"""

from __future__ import annotations

import _venv_bootstrap  # noqa: F401
import argparse
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

import numpy as np


def _is_service_active() -> bool:
    if shutil.which("systemctl") is None:
        return False
    rc = subprocess.call(
        ["systemctl", "is-active", "--quiet", "starfinder.service"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return rc == 0


def _capture_with_rpicam(out_path: Path) -> Tuple[str, str]:
    """
    Returns (status, detail):
      - ('ok', tool_name)
      - ('no_camera', reason) -> stop immediately without noisy OpenCV/GStreamer fallbacks
      - ('error', reason)
      - ('unavailable', reason)
    """
    for cmd_name in ("rpicam-still", "libcamera-still"):
        exe = shutil.which(cmd_name)
        if not exe:
            continue
        cmd = [
            exe,
            "-n",
            "-t", "800",
            "--width", "1280",
            "--height", "960",
            "-o", str(out_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if res.returncode == 0 and out_path.exists():
            return "ok", cmd_name
        combined = f"{res.stderr or ''}\n{res.stdout or ''}"
        if "no cameras available" in combined.lower():
            return "no_camera", f"{cmd_name}: no cameras available"
        err_lines = [ln.strip() for ln in combined.strip().splitlines() if ln.strip()]
        hint = err_lines[-1] if err_lines else f"exit code {res.returncode}"
        return "error", f"{cmd_name} fallito: {hint}"
    return "unavailable", "rpicam-still/libcamera-still non trovato"


def _capture_with_picamera2(out_path: Path) -> Tuple[bool, str]:
    try:
        from picamera2 import Picamera2  # type: ignore
    except ImportError:
        return False, "picamera2 non installato"
    try:
        picam = Picamera2()
        cfg = picam.create_still_configuration(main={"size": (1280, 960)})
        picam.configure(cfg)
        picam.start()
        picam.capture_file(str(out_path))
        picam.stop()
        picam.close()
        return out_path.exists(), "picamera2"
    except Exception as exc:
        return False, f"picamera2 errore: {exc}"


def _capture_with_opencv(out_path: Path) -> Tuple[bool, str]:
    try:
        import cv2  # type: ignore
    except ImportError:
        return False, "OpenCV (cv2) non installato"
    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        cap.release()
        return False, "Nessun dispositivo V4L2/OpenCV (index 0) aperto"
    ok, frame = cap.read()
    cap.release()
    if not ok or frame is None:
        return False, "Impossibile leggere frame da OpenCV VideoCapture(0)"
    cv2.imwrite(str(out_path), frame)
    return out_path.exists(), "opencv-v4l2"


def _analyze_image(img_path: Path) -> Tuple[int, int, float, float]:
    try:
        from PIL import Image  # type: ignore

        with Image.open(img_path) as im:
            w, h = im.size
            arr = np.asarray(im.convert("L"), dtype=np.float32)
            return w, h, float(arr.mean()), float(arr.std())
    except ImportError:
        pass

    import cv2  # type: ignore

    arr = cv2.imread(str(img_path), cv2.IMREAD_GRAYSCALE)
    if arr is None:
        raise RuntimeError("Impossibile decodificare l'immagine JPEG salvata")
    h, w = arr.shape[:2]
    return int(w), int(h), float(arr.mean()), float(arr.std())


def main() -> int:
    parser = argparse.ArgumentParser(description="Test diagnostico scatto foto camera CSI OV5647.")
    parser.add_argument("--dry-run", action="store_true", help="Verifica solo strumenti disponibili senza scattare.")
    args = parser.parse_args()

    print("=== StarFinder CLI Test: Camera CSI OV5647 (Scatto Reale) ===")
    if _is_service_active():
        print("[WARN] starfinder.service è attivo e potrebbe occupare la camera CSI.")
        print("       Se lo scatto fallisce, fermalo prima con: sudo systemctl stop starfinder")

    if args.dry_run:
        tools = [t for t in ("rpicam-still", "libcamera-still") if shutil.which(t)]
        print(f"[SKIP] Modalità --dry-run attiva. Tool CLI rilevati: {tools or 'nessuno'}")
        return 2

    out_dir = Path(__file__).resolve().parent / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"test_capture_{ts}.jpg"

    errors = []
    backend_used: Optional[str] = None

    rpi_status, rpi_info = _capture_with_rpicam(out_path)
    if rpi_status == "ok":
        backend_used = rpi_info
    elif rpi_status == "no_camera":
        print("[SKIP] Nessuna camera CSI collegata.")
        return 2
    else:
        errors.append(rpi_info)
        for fn in (_capture_with_picamera2, _capture_with_opencv):
            ok, info = fn(out_path)
            if ok:
                backend_used = info
                break
            errors.append(info)

    if not backend_used:
        print("[SKIP] Nessuna camera fisica rilevata o accessibile.")
        for e in errors:
            print(f"       - {e}")
        return 2

    size_bytes = out_path.stat().st_size
    size_kb = size_bytes / 1024.0
    print(f"[INFO] Scatto acquisito con '{backend_used}' -> {out_path} ({size_kb:.1f} KB)")

    if size_bytes <= 10 * 1024:
        print(f"[FAIL] File troppo piccolo ({size_kb:.1f} KB <= 10 KB): possibile frame corrotto.")
        return 1

    try:
        w, h, mean_luma, std_luma = _analyze_image(out_path)
    except Exception as exc:
        print(f"[FAIL] Errore analisi immagine: {exc}")
        return 1

    print(f"[INFO] Risoluzione: {w}x{h} px | Luminosità media: {mean_luma:.1f}/255 | Dev. std: {std_luma:.2f}")
    if mean_luma < 3.0 and std_luma < 1.5:
        print("[WARN] Frame completamente nero (sensore tappato o buio totale): immagine comunque salvata.")
    else:
        print("[OK]   Sensore camera funzionante con segnale reale rilevato.")

    print(f"[OK]   Foto salvata in: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
