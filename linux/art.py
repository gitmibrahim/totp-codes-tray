"""Pure-Python pixel-art icon generator matching TotpTray.cs Art class.

Generates crisp monochrome "2FA" tray icons (for light/dark panels) and rounded
badge icons (PNG) with zero external dependencies.
"""

from __future__ import annotations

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


def render_tray_rgba(size: int = 24, light_panel: bool = False) -> bytes:
    """Monochrome '2FA' tray icon on a transparent background."""
    buf = _make_rgba_buffer(size)
    color = (24, 24, 24, 255) if light_panel else (255, 255, 255, 255)
    _draw_label(buf, size, 0, 0, size, size, color)
    return bytes(buf)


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
