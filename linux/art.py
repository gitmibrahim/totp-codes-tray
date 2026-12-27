"""Pure-Python pixel-art icon generator matching TotpTray.cs Art class.

Generates crisp monochrome "2FA" tray icons (for light/dark panels) and rounded
badge icons (PNG) with zero external dependencies.
"""

from __future__ import annotations

import math
import os
import struct
import zlib
from typing import List, Tuple

GLYPHS_3 = [
    ["###", "..#", "###", "#..", "###"],  # 2
    ["###", "#..", "###", "#..", "#.."],  # F
    ["###", "#.#", "###", "#.#", "#.#"],  # A
]

GLYPHS_4 = [
    ["####", "...#", "####", "#...", "####"],  # 2
    ["####", "#...", "####", "#...", "#..."],  # F
    ["####", "#..#", "####", "#..#", "#..#"],  # A
]


def _make_rgba_buffer(size: int) -> bytearray:
    return bytearray(size * size * 4)


def _blend_pixel(
    buf: bytearray, size: int, x: int, y: int, r: int, g: int, b: int, a: int
) -> None:
    if x < 0 or y < 0 or x >= size or y >= size or a <= 0:
        return
    idx = (y * size + x) * 4
    if a == 255 or buf[idx + 3] == 0:
        buf[idx] = r
        buf[idx + 1] = g
        buf[idx + 2] = b
        buf[idx + 3] = a
        return
    sa = a / 255.0
    da = buf[idx + 3] / 255.0
    oa = sa + da * (1.0 - sa)
    if oa <= 0.0:
        return
    buf[idx] = int((r * sa + buf[idx] * da * (1.0 - sa)) / oa)
    buf[idx + 1] = int((g * sa + buf[idx + 1] * da * (1.0 - sa)) / oa)
    buf[idx + 2] = int((b * sa + buf[idx + 2] * da * (1.0 - sa)) / oa)
    buf[idx + 3] = int(min(255, round(oa * 255.0)))


def _fill_rect(
    buf: bytearray,
    size: int,
    x: int,
    y: int,
    w: int,
    h: int,
    color: Tuple[int, int, int, int],
) -> None:
    r, g, b, a = color
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(size, x + w)
    y1 = min(size, y + h)
    for py in range(y0, y1):
        for px in range(x0, x1):
            _blend_pixel(buf, size, px, py, r, g, b, a)


