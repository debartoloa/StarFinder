#!/usr/bin/env python3
"""
Generate opaque astronomical night-vision PWA icons for StarFinder.

Palette:
  - Background: deep night dark-red #0b0304 (100% opaque RGB, no transparency for iOS)
  - Reticle & accents: red #ff3b30 and dark crimson #6a1310
  - Central star & core glow: amber-red gradient #ff9500 -> #ff3b30

Outputs (in `pwa-client/icons/`):
  - apple-touch-icon.png (180x180, RGB opaque, full-bleed)
  - icon-192.png         (192x192, RGB opaque)
  - icon-512.png         (512x512, RGB opaque)
  - icon-512-maskable.png (512x512, RGB opaque, safe-zone padded for Android adaptive icons)
  - favicon-32.png       (32x32, RGB opaque)
  - favicon.ico          (multi-size 16/32/48)

Also mirrors `apple-touch-icon.png`, `icon-192.png`, `icon-512.png`, and
`icon-512-maskable.png` into `pwa-client/` root so iOS Safari's automatic
`/apple-touch-icon.png` probe always receives the same opaque PNG.
"""

from __future__ import annotations

import math
import shutil
from pathlib import Path

from PIL import Image, ImageDraw

ICONS_DIR = Path(__file__).resolve().parent
PWA_DIR = ICONS_DIR.parent

BG_HEX = (11, 3, 4)          # #0b0304
RED_BRIGHT = (255, 59, 48)   # #ff3b30
AMBER = (255, 149, 0)        # #ff9500
AMBER_CORE = (255, 224, 150) # warm star core highlight
RED_MID = (196, 36, 28)
RED_DARK = (96, 18, 16)
RED_SUBTLE = (56, 10, 12)


