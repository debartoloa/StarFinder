#!/usr/bin/env python3
"""
StarFinder A6 Pocket Manual Builder (Zero-Dependency Pure Python).

1. Generates ISO/IEC 18004 scannable QR codes in pure vector SVG:
   - docs/manual/assets/qr_wifi.svg  (WIFI:T:nopass;S:StarFinder-AP;;)
   - docs/manual/assets/qr_pwa.svg   (http://starfinder.local)
2. Builds `docs/manual/manual_a6_booklet_a4.html` with 4-up A4 Portrait saddle-stitch
   booklet imposition (accepts any page count N >= 1; automatically pads with clean
   blank notes pages to the next multiple of 4 for duplex A4 printing).

Usage:
    python docs/manual/build_manual.py
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Tuple

MANUAL_DIR = Path(__file__).resolve().parent
ASSETS_DIR = MANUAL_DIR / "assets"
MANUAL_HTML = MANUAL_DIR / "manual_a6.html"
BOOKLET_HTML = MANUAL_DIR / "manual_a6_booklet_a4.html"

# ---------------------------------------------------------------------------
# Pure-Python ISO/IEC 18004 QR Code Encoder (Versions 1..6, ECC Level M, Byte)
# ---------------------------------------------------------------------------

# (version, total_codewords, ecc_per_block, num_blocks, align_centers)
_QR_M_SPECS = [
    (1, 26, 10, 1, []),
    (2, 44, 16, 1, [6, 18]),
    (3, 70, 26, 1, [6, 22]),
    (4, 100, 18, 2, [6, 26]),
    (5, 134, 24, 2, [6, 30]),
    (6, 172, 16, 4, [6, 34]),
]

# Precompute GF(256) exp/log tables with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    return 0 if (a == 0 or b == 0) else _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> List[int]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, c in enumerate(poly):
            nxt[j] ^= c
            nxt[j + 1] ^= _gf_mul(c, root)
        poly = nxt
    return poly


def _rs_remainder(data: List[int], degree: int) -> List[int]:
    gen = _rs_generator(degree)
    buf = list(data) + [0] * degree
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data) :]


def _format_bits(mask: int) -> int:
    # ECC M = 00 -> 5-bit data = (0 << 3) | mask
    data = mask & 0x07
    rem = data << 10
    for i in range(14, 9, -1):
        if rem & (1 << i):
            rem ^= 0x537 << (i - 10)
    return ((data << 10) | rem) ^ 0x5412


def encode_qr_matrix(text: str) -> List[List[bool]]:
    payload = text.encode("utf-8")
    spec = None
    for s in _QR_M_SPECS:
        ver, total_cw, ecc_cw, blocks, _ = s
        data_cap = total_cw - ecc_cw * blocks
        # Byte mode header: 4 bits mode + 8 bits len + 8*len + 4 bits terminator
        if len(payload) + 2 <= data_cap:
            spec = s
            break
    if spec is None:
        raise ValueError(f"Payload too long for QR v1..v6 ECC-M: {len(payload)} bytes")

    ver, total_cw, ecc_cw, blocks, align = spec
    data_cap = total_cw - ecc_cw * blocks
    size = ver * 4 + 17

    # Build bit stream
    bits: List[int] = []
    def push(val: int, width: int) -> None:
        for k in range(width - 1, -1, -1):
            bits.append((val >> k) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(payload), 8)
    for b in payload:
        push(b, 8)
    # Terminator (up to 4 zeros)
    for _ in range(min(4, data_cap * 8 - len(bits))):
        bits.append(0)
    while len(bits) % 8 != 0:
        bits.append(0)
    codewords = []
    for i in range(0, len(bits), 8):
        v = 0
        for b in bits[i : i + 8]:
            v = (v << 1) | b
        codewords.append(v)
    pad_bytes = (0xEC, 0x11)
    pi = 0
    while len(codewords) < data_cap:
        codewords.append(pad_bytes[pi % 2])
        pi += 1

    # Split into blocks and interleave data + ECC
    short_len = data_cap // blocks
    long_count = data_cap % blocks
    data_blocks: List[List[int]] = []
    ecc_blocks: List[List[int]] = []
    idx = 0
    for b_i in range(blocks):
        blen = short_len + (1 if b_i >= blocks - long_count else 0)
        blk = codewords[idx : idx + blen]
        idx += blen
        data_blocks.append(blk)
        ecc_blocks.append(_rs_remainder(blk, ecc_cw))

    final_cw: List[int] = []
    max_data = max(len(b) for b in data_blocks)
    for i in range(max_data):
        for blk in data_blocks:
            if i < len(blk):
                final_cw.append(blk[i])
    for i in range(ecc_cw):
        for eblk in ecc_blocks:
            final_cw.append(eblk[i])

    # Place function patterns
    mat = [[False] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            mat[r][c] = val
            func[r][c] = True

    def draw_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_core = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_func(r, c, in_outer and (on_border or in_core))

    draw_finder(0, 0)
    draw_finder(0, size - 7)
    draw_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    # Alignment patterns
    for ar in align:
        for ac in align:
            if func[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = max(abs(dr), abs(dc)) != 1
                    set_func(ar + dr, ac + dc, val)

    # Dark module & reserve format info
    set_func(size - 8, 8, True)
    for i in range(9):
        if i != 6:
            func[8][i] = True
            func[i][8] = True
    for i in range(8):
        func[8][size - 1 - i] = True
        func[size - 1 - i][8] = True

    # Place data bits in zigzag
    bit_stream = []
    for cw in final_cw:
        for k in range(7, -1, -1):
            bit_stream.append(bool((cw >> k) & 1))

    bi = 0
    up = True
    c = size - 1
    while c > 0:
        if c == 6:
            c -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for dc in (0, -1):
                cc = c + dc
                if not func[r][cc]:
                    mat[r][cc] = bit_stream[bi] if bi < len(bit_stream) else False
                    bi += 1
        up = not up
        c -= 2

    # Evaluate all 8 masks and pick lowest penalty
    def mask_cond(m: int, r: int, c: int) -> bool:
        if m == 0: return (r + c) % 2 == 0
        if m == 1: return r % 2 == 0
        if m == 2: return c % 3 == 0
        if m == 3: return (r + c) % 3 == 0
        if m == 4: return ((r // 2) + (c // 3)) % 2 == 0
        if m == 5: return ((r * c) % 2) + ((r * c) % 3) == 0
        if m == 6: return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
        return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0

    best_mat = None
    best_pen = 10**9
    for m in range(8):
        cand = [row[:] for row in mat]
        for r in range(size):
            for cc in range(size):
                if not func[r][cc] and mask_cond(m, r, cc):
                    cand[r][cc] = not cand[r][cc]
        # Write format bits
        fb = _format_bits(m)
        fcoords1 = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
        fcoords2 = [(size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8), (size - 5, 8), (size - 6, 8), (size - 7, 8), (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5), (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1)]
        for i in range(15):
            bit = bool((fb >> (14 - i)) & 1)
            r1, c1 = fcoords1[i]
            r2, c2 = fcoords2[i]
            cand[r1][c1] = bit
            cand[r2][c2] = bit

        # Penalty heuristic (runs + 2x2 blocks + balance)
        pen = 0
        for r in range(size):
            run = 1
            for cc in range(1, size):
                if cand[r][cc] == cand[r][cc - 1]:
                    run += 1
                    if run == 5:
                        pen += 3
                    elif run > 5:
                        pen += 1
                else:
                    run = 1
        for cc in range(size):
            run = 1
            for r in range(1, size):
                if cand[r][cc] == cand[r - 1][cc]:
                    run += 1
                    if run == 5:
                        pen += 3
                    elif run > 5:
                        pen += 1
                else:
                    run = 1
        for r in range(size - 1):
            for cc in range(size - 1):
                v = cand[r][cc]
                if v == cand[r][cc + 1] == cand[r + 1][cc] == cand[r + 1][cc + 1]:
                    pen += 3
        dark = sum(sum(row) for row in cand)
        pen += abs(int(dark * 100 / (size * size)) - 50) * 2
        if pen < best_pen:
            best_pen = pen
            best_mat = cand

    assert best_mat is not None
    return best_mat


def write_qr_svg(text: str, out_path: Path, fg: str = "#111827", bg: str = "#FFFFFF", quiet: int = 3) -> None:
    mat = encode_qr_matrix(text)
    n = len(mat)
    vb = n + quiet * 2
    rects = []
    for r, row in enumerate(mat):
        for c, val in enumerate(row):
            if val:
                rects.append(f'<rect x="{c + quiet}" y="{r + quiet}" width="1" height="1"/>')
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb} {vb}" shape-rendering="crispEdges">\n'
        f'  <rect width="{vb}" height="{vb}" fill="{bg}"/>\n'
        f'  <g fill="{fg}">\n    '
        + "\n    ".join(rects)
        + "\n  </g>\n</svg>\n"
    )
    out_path.write_text(svg, encoding="utf-8")


# ---------------------------------------------------------------------------
# 4-Up A4 Portrait Booklet Imposition Builder (free page count N -> padded to 4k)
# ---------------------------------------------------------------------------

def _make_blank_notes_page(page_num: int, total_num: int) -> str:
    return (
        f'<section class="page">\n'
        f'    <div class="page-header">\n'
        f'      <span class="page-kicker">Note</span>\n'
        f'      <span class="page-brand">STARFINDER A6</span>\n'
        f'    </div>\n'
        f'    <div class="page-body">\n'
        f'      <h2>Note di Osservazione</h2>\n'
        f'      <div class="notes-lines" aria-hidden="true"></div>\n'
        f'    </div>\n'
        f'    <div class="page-footer">\n'
        f'      <span>StarFinder — Guida Rapida</span>\n'
        f'      <span class="page-num">{page_num} / {total_num}</span>\n'
        f'    </div>\n'
        f'  </section>'
    )


def build_a4_booklet(manual_html_path: Path, booklet_html_path: Path) -> Tuple[int, int, int]:
    html = manual_html_path.read_text(encoding="utf-8")
    # Extract all <section class="page ...">...</section> blocks in order (any N >= 1)
    pages = re.findall(r'<section class="page\b[^>]*>.*?</section>', html, flags=re.DOTALL)
    raw_n = len(pages)
    if raw_n < 1:
        raise RuntimeError(f"Nessuna pagina A6 (<section class=\"page\">) trovata in {manual_html_path.name}.")

    pad = (4 - (raw_n % 4)) % 4
    total_n = raw_n + pad
    for i in range(pad):
        pages.append(_make_blank_notes_page(raw_n + i + 1, total_n))
    n = len(pages)

    # Saddle-stitch pairs (left, right) per A5 half across N/4 duplex A4 sheets.
    # Each A4 Portrait side holds 2 identical A5 pairs (top + bottom -> 4-up, 2 booklets per print!).
    sides: List[Tuple[str, int, int]] = []
    for sheet_idx in range(n // 4):
        sheet_num = sheet_idx + 1
        fl = n - 2 * sheet_idx
        fr = 1 + 2 * sheet_idx
        bl = 2 + 2 * sheet_idx
        br = n - 1 - 2 * sheet_idx
        sides.append((f"Foglio {sheet_num} — FRONTE (Pag. {fl} | {fr})", fl, fr))
        sides.append((f"Foglio {sheet_num} — RETRO (Pag. {bl} | {br})", bl, br))

    sheet_blocks = []
    for label, left_p, right_p in sides:
        p_left = pages[left_p - 1]
        p_right = pages[right_p - 1]
        sheet_blocks.append(
            f'  <!-- {label} -->\n'
            f'  <div class="a4-sheet" data-label="{label}">\n'
            f'    <div class="a4-row">\n'
            f'      <div class="slot">{p_left}</div>\n'
            f'      <div class="slot">{p_right}</div>\n'
            f'    </div>\n'
            f'    <div class="cut-guide" aria-hidden="true"></div>\n'
            f'    <div class="a4-row">\n'
            f'      <div class="slot">{p_left}</div>\n'
            f'      <div class="slot">{p_right}</div>\n'
            f'    </div>\n'
            f'  </div>'
        )

    out_html = f"""<!DOCTYPE html>