def _draw_label(
    buf: bytearray,
    img_size: int,
    ax: int,
    ay: int,
    aw: int,
    ah: int,
    color: Tuple[int, int, int, int],
) -> None:
    rows = 5
    if aw >= 22:
        glyphs = GLYPHS_3
        gw = 3
        cols = 11
        cw = max(1, aw // cols)
        total_h = min(ah - (2 if ah >= 20 else 0), max(rows, round(cw * rows * 1.65)))
    elif aw >= 14:
        glyphs = GLYPHS_4
        gw = 4
        cols = 14
        cw = 1
        total_h = min(ah - 2, max(10, round(ah * 0.74)))
    else:
        glyphs = GLYPHS_3
        gw = 3
        cols = 11
        cw = 1
        total_h = min(ah, max(5, round(ah * 0.75)))

    base_h = total_h // rows
    rem = total_h % rows
    order = (1, 3, 0, 4, 2)
    rh = [base_h] * rows
    for k in range(rem):
        rh[order[k]] += 1

    used_h = sum(rh)
    x0 = ax + (aw - cols * cw) // 2
    y0 = ay + (ah - used_h) // 2

    for gi, glyph in enumerate(glyphs):
        cy = y0
        for r in range(rows):
            h = rh[r]
            row_str = glyph[r]
            for c in range(gw):
                if row_str[c] == "#":
                    _fill_rect(buf, img_size, x0 + (gi * (gw + 1) + c) * cw, cy, cw, h, color)
            cy += h


def _rounded_rect_alpha(x: float, y: float, size: int, radius: float) -> float:
    """Anti-aliased 2x2 supersampled coverage for a rounded square."""
    samples = (0.25, 0.75)
    lo = radius
    hi = (size - 1) - radius
    r2 = radius * radius
    hits = 0
    for sy in samples:
        py = y + sy - 0.5
        for sx in samples:
            px = x + sx - 0.5
            if px < 0 or py < 0 or px > size - 1 or py > size - 1:
                continue
            cx = min(max(px, lo), hi)
            cy = min(max(py, lo), hi)
            dx = px - cx
            dy = py - cy
            if dx * dx + dy * dy <= r2:
                hits += 1
    return hits / 4.0


def _draw_clipboard(
    buf: bytearray,
    img_size: int,
    ax: int,
    ay: int,
    aw: int,
    ah: int,
    color: Tuple[int, int, int, int],
) -> None:
    """Pixel-aligned monochrome clipboard glyph matching TotpTray.cs and Art.swift."""
    s = min(aw, ah)
    if s < 8:
        return
    ox = ax + (aw - s) // 2
    oy = ay + (ah - s) // 2

    stroke = max(1, round(s / 13.5))
    bw = max(8, round(s * 0.75))
    if (s - bw) % 2 == 1:
        bw -= 1
    bx = ox + (s - bw) // 2
    by = oy + max(stroke + 1, round(s * 0.17))
    bh = s - (by - oy) - (0 if s <= 18 else max(0, round(s * 0.03)))

    clip_w = max(4, round(bw * 0.50))
    if (bw - clip_w) % 2 == 1:
        clip_w += 1
    clip_x = bx + (bw - clip_w) // 2
    clip_h = max(3, round(s * 0.18))
    clip_y = oy + max(1, (by - oy) - max(1, round(s * 0.09)))

    nub_w = max(2, round(clip_w * 0.55))
    if (clip_w - nub_w) % 2 == 1:
        nub_w += 1
    nub_x = clip_x + (clip_w - nub_w) // 2
    nub_h = max(1, clip_y - oy)

    # Board outline
    _fill_rect(buf, img_size, bx, by, bw, stroke, color)
    _fill_rect(buf, img_size, bx, by + bh - stroke, bw, stroke, color)
    _fill_rect(buf, img_size, bx, by, stroke, bh, color)
    _fill_rect(buf, img_size, bx + bw - stroke, by, stroke, bh, color)

    # Clear small side notches on top edge so the clip separates cleanly
    gap = max(1, stroke // 2) if stroke >= 2 else 1
    for py in range(max(0, by), min(img_size, by + stroke)):
        for px in range(max(bx + stroke, clip_x - gap), clip_x):
            if 0 <= px < img_size:
                idx = (py * img_size + px) * 4
                buf[idx] = buf[idx + 1] = buf[idx + 2] = buf[idx + 3] = 0
        for px in range(clip_x + clip_w, min(bx + bw - stroke, clip_x + clip_w + gap)):
            if 0 <= px < img_size:
                idx = (py * img_size + px) * 4
                buf[idx] = buf[idx + 1] = buf[idx + 2] = buf[idx + 3] = 0

    # Solid top clip + raised nub
    _fill_rect(buf, img_size, nub_x, oy, nub_w, nub_h, color)
    _fill_rect(buf, img_size, clip_x, clip_y, clip_w, clip_h, color)

    # Text lines centered vertically inside the board
    pad_x = stroke + max(1, round(s * 0.08))
    lx = bx + pad_x
    lw = (bx + bw - pad_x) - lx
    itop = max(by + stroke, clip_y + clip_h) + max(1, round(s * 0.08))
    ibot = by + bh - stroke - max(1, round(s * 0.08))
    ih = ibot - itop
    lh = stroke
    if lw < 2 or ih < lh:
        return
    if ih >= 3 * lh + 2:
        line_gap = max(1, (ih - 3 * lh) // 2)
        block_h = 3 * lh + 2 * line_gap
        y0 = itop + (ih - block_h) // 2
        lines = [
            (y0, lw),
            (y0 + lh + line_gap, lw),
            (y0 + 2 * (lh + line_gap), max(2, round(lw * 0.65))),
        ]
    elif ih >= 2 * lh + 1:
        line_gap = max(1, ih - 2 * lh)
        y0 = itop + (ih - (2 * lh + line_gap)) // 2
        lines = [
            (y0, lw),
            (y0 + lh + line_gap, max(2, round(lw * 0.70))),
        ]
    else:
        lines = [(itop + (ih - lh) // 2, lw)]
    for ly, w in lines:
        _fill_rect(buf, img_size, lx, ly, w, lh, color)


def _dist_to_segment(px: float, py: float, x0: float, y0: float, x1: float, y1: float) -> float:
    dx = x1 - x0
    dy = y1 - y0
    len2 = dx * dx + dy * dy
    if len2 <= 1e-6:
        return math.hypot(px - x0, py - y0)
    t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / len2))
    return math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))


def _draw_clipboard_check(
    buf: bytearray,
    img_size: int,
    ax: int,
    ay: int,
    aw: int,
    ah: int,
    color: Tuple[int, int, int, int],
) -> None:
    """Pixel-aligned monochrome clipboard glyph with a centered checkmark inside."""
    s = min(aw, ah)
    if s < 8:
        return
    ox = ax + (aw - s) // 2
    oy = ay + (ah - s) // 2

    stroke = max(1, round(s / 13.5))
    bw = max(8, round(s * 0.75))
    if (s - bw) % 2 == 1:
        bw -= 1
    bx = ox + (s - bw) // 2
    by = oy + max(stroke + 1, round(s * 0.17))
    bh = s - (by - oy) - (0 if s <= 18 else max(0, round(s * 0.03)))

    clip_w = max(4, round(bw * 0.50))
    if (bw - clip_w) % 2 == 1:
        clip_w += 1
    clip_x = bx + (bw - clip_w) // 2
    clip_h = max(3, round(s * 0.18))
    clip_y = oy + max(1, (by - oy) - max(1, round(s * 0.09)))

    nub_w = max(2, round(clip_w * 0.55))
    if (clip_w - nub_w) % 2 == 1:
        nub_w += 1
    nub_x = clip_x + (clip_w - nub_w) // 2
    nub_h = max(1, clip_y - oy)

    # Board outline
    _fill_rect(buf, img_size, bx, by, bw, stroke, color)
    _fill_rect(buf, img_size, bx, by + bh - stroke, bw, stroke, color)
    _fill_rect(buf, img_size, bx, by, stroke, bh, color)
    _fill_rect(buf, img_size, bx + bw - stroke, by, stroke, bh, color)

    # Clear small side notches on top edge so the clip separates cleanly
    gap = max(1, stroke // 2) if stroke >= 2 else 1
    for py in range(max(0, by), min(img_size, by + stroke)):
        for px in range(max(bx + stroke, clip_x - gap), clip_x):
            if 0 <= px < img_size:
                idx = (py * img_size + px) * 4
                buf[idx] = buf[idx + 1] = buf[idx + 2] = buf[idx + 3] = 0
        for px in range(clip_x + clip_w, min(bx + bw - stroke, clip_x + clip_w + gap)):
            if 0 <= px < img_size:
                idx = (py * img_size + px) * 4
                buf[idx] = buf[idx + 1] = buf[idx + 2] = buf[idx + 3] = 0

    # Solid top clip + raised nub
    _fill_rect(buf, img_size, nub_x, oy, nub_w, nub_h, color)
    _fill_rect(buf, img_size, clip_x, clip_y, clip_w, clip_h, color)

    # Centered checkmark inside the board cavity (union SDF so corner doesn't double-blend)
    itop = max(by + stroke, clip_y + clip_h)
    ibot = by + bh - stroke
    ileft = bx + stroke
    iright = bx + bw - stroke
    iw = iright - ileft
    ih = ibot - itop
    if iw < 4 or ih < 4:
        return

    x1, y1 = ileft + iw * 0.16, itop + ih * 0.52
    x2, y2 = ileft + iw * 0.42, itop + ih * 0.76
    x3, y3 = ileft + iw * 0.85, itop + ih * 0.22
    rad = max(0.75, s * 0.048)

    y0_i = max(itop, int(math.floor(min(y1, y2, y3) - rad - 1.5)))
    y1_i = min(ibot, int(math.ceil(max(y1, y2, y3) + rad + 1.5)))
    x0_i = max(ileft, int(math.floor(min(x1, x2, x3) - rad - 1.5)))
    x1_i = min(iright, int(math.ceil(max(x1, x2, x3) + rad + 1.5)))
    for y in range(y0_i, y1_i):
        py = y + 0.5
        for x in range(x0_i, x1_i):
            px = x + 0.5
            d = min(
                _dist_to_segment(px, py, x1, y1, x2, y2),
                _dist_to_segment(px, py, x2, y2, x3, y3),
            )
            cov = max(0.0, min(1.0, rad + 0.5 - d))
            if cov > 0.01:
                a = int(min(255, round(color[3] * cov)))
                _blend_pixel(buf, img_size, x, y, color[0], color[1], color[2], a)


def render_clipboard_rgba(size: int = 20, light_panel: bool = True) -> bytes:
    """Monochrome clipboard-with-checkmark icon (black on light, white on dark)."""
    buf = _make_rgba_buffer(size)
    color = (24, 24, 24, 255) if light_panel else (255, 255, 255, 255)
    _draw_clipboard_check(buf, size, 0, 0, size, size, color)
    return bytes(buf)


def render_tray_rgba(size: int = 24, light_panel: bool = False) -> bytes:
    """Monochrome '2FA' tray icon on a transparent background."""
    buf = _make_rgba_buffer(size)
    color = (24, 24, 24, 255) if light_panel else (255, 255, 255, 255)
    _draw_label(buf, size, 0, 0, size, size, color)
    return bytes(buf)


def render_tray_fade_rgba(
    size: int = 24,
    light_panel: bool = False,
    clip_alpha: float = 1.0,
    pulse_t: float | None = None,
) -> bytes:
    """Cross-fade between a pulsing blue clipboard icon (with subtle tinted body
    and soft outer glow) and the monochrome '2FA' tray icon."""
    ca = max(0.0, min(1.0, float(clip_alpha)))
    la = 1.0 - ca
    fg = (24, 24, 24) if light_panel else (255, 255, 255)

    clip_buf = _make_rgba_buffer(size)
    if ca > 0.0:
        _draw_clipboard(clip_buf, size, 0, 0, size, size, (255, 255, 255, 255))
    label_buf = _make_rgba_buffer(size)
    if la > 0.0:
        _draw_label(label_buf, size, 0, 0, size, size, (fg[0], fg[1], fg[2], 255))

    if pulse_t is None:
        out = _make_rgba_buffer(size)
        for i in range(0, len(out), 4):
            a = int(min(255, round(clip_buf[i + 3] * ca + label_buf[i + 3] * la)))
            if a > 0:
                out[i], out[i + 1], out[i + 2], out[i + 3] = fg[0], fg[1], fg[2], a
        return bytes(out)

    # 4 punchy pulses over 3.0s (0.75s each)
    cycles = 4.0
    wave = 0.5 + 0.5 * math.cos(2.0 * math.pi * cycles * float(pulse_t))
    beat = wave ** 0.8

    if light_panel:
        lo, hi = (15, 70, 195), (55, 150, 255)
        fill_col, glow_col = (40, 130, 245), (45, 135, 250)
    else:
        lo, hi = (35, 100, 235), (150, 215, 255)
        fill_col, glow_col = (60, 135, 255), (80, 155, 255)

    cr = lo[0] + (hi[0] - lo[0]) * beat
    cg = lo[1] + (hi[1] - lo[1]) * beat
    cb = lo[2] + (hi[2] - lo[2]) * beat

    clip_strength = ca * (0.76 + 0.24 * beat)
    fill_alpha = ca * (0.14 + 0.30 * beat)
    glow_strength = ca * beat * (0.28 if light_panel else 0.42)

    # Clipboard board interior rect (mirrors _draw_clipboard)
    stroke = max(1, round(size / 13.5))
    bw = max(8, round(size * 0.75))
    if (size - bw) % 2 == 1:
        bw -= 1
    bx = (size - bw) // 2
    by = max(stroke + 1, round(size * 0.17))
    bh = size - by - (0 if size <= 18 else max(0, round(size * 0.03)))

    out = _make_rgba_buffer(size)
    for y in range(size):
        for x in range(size):
            idx = (y * size + x) * 4
            in_board = (bx <= x < bx + bw) and (by <= y < by + bh)

            glow_cov = 0.0
            if not in_board and glow_strength > 0.02:
                max_a = 0
                for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < size and 0 <= ny < size:
                        na = clip_buf[(ny * size + nx) * 4 + 3]
                        if na > max_a:
                            max_a = na
                glow_cov = (max_a / 255.0) * glow_strength

            r = g = b = a = 0.0
            if glow_cov > 0.0:
                r = glow_col[0] * glow_cov
                g = glow_col[1] * glow_cov
                b = glow_col[2] * glow_cov
                a = glow_cov

            if fill_alpha > 0.0 and in_board:
                inv = 1.0 - fill_alpha
                r = fill_col[0] * fill_alpha + r * inv
                g = fill_col[1] * fill_alpha + g * inv
                b = fill_col[2] * fill_alpha + b * inv
                a = fill_alpha + a * inv

            c_a = (clip_buf[idx + 3] / 255.0) * clip_strength
            l_a = (label_buf[idx + 3] / 255.0) * la

            if c_a > 0.0 and l_a > 0.0:
                tot_a = min(1.0, c_a + l_a)
                cl_w = c_a / (c_a + l_a)
                fg_w = l_a / (c_a + l_a)
                mr = cr * cl_w + fg[0] * fg_w
                mg = cg * cl_w + fg[1] * fg_w
                mb = cb * cl_w + fg[2] * fg_w
                inv = 1.0 - tot_a
                r = mr * tot_a + r * inv
                g = mg * tot_a + g * inv
                b = mb * tot_a + b * inv
                a = tot_a + a * inv
            elif c_a > 0.0:
                inv = 1.0 - c_a
                r = cr * c_a + r * inv
                g = cg * c_a + g * inv
                b = cb * c_a + b * inv
                a = c_a + a * inv
            elif l_a > 0.0:
                inv = 1.0 - l_a
                r = fg[0] * l_a + r * inv
                g = fg[1] * l_a + g * inv
                b = fg[2] * l_a + b * inv
                a = l_a + a * inv

            if a > 0.004:
                out[idx] = int(min(255, round(r / a)))
                out[idx + 1] = int(min(255, round(g / a)))
                out[idx + 2] = int(min(255, round(b / a)))
                out[idx + 3] = int(min(255, round(a * 255)))
    return bytes(out)


def render_badge_rgba(size: int = 64) -> bytes:
    """White '2FA' letters on a dark rounded badge (app & desktop icon)."""
    buf = _make_rgba_buffer(size)
    radius = float(max(2, size // 5))
    bg = (22, 26, 40)
    for y in range(size):
        for x in range(size):
            cov = _rounded_rect_alpha(x, y, size, radius)
            if cov > 0.0:
                _blend_pixel(buf, size, x, y, bg[0], bg[1], bg[2], int(round(cov * 255)))
    pad = max(1, size // 8)
    _draw_label(buf, size, pad, pad, size - 2 * pad, size - 2 * pad, (255, 255, 255, 255))
    return bytes(buf)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def encode_png(rgba: bytes, width: int, height: int) -> bytes:
    """Minimal pure-Python RGBA PNG encoder."""
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)  # filter type 0 (None)
        raw.extend(rgba[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), level=6))
        + _png_chunk(b"IEND", b"")
    )


def write_png(path: str, rgba: bytes, size: int) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as f:
        f.write(encode_png(rgba, size, size))


def write_icons(out_dir: str) -> List[str]:
    """Write badge PNGs + light/dark tray icons into out_dir."""
    os.makedirs(out_dir, exist_ok=True)
    written: List[str] = []
    for sz in (16, 24, 32, 48, 64, 128, 256):
        p = os.path.join(out_dir, f"totp-codes-tray-{sz}.png")
        write_png(p, render_badge_rgba(sz), sz)
        written.append(p)
    tray_dark = os.path.join(out_dir, "totp-tray-light-glyph.png")
    tray_light = os.path.join(out_dir, "totp-tray-dark-glyph.png")
    write_png(tray_dark, render_tray_rgba(24, light_panel=False), 24)
    write_png(tray_light, render_tray_rgba(24, light_panel=True), 24)
    written.extend([tray_dark, tray_light])
    return written