def _blend(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _render_base_canvas(size: int = 1024, maskable: bool = False) -> Image.Image:
    """Render a crisp supersampled opaque RGB icon."""
    img = Image.new("RGB", (size, size), BG_HEX)
    cx = size * 0.5
    cy = size * 0.5
    scale = 0.80 if maskable else 1.0

    # Subtle radial night-vision glow on the background
    px = img.load()
    max_r = size * 0.52 * scale
    for y in range(size):
        dy = y - cy
        for x in range(size):
            dx = x - cx
            dist = math.sqrt(dx * dx + dy * dy)
            if dist < max_r:
                u = 1.0 - (dist / max_r)
                glow = u * u
                r = min(255, int(BG_HEX[0] + 44 * glow))
                g = min(255, int(BG_HEX[1] + 10 * glow))
                b = min(255, int(BG_HEX[2] + 6 * glow))
                px[x, y] = (r, g, b)

    draw = ImageDraw.Draw(img, "RGBA")

    # Subtle outer frame for non-maskable icons (stays inside full-bleed opaque square)
    if not maskable:
        pad = int(round(size * 0.032))
        rad = int(round(size * 0.16))
        draw.rounded_rectangle(
            [pad, pad, size - pad, size - pad],
            radius=rad,
            outline=(*RED_DARK, 150),
            width=max(2, int(round(size * 0.008))),
        )

    def _circle(radius_frac: float, color: tuple[int, int, int, int], width_frac: float) -> None:
        r = size * radius_frac * scale
        w = max(2, int(round(size * width_frac)))
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=w)

    # Concentric optical finder reticle rings
    _circle(0.355, (*RED_MID, 235), 0.020)
    _circle(0.245, (*RED_BRIGHT, 240), 0.012)
    _circle(0.115, (*AMBER, 160), 0.009)

    # Subtle dashed ticks along the middle ring (8 segments)
    r_dash = size * 0.298 * scale
    w_dash = max(2, int(round(size * 0.008)))
    for i in range(8):
        ang_deg = i * 45 + 22.5
        draw.arc(
            [cx - r_dash, cy - r_dash, cx + r_dash, cy + r_dash],
            start=ang_deg - 10,
            end=ang_deg + 10,
            fill=(*RED_DARK, 220),
            width=w_dash,
        )

    # Cardinal crosshair lines (rounded look via caps)
    tick_in = size * 0.205 * scale
    tick_out = size * 0.425 * scale
    ch_w = max(3, int(round(size * 0.024 * scale)))
    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        x1, y1 = cx + dx * tick_in, cy + dy * tick_in
        x2, y2 = cx + dx * tick_out, cy + dy * tick_out
        draw.line([x1, y1, x2, y2], fill=(*RED_BRIGHT, 255), width=ch_w)
        cap_r = ch_w * 0.5
        draw.ellipse([x1 - cap_r, y1 - cap_r, x1 + cap_r, y1 + cap_r], fill=(*RED_BRIGHT, 255))
        draw.ellipse([x2 - cap_r, y2 - cap_r, x2 + cap_r, y2 + cap_r], fill=(*RED_BRIGHT, 255))

    # Diagonal minor degree ticks
    d_in = size * 0.305 * scale
    d_out = size * 0.365 * scale
    dw = max(2, int(round(size * 0.011 * scale)))
    for ang in (45, 135, 225, 315):
        rad = math.radians(ang)
        dx, dy = math.cos(rad), math.sin(rad)
        draw.line(
            [cx + dx * d_in, cy + dy * d_in, cx + dx * d_out, cy + dy * d_out],
            fill=(*AMBER, 200),
            width=dw,
        )

    # Subtle background guide stars inside the field
    bg_stars = [
        (0.21, 0.24, 0.010, (*RED_BRIGHT, 210)),
        (0.79, 0.26, 0.0085, (*AMBER, 220)),
        (0.23, 0.77, 0.008, (*AMBER, 190)),
        (0.77, 0.74, 0.011, (*RED_BRIGHT, 230)),
        (0.68, 0.19, 0.006, (*RED_MID, 180)),
        (0.32, 0.81, 0.006, (*RED_MID, 180)),
    ]
    for fx, fy, fr, col in bg_stars:
        sx = cx + (fx - 0.5) * size * scale
        sy = cy + (fy - 0.5) * size * scale
        sr = max(2.0, size * fr * scale)
        draw.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=col)

    # Central bright 4-point guiding star (layered red-amber glow)
    def _star_poly(outer_r: float, inner_r: float) -> list[tuple[float, float]]:
        pts = []
        for i in range(8):
            ang = math.radians(i * 45 - 90)
            rr = outer_r if i % 2 == 0 else inner_r
            pts.append((cx + math.cos(ang) * rr, cy + math.sin(ang) * rr))
        return pts

    # Soft outer halo
    for frac, alpha in ((0.22, 26), (0.16, 48), (0.11, 75)):
        hr = size * frac * scale
        draw.ellipse([cx - hr, cy - hr, cx + hr, cy + hr], fill=(*RED_BRIGHT, alpha))

    # Outer red star spikes
    draw.polygon(
        _star_poly(size * 0.205 * scale, size * 0.048 * scale),
        fill=(*RED_BRIGHT, 255),
    )
    # Mid amber star layer
    draw.polygon(
        _star_poly(size * 0.150 * scale, size * 0.036 * scale),
        fill=(*AMBER, 255),
    )
    # Subtle diagonal secondary rays
    diag_pts = []
    for i in range(8):
        ang = math.radians(i * 45 - 45)
        rr = size * (0.088 if i % 2 == 0 else 0.024) * scale
        diag_pts.append((cx + math.cos(ang) * rr, cy + math.sin(ang) * rr))
    draw.polygon(diag_pts, fill=(*AMBER, 235))

    # Bright warm core
    cr = size * 0.032 * scale
    draw.ellipse([cx - cr, cy - cr, cx + cr, cy + cr], fill=(*AMBER_CORE, 255))

    return img


def main() -> None:
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    master = _render_base_canvas(1024, maskable=False)
    master_maskable = _render_base_canvas(1024, maskable=True)

    outputs = [
        ("apple-touch-icon.png", master, 180),
        ("icon-192.png", master, 192),
        ("icon-512.png", master, 512),
        ("icon-512-maskable.png", master_maskable, 512),
        ("favicon-32.png", master, 32),
    ]
    for fname, src, px_size in outputs:
        resized = src.resize((px_size, px_size), Image.Resampling.LANCZOS).convert("RGB")
        out_path = ICONS_DIR / fname
        resized.save(out_path, format="PNG", optimize=True)
        print(f"[OK] {out_path.relative_to(PWA_DIR)} ({px_size}x{px_size}, RGB opaque)")

    # Multi-size favicon.ico (16, 32, 48)
    ico_path = ICONS_DIR / "favicon.ico"
    master.save(ico_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48)])
    print(f"[OK] {ico_path.relative_to(PWA_DIR)} (16/32/48 ICO)")

    # Mirror primary PNGs to pwa-client/ root for automatic /apple-touch-icon.png probing
    for fname in ("apple-touch-icon.png", "icon-192.png", "icon-512.png", "icon-512-maskable.png"):
        shutil.copy2(ICONS_DIR / fname, PWA_DIR / fname)
        print(f"[OK] synced ./{fname}")


if __name__ == "__main__":
    main()