<html lang="it">
<head>
  <meta charset="UTF-8">
  <title>StarFinder — Manuale A6 Imposizione Booklet 4-Up su A4</title>
  <link rel="stylesheet" href="./manual_a6.css">
  <style>
    @page {{
      size: 210mm 297mm;
      margin: 0;
    }}
    body {{
      margin: 0;
      padding: 0;
      background: #e5e7eb;
    }}
    .a4-sheet {{
      position: relative;
      width: 210mm;
      height: 297mm;
      margin: 8mm auto;
      background: #ffffff;
      box-shadow: 0 4px 18px rgba(0, 0, 0, 0.14);
      display: flex;
      flex-direction: column;
      break-after: page;
      page-break-after: always;
      overflow: hidden;
    }}
    .a4-row {{
      display: grid;
      grid-template-columns: 105mm 105mm;
      width: 210mm;
      height: 148.5mm;
    }}
    .slot {{
      width: 105mm;
      height: 148.5mm;
      overflow: hidden;
      position: relative;
    }}
    .slot .page {{
      margin: 0 !important;
      box-shadow: none !important;
      break-after: auto !important;
      page-break-after: auto !important;
      width: 105mm;
      height: 148mm;
    }}
    .cut-guide {{
      position: absolute;
      left: 0;
      right: 0;
      top: 148.5mm;
      border-top: 0.3mm dashed #9ca3af;
      pointer-events: none;
      z-index: 20;
    }}
    .a4-sheet::after {{
      content: "";
      position: absolute;
      top: 0;
      bottom: 0;
      left: 105mm;
      border-left: 0.25mm dotted #d1d5db;
      pointer-events: none;
      z-index: 20;
    }}
    @media print {{
      body {{ background: #ffffff; }}
      .a4-sheet {{ margin: 0; box-shadow: none; }}
    }}
  </style>
</head>
<body>
{chr(10).join(sheet_blocks)}
</body>
</html>
"""
    booklet_html_path.write_text(out_html, encoding="utf-8")
    return len(sides), raw_n, pad


def main() -> int:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    qr_wifi_payload = "WIFI:T:nopass;S:StarFinder-AP;;"
    qr_pwa_payload = "http://starfinder.local"

    write_qr_svg(qr_wifi_payload, ASSETS_DIR / "qr_wifi.svg")
    write_qr_svg(qr_pwa_payload, ASSETS_DIR / "qr_pwa.svg")
    print(f"[OK] Generati QR SVG vettoriali: qr_wifi.svg ({qr_wifi_payload}) e qr_pwa.svg ({qr_pwa_payload})")

    if MANUAL_HTML.is_file():
        sides, raw_n, pad = build_a4_booklet(MANUAL_HTML, BOOKLET_HTML)
        pad_msg = f" + {pad} pag. note per multiplo di 4" if pad else ""
        print(f"[OK] Generato {BOOKLET_HTML.name} ({sides} facciate A4, imposizione 4-up per {raw_n} pagine A6{pad_msg}).")
    else:
        print(f"[WARN] {MANUAL_HTML.name} non ancora presente; salto imposizione booklet.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
