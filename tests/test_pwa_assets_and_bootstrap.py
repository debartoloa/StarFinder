#!/usr/bin/env python3
"""
StarFinder CLI Unit Test — Bootstrap Venv & Asset/Manifest/WakeLock PWA.

Verifica:
1. `tests/_venv_bootstrap.py`: rilevamento `pi-server/venv`, re-exec tramite `os.execv`
   con preservazione di `sys.argv` e importazione in tutti i file `tests/test_*.py`.
2. `pwa-client/manifest.json`: struttura JSON valida, campi PWA obbligatori e presenza
   di tutte le icone PNG/SVG (`192x192`, `512x512`, maskable `512x512`, `apple-touch-icon` 180x180).
3. `pwa-client/index.html`, `sw.js`, `js/app.js`: tag icona, cache SW e Screen Wake Lock API.
"""

from __future__ import annotations

import _venv_bootstrap  # noqa: F401
import json
import os
import struct
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = REPO_ROOT / "tests"
PWA_DIR = REPO_ROOT / "pwa-client"


def _read_png_dimensions(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} non è un PNG valido"
    w, h = struct.unpack("!II", data[16:24])
    return int(w), int(h)


def test_venv_bootstrap_logic() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        fake_root = Path(tmp)
        venv_py = fake_root / "pi-server" / "venv" / "bin" / "python3"
        venv_py.parent.mkdir(parents=True, exist_ok=True)
        venv_py.write_text("#!/bin/sh\n", encoding="utf-8")

        found = _venv_bootstrap.find_venv_python(fake_root)
        assert found == venv_py, f"Atteso {venv_py}, ottenuto {found}"

        called = {}

        def fake_execv(exe: str, argv: list[str]) -> None:
            called["exe"] = exe
            called["argv"] = list(argv)

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(_venv_bootstrap._ENV_GUARD, None)
            with mock.patch.object(sys, "prefix", "/usr"), \
                 mock.patch.object(sys, "base_prefix", "/usr"), \
                 mock.patch.object(sys, "argv", ["tests/test_camera_live.py", "--fps", "15"]), \
                 mock.patch.object(os, "execv", side_effect=fake_execv):
                res = _venv_bootstrap.ensure_venv(fake_root)
                assert res is True
                assert called["exe"] == str(venv_py)
                assert called["argv"] == [str(venv_py), "tests/test_camera_live.py", "--fps", "15"]

    # Verify every test_*.py in tests/ imports _venv_bootstrap
    for script in sorted(TESTS_DIR.glob("test_*.py")):
        src = script.read_text(encoding="utf-8")
        assert "import _venv_bootstrap" in src, f"{script.name} non importa _venv_bootstrap!"
    print("[OK] Bootstrap venv e presenza import in tutti gli script tests/test_*.py verificati.")


def test_pwa_manifest_icons_and_wakelock() -> None:
    manifest_path = PWA_DIR / "manifest.json"
    assert manifest_path.is_file(), "manifest.json mancante"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    for key in ("id", "name", "short_name", "start_url", "display", "icons"):
        assert key in manifest and manifest[key], f"Campo manifest mancante: {key}"
    assert manifest["display"] == "standalone", f"display atteso 'standalone', trovato {manifest['display']}"
    assert manifest["id"] == "/StarFinder/", f"id atteso '/StarFinder/', trovato {manifest['id']}"
    assert manifest["start_url"] == "/StarFinder/", f"start_url atteso '/StarFinder/', trovato {manifest['start_url']}"
    assert manifest["scope"] == "/StarFinder/", f"scope atteso '/StarFinder/', trovato {manifest['scope']}"

    expected_png = {
        "icon-192.png": (192, 192),
        "icon-512.png": (512, 512),
        "icon-512-maskable.png": (512, 512),
        "apple-touch-icon.png": (180, 180),
        "icons/icon-192.png": (192, 192),
        "icons/icon-512.png": (512, 512),
        "icons/icon-512-maskable.png": (512, 512),
        "icons/apple-touch-icon.png": (180, 180),
        "icons/favicon-32.png": (32, 32),
    }
    for fname, (ew, eh) in expected_png.items():
        p = PWA_DIR / fname
        assert p.is_file(), f"Icona mancante: {p}"
        w, h = _read_png_dimensions(p)
        assert (w, h) == (ew, eh), f"{fname}: dimensioni {w}x{h} != {ew}x{eh}"
        # Check PNG color_type (byte 25 of IHDR): 2 = RGB (opaque, no alpha channel)
        color_type = p.read_bytes()[25]
        assert color_type == 2, f"{fname}: attesa modalità RGB opaca (color_type=2), trovato {color_type}"

    ico_path = PWA_DIR / "icons" / "favicon.ico"
    assert ico_path.is_file() and ico_path.stat().st_size > 0, "icons/favicon.ico mancante o vuoto"

    svg_path = PWA_DIR / "favicon.svg"
    assert svg_path.is_file() and "<svg" in svg_path.read_text(encoding="utf-8")

    icon_srcs = {entry.get("src") for entry in manifest["icons"] if isinstance(entry, dict)}
    for entry in manifest["icons"]:
        assert entry.get("type") == "image/png" and not str(entry.get("src", "")).lower().endswith(".svg"), \
            f"Icona non PNG trovata in manifest.json: {entry}"
        assert entry.get("purpose") in ("any", "maskable"), \
            f"purpose deve essere 'any' o 'maskable' separati: {entry}"
    for req in ("./icons/icon-192.png", "./icons/icon-512.png", "./icons/icon-512-maskable.png"):
        assert req in icon_srcs, f"{req} non dichiarato in manifest.json"

    html = (PWA_DIR / "index.html").read_text(encoding="utf-8")
    for tag in ('rel="manifest"', 'href="./manifest.json"', "favicon.svg", 'rel="apple-touch-icon"', "data:image/png;base64,", "icons/favicon-32.png", "icons/favicon.ico", "mobile-web-app-capable", "apple-mobile-web-app-capable", "btn-header-wakelock", "btn-setup-install-app"):
        assert tag in html, f"Riferimento mancante in index.html: {tag}"

    sw = (PWA_DIR / "sw.js").read_text(encoding="utf-8")
    for asset in ("./favicon.svg", "./icons/icon-192.png", "./icons/icon-512.png", "./icons/icon-512-maskable.png", "./icons/apple-touch-icon.png", "./icons/favicon-32.png", "./icons/favicon.ico"):
        assert asset in sw, f"Asset mancante in sw.js CORE_ASSETS: {asset}"

    app_js = (PWA_DIR / "js" / "app.js").read_text(encoding="utf-8")
    for hook in (
        "wakeLock.request",
        "visibilitychange",
        "bindFirstTapWakeLock",
        "btn-header-wakelock",
        "hasLiveSessionAutoAlignment",
        "solve_source: null",
        "auto_aligned: false",
        "last_auto_align_ts: null",
    ):
        assert hook in app_js, f"Logica mancante in app.js: {hook}"

    # Verify initial HTML does NOT display premature alignment badges at boot
    html_lower = html.lower()
    assert "posizione sincronizzata" not in html_lower, "index.html non deve mostrare 'Posizione sincronizzata' al boot!"
    assert "auto-allineato" not in html_lower, "index.html non deve mostrare 'AUTO-ALLINEATO' al boot!"
    assert 'id="align-status-text" class="mini-badge hidden"' in html, "Badge align-status-text deve essere nascosto al boot!"

    # Verify discrete 3-step Red Night Vision segmented control (0% / 50% / 100%)
    for token in ('id="red-shift-segmented"', 'data-red-shift="0"', 'data-red-shift="50"', 'data-red-shift="100"', 'normalizeNightVisionMix'):
        assert token in html, f"Controllo discreto Filtro Rosso mancante in index.html: {token}"
    assert 'id="slider-red-shift"' not in html, "Vecchio slider continuo slider-red-shift ancora presente in index.html!"

    # Verify Private Root CA auto-detection & zero legacy ZeroSSL/Dynu/accesscam refs in pwa-client
    storage_js = (PWA_DIR / "js" / "storage.js").read_text(encoding="utf-8")
    for fname, content in (("index.html", html), ("js/app.js", app_js), ("js/storage.js", storage_js)):
        low = content.lower()
        for legacy in ("accesscam", "zerossl", "dynu"):
            assert legacy not in low, f"Riferimento obsoleto '{legacy}' ancora presente in pwa-client/{fname}!"

    for hook in ("cert-upgrade-banner", "btn-cert-activate", "btn-cert-skip", 'href="/cert"', "pwa-install-banner", "btn-pwa-install", "btn-pwa-dismiss", "data-requires-motors", "data-debug-only", "app-debug-badge"):
        assert hook in html, f"Elemento banner certificato/PWA/debug mancante in index.html: {hook}"
    for hook in (
        "sf_skip_https",
        "/StarFinderCA.crt",
        "AbortController",
        "window.isSecureContext",
        "checkHttpsCertificateAndUpgrade",
        "beforeinstallprompt",
        "appinstalled",
        "sf_pwa_install_dismissed",
        "navigator.standalone",
        "initPwaInstallPrompt",
        "initDebugMode",
        "shouldShowFeature",
        "sf_debug_mode",
        "motors-connected",
    ):
        assert hook in app_js, f"Logica rilevamento CA/PWA/debug mancante in app.js: {hook}"

    print("[OK] Manifest PWA, icone HD (SVG + 180/192/512/maskable PNG), Service Worker, Wake Lock e boot neutro allineamento verificati.")


def main() -> int:
    print("=== StarFinder CLI Test: Bootstrap Venv & Asset/WakeLock PWA ===")
    try:
        test_venv_bootstrap_logic()
        test_pwa_manifest_icons_and_wakelock()
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
