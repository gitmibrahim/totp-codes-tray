"""Pure-Python ISO/IEC 18004 QR code decoder (direct port of QrDecoder in TotpTray.cs).

Includes all 7 glare-resistant thresholding passes, GF(256) Reed-Solomon
(Berlekamp-Massey / Chien / Forney), perspective homography, alignment pattern
refinement, and 5-point majority voting. Zero pip dependencies.

If `zbarimg` is installed on PATH, it can optionally be used as a fast first pass
for file/buffer decoding.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
from typing import List, Optional, Tuple

EC_CODEWORDS_PER_BLOCK = [
    [0,  7, 10, 15, 20, 26, 18, 20, 24, 30, 18, 20, 24, 26, 30, 22, 24, 28, 30, 28, 28, 28, 28, 30, 30, 26, 28, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30],  # L
    [0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26, 26, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28],  # M
    [0, 13, 22, 18, 26, 18, 24, 18, 22, 20, 24, 28, 26, 24, 20, 30, 24, 28, 28, 26, 30, 28, 30, 30, 30, 30, 28, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30],  # Q
    [0, 17, 28, 22, 16, 22, 28, 26, 26, 24, 28, 24, 28, 22, 24, 24, 30, 28, 28, 26, 28, 30, 24, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30],  # H
]

NUM_EC_BLOCKS = [
    [0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4,  4,  4,  4,  4,  6,  6,  6,  6,  7,  8,  8,  9,  9, 10, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 19, 20, 21, 22, 24, 25],  # L
    [0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5,  5,  8,  9,  9, 10, 10, 11, 13, 14, 16, 17, 17, 18, 20, 21, 23, 25, 26, 28, 29, 31, 33, 35, 37, 38, 40, 43, 45, 47, 49],  # M
    [0, 1, 1, 2, 2, 4, 4, 6, 6, 8, 8,  8, 10, 12, 16, 12, 17, 16, 18, 21, 20, 23, 23, 25, 27, 29, 34, 34, 35, 38, 40, 43, 45, 48, 51, 53, 56, 59, 62, 65, 68],  # Q
    [0, 1, 1, 2, 4, 4, 4, 5, 6, 8, 8, 11, 11, 16, 16, 18, 16, 19, 21, 25, 25, 25, 34, 30, 32, 35, 37, 40, 42, 45, 48, 51, 54, 57, 60, 63, 66, 70, 74, 77, 81],  # H
]

ALPHANUMERIC_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_FORMAT_TABLE = [0] * 32

_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]

for _i in range(32):
    _d = _i << 10
    _rem = _d
    for _bit in range(14, 9, -1):
        if (_rem >> _bit) & 1:
            _rem ^= 0x537 << (_bit - 10)
    _FORMAT_TABLE[_i] = (_d | _rem) ^ 0x5412


def _gf_mul(a: int, b: int) -> int:
    return 0 if (a == 0 or b == 0) else _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _gf_div(a: int, b: int) -> int:
    return 0 if a == 0 else _GF_EXP[_GF_LOG[a] + 255 - _GF_LOG[b]]


def rgb_to_grayscale(
    data: bytes, w: int, h: int, channels: int = 4, rowstride: int = 0
) -> bytes:
    """Convert RGB/RGBA pixel buffer to 8-bit grayscale (compositing alpha on white)."""
    stride = rowstride or (w * channels)
    gray = bytearray(w * h)
    for y in range(h):
        ro = y * stride
        do = y * w
        if channels == 4:
            for x in range(w):
                p = ro + x * 4
                r, g, b, a = data[p], data[p + 1], data[p + 2], data[p + 3]
                if a < 255:
                    inv = 255 - a
                    r = (r * a + 255 * inv) >> 8
                    g = (g * a + 255 * inv) >> 8
                    b = (b * a + 255 * inv) >> 8
                gray[do + x] = (r * 77 + g * 150 + b * 29) >> 8
        elif channels == 3:
            for x in range(w):
                p = ro + x * 3
                r, g, b = data[p], data[p + 1], data[p + 2]
                gray[do + x] = (r * 77 + g * 150 + b * 29) >> 8
        else:
            for x in range(w):
                gray[do + x] = data[ro + x * channels]
    return bytes(gray)


def _downscale_gray(gray: bytes, w: int, h: int, nw: int, nh: int) -> bytes:
    out = bytearray(nw * nh)
    sx = w / nw
    sy = h / nh
    for y in range(nh):
        y0 = int(y * sy)
        y1 = min(h, max(y0 + 1, int((y + 1) * sy)))
        for x in range(nw):
            x0 = int(x * sx)
            x1 = min(w, max(x0 + 1, int((x + 1) * sx)))
            total = 0
            cnt = 0
            for yy in range(y0, y1):
                ro = yy * w
                for xx in range(x0, x1):
                    total += gray[ro + xx]
                    cnt += 1
            out[y * nw + x] = total // cnt if cnt else 0
    return bytes(out)


def try_zbarimg_file(image_path: str) -> Optional[str]:
    if not shutil.which("zbarimg"):
        return None
    try:
        proc = subprocess.run(
            ["zbarimg", "--quiet", "--raw", "-Sdisable", "-Sqrcode.enable", image_path],
            capture_output=True,
            text=True,
            timeout=4,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except Exception:
        pass
    return None


def try_zbarimg_gray(gray: bytes, w: int, h: int) -> Optional[str]:
    if not shutil.which("zbarimg"):
        return None
    try:
        with tempfile.NamedTemporaryFile(suffix=".pgm", delete=False) as tf:
            tmp = tf.name
            tf.write(f"P5\n{w} {h}\n255\n".encode("ascii"))
            tf.write(gray)
        try:
            return try_zbarimg_file(tmp)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    except Exception:
        return None


def decode_grayscale(gray: bytes, w: int, h: int, use_zbar: bool = True) -> Optional[str]:
    if not gray or w < 21 or h < 21:
        return None
    if use_zbar:
        z = try_zbarimg_gray(gray, w, h)
        if z:
            return z

    res = _decode_gray_passes(gray, w, h)
    if res is not None:
        return res

    max_dim = max(w, h)
    if max_dim > 1000:
        s = 900.0 / max_dim
        nw = max(21, round(w * s))
        nh = max(21, round(h * s))
        small = _downscale_gray(gray, w, h, nw, nh)
        res = _decode_gray_passes(small, nw, nh)
        if res is not None:
            return res
    return None


def decode_rgba(
    rgba: bytes, w: int, h: int, channels: int = 4, rowstride: int = 0
) -> Optional[str]:
    if not rgba or w < 21 or h < 21:
        return None
    gray = rgb_to_grayscale(rgba, w, h, channels=channels, rowstride=rowstride)
    return decode_grayscale(gray, w, h)


def decode_pixbuf(pixbuf) -> Optional[str]:
    """Decode QR code from a GdkPixbuf.Pixbuf."""
    if pixbuf is None:
        return None
    w = pixbuf.get_width()
    h = pixbuf.get_height()
    if w < 21 or h < 21:
        return None
    n_ch = pixbuf.get_n_channels()
    rs = pixbuf.get_rowstride()
    data = pixbuf.get_pixels()
    return decode_rgba(data, w, h, channels=n_ch, rowstride=rs)


def _decode_gray_passes(gray: bytes, w: int, h: int) -> Optional[str]:
    # 1. Global Otsu
    otsu = _compute_otsu(gray)
    bits = _threshold_global(gray, otsu, False)
    res = _try_decode_binary(bits, w, h)
    if res is not None:
        return res

    # 2. Adaptive local mean
    block = max(15, min(w, h) // 14)
    if (block & 1) == 0:
        block += 1
    integral = _build_integral(gray, w, h)
    bits = _threshold_adaptive(gray, integral, w, h, block, 8, False)
    res = _try_decode_binary(bits, w, h)
    if res is not None:
        return res

    # 3. Tighter glare-resistant adaptive passes
    small_block = max(11, min(w, h) // 24)
    if (small_block & 1) == 0:
        small_block += 1
    for blk, bias in ((small_block, 3), (block, 14), (small_block, 10)):
        bits = _threshold_adaptive(gray, integral, w, h, blk, bias, False)
        res = _try_decode_binary(bits, w, h)
        if res is not None:
            return res

    # 4. Inverted Otsu
    bits = _threshold_global(gray, otsu, True)
    res = _try_decode_binary(bits, w, h)
    if res is not None:
        return res

    # 5. Inverted adaptive
    bits = _threshold_adaptive(gray, integral, w, h, block, 8, True)
    res = _try_decode_binary(bits, w, h)
    if res is not None:
        return res

    # 6. Very low contrast adaptive
    bits = _threshold_adaptive(gray, integral, w, h, max(9, small_block), 1, False)
    res = _try_decode_binary(bits, w, h)
    if res is not None:
        return res

    # 7. Highlight-compressed gamma + adaptive
    lut = bytes(min(255, int(((i / 255.0) ** 2.2) * 255.0)) for i in range(256))
    comp = gray.translate(lut)
    comp_int = _build_integral(comp, w, h)
    bits = _threshold_adaptive(comp, comp_int, w, h, small_block, 3, False)
    return _try_decode_binary(bits, w, h)


def _compute_otsu(gray: bytes) -> int:
    hist = [0] * 256
    for v in gray:
        hist[v] += 1
    total = len(gray)
    total_sum = sum(t * hist[t] for t in range(256))
    sum_b = 0.0
    w_b = 0
    var_max = -1.0
    threshold = 128
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += t * hist[t]
        m_b = sum_b / w_b
        m_f = (total_sum - sum_b) / w_f
        var_between = w_b * w_f * (m_b - m_f) ** 2
        if var_between > var_max:
            var_max = var_between
            threshold = t
    return threshold


def _threshold_global(gray: bytes, thr: int, invert: bool) -> bytearray:
    if invert:
        return bytearray(1 if v > thr else 0 for v in gray)
    return bytearray(1 if v <= thr else 0 for v in gray)


def _build_integral(gray: bytes, w: int, h: int) -> List[int]:
    stride = w + 1
    integral = [0] * (stride * (h + 1))
    for y in range(h):
        row_sum = 0
        prev = y * stride
        cur = (y + 1) * stride
        go = y * w
        for x in range(w):
            row_sum += gray[go + x]
            integral[cur + x + 1] = integral[prev + x + 1] + row_sum
    return integral


def _threshold_adaptive(
    gray: bytes, integral: List[int], w: int, h: int, block: int, bias: int, invert: bool
) -> bytearray:
    r = block // 2
    stride = w + 1
    bits = bytearray(w * h)
    for y in range(h):
        y0 = 0 if y - r < 0 else y - r
        y1 = h - 1 if y + r >= h else y + r
        y0s = y0 * stride
        y1s = (y1 + 1) * stride
        yh = y1 - y0 + 1
        yo = y * w
        for x in range(w):
            x0 = 0 if x - r < 0 else x - r
            x1 = w - 1 if x + r >= w else x + r
            area = (x1 - x0 + 1) * yh
            s = (
                integral[y1s + x1 + 1]
                - integral[y0s + x1 + 1]
                - integral[y1s + x0]
                + integral[y0s + x0]
            )
            mean = s // area
            dark = gray[yo + x] < (mean - bias)
            bits[yo + x] = 0 if (dark if invert else not dark) else 1
    return bits


def _is_finder_ratio(c: List[int]) -> bool:
    total = 0
    for i in range(5):
        if c[i] == 0:
            return False
        total += c[i]
    if total < 7:
        return False
    mod = total / 7.0
    max_var = mod * 0.65
    return (
        abs(mod - c[0]) < max_var
        and abs(mod - c[1]) < max_var
        and abs(3.0 * mod - c[2]) < 3.0 * max_var
        and abs(mod - c[3]) < max_var
        and abs(mod - c[4]) < max_var
    )


def _center_from_end(c: List[int], end: int) -> float:
    return (end - c[4] - c[3]) - c[2] / 2.0


def _cross_check_vertical(
    bits: bytearray, w: int, h: int, start_y: int, cx: int, max_count: int, orig_total: int
) -> float:
    if cx < 0 or cx >= w:
        return -1.0
    c = [0, 0, 0, 0, 0]
    y = start_y
    while y >= 0 and bits[y * w + cx]:
        c[2] += 1
        y -= 1
    if y < 0:
        return -1.0
    while y >= 0 and not bits[y * w + cx] and c[1] <= max_count:
        c[1] += 1
        y -= 1
    if y < 0 or c[1] > max_count:
        return -1.0
    while y >= 0 and bits[y * w + cx] and c[0] <= max_count:
        c[0] += 1
        y -= 1
    if c[0] > max_count:
        return -1.0

    y = start_y + 1
    while y < h and bits[y * w + cx]:
        c[2] += 1
        y += 1
    if y >= h:
        return -1.0
    while y < h and not bits[y * w + cx] and c[3] < max_count:
        c[3] += 1
        y += 1
    if y >= h or c[3] >= max_count:
        return -1.0
    while y < h and bits[y * w + cx] and c[4] < max_count:
        c[4] += 1
        y += 1
    if c[4] >= max_count:
        return -1.0

    total = sum(c)
    if 5 * abs(total - orig_total) >= 2 * orig_total:
        return -1.0
    return _center_from_end(c, y) if _is_finder_ratio(c) else -1.0


def _cross_check_horizontal(
    bits: bytearray, w: int, h: int, start_x: int, cy: int, max_count: int, orig_total: int
) -> float:
    if cy < 0 or cy >= h:
        return -1.0
    ro = cy * w
    c = [0, 0, 0, 0, 0]
    x = start_x
    while x >= 0 and bits[ro + x]:
        c[2] += 1
        x -= 1
    if x < 0:
        return -1.0
    while x >= 0 and not bits[ro + x] and c[1] <= max_count:
        c[1] += 1
        x -= 1
    if x < 0 or c[1] > max_count:
        return -1.0
    while x >= 0 and bits[ro + x] and c[0] <= max_count:
        c[0] += 1
        x -= 1
    if c[0] > max_count:
        return -1.0

    x = start_x + 1
    while x < w and bits[ro + x]:
        c[2] += 1
        x += 1
    if x >= w:
        return -1.0
    while x < w and not bits[ro + x] and c[3] < max_count:
        c[3] += 1
        x += 1
    if x >= w or c[3] >= max_count:
        return -1.0
    while x < w and bits[ro + x] and c[4] < max_count:
        c[4] += 1
        x += 1
    if c[4] >= max_count:
        return -1.0

    total = sum(c)
    if 5 * abs(total - orig_total) >= 2 * orig_total:
        return -1.0
    return _center_from_end(c, x) if _is_finder_ratio(c) else -1.0


def _cross_check_diagonal(bits: bytearray, w: int, h: int, cx: int, cy: int) -> bool:
    c = [0, 0, 0, 0, 0]
    i = 0
    while cy - i >= 0 and cx - i >= 0 and bits[(cy - i) * w + (cx - i)]:
        c[2] += 1
        i += 1
    if c[2] == 0:
        return False
    while cy - i >= 0 and cx - i >= 0 and not bits[(cy - i) * w + (cx - i)]:
        c[1] += 1
        i += 1
    if c[1] == 0:
        return False
    while cy - i >= 0 and cx - i >= 0 and bits[(cy - i) * w + (cx - i)]:
        c[0] += 1
        i += 1
    if c[0] == 0:
        return False

    i = 1
    while cy + i < h and cx + i < w and bits[(cy + i) * w + (cx + i)]:
        c[2] += 1
        i += 1
    while cy + i < h and cx + i < w and not bits[(cy + i) * w + (cx + i)]:
        c[3] += 1
        i += 1
    if c[3] == 0:
        return False
    while cy + i < h and cx + i < w and bits[(cy + i) * w + (cx + i)]:
        c[4] += 1
        i += 1
    if c[4] == 0:
        return False
    return _is_finder_ratio(c)


def _try_add_finder(
    found: List[List[float]], bits: bytearray, w: int, h: int, c: List[int], end_x: int, y: int
) -> None:
    total = sum(c)
    cx = _center_from_end(c, end_x)
    cy = _cross_check_vertical(bits, w, h, y, int(cx), c[2], total)
    if cy < 0:
        return
    cx = _cross_check_horizontal(bits, w, h, int(cx), int(cy), c[2], total)
    if cx < 0:
        return
    if not _cross_check_diagonal(bits, w, h, int(cx), int(cy)):
        return

    mod_size = total / 7.0
    for f in found:
        if (
            abs(f[0] - cx) < mod_size * 2.5
            and abs(f[1] - cy) < mod_size * 2.5
            and abs(f[2] - mod_size) <= max(1.0, f[2] * 0.6)
        ):
            n = f[3] + 1
            f[0] = (f[0] * f[3] + cx) / n
            f[1] = (f[1] * f[3] + cy) / n
            f[2] = (f[2] * f[3] + mod_size) / n
            f[3] = n
            return
    found.append([cx, cy, mod_size, 1])


def _find_patterns(bits: bytearray, w: int, h: int) -> List[List[float]]:
    found: List[List[float]] = []
    skip = max(1, min(w, h) // 200)
    for y in range(0, h, skip):
        c = [0, 0, 0, 0, 0]
        state = 0
        ro = y * w
        for x in range(w):
            if bits[ro + x]:
                if state & 1:
                    state += 1
                c[state] += 1
            else:
                if (state & 1) == 0:
                    if state == 4:
                        if _is_finder_ratio(c):
                            _try_add_finder(found, bits, w, h, c, x, y)
                            c = [0, 0, 0, 0, 0]
                            state = 0
                        else:
                            c = [c[2], c[3], c[4], 1, 0]
                            state = 3
                    else:
                        state += 1
                        c[state] += 1
                else:
                    c[state] += 1
        if state == 4 and _is_finder_ratio(c):
            _try_add_finder(found, bits, w, h, c, w, y)
    found.sort(key=lambda f: f[3], reverse=True)
    return found


def _dist(a: List[float], b: List[float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _try_decode_binary(bits: bytearray, w: int, h: int) -> Optional[str]:
    finders = _find_patterns(bits, w, h)
    if len(finders) < 3:
        return None
    limit = min(len(finders), 12)
    for i in range(limit - 2):
        for j in range(i + 1, limit - 1):
            for k in range(j + 1, limit):
                p0, p1, p2 = finders[i], finders[j], finders[k]
                max_s = max(p0[2], p1[2], p2[2])
                min_s = min(p0[2], p1[2], p2[2])
                if max_s > min_s * 1.8:
                    continue
                res = _try_decode_triple(bits, w, h, p0, p1, p2)
                if res is not None:
                    return res
    return None


def _try_decode_triple(
    bits: bytearray, w: int, h: int, a: List[float], b: List[float], c: List[float]
) -> Optional[str]:
    dab, dbc, dac = _dist(a, b), _dist(b, c), _dist(a, c)
    if dbc >= dab and dbc >= dac:
        tl, pa, pb = a, b, c
    elif dac >= dab and dac >= dbc:
        tl, pa, pb = b, a, c
    else:
        tl, pa, pb = c, a, b

    cross = (pa[0] - tl[0]) * (pb[1] - tl[1]) - (pa[1] - tl[1]) * (pb[0] - tl[0])
    tr, bl = (pb, pa) if cross < 0 else (pa, pb)

    mod_size = (tl[2] + tr[2] + bl[2]) / 3.0
    d_top, d_left = _dist(tl, tr), _dist(tl, bl)
    if d_top < mod_size * 10 or d_left < mod_size * 10:
        return None

    est_dim = round(((d_top / mod_size) + (d_left / mod_size)) / 2.0) + 7
    rem = est_dim & 3
    if rem == 0:
        est_dim += 1
    elif rem == 2:
        est_dim -= 1
    elif rem == 3:
        est_dim += 2
    est_dim = max(21, min(177, est_dim))

    for dim in (est_dim, est_dim - 4, est_dim + 4):
        if dim < 21 or dim > 177 or ((dim - 17) & 3) != 0:
            continue
        version = (dim - 17) // 4
        est_brx = tr[0] - tl[0] + bl[0]
        est_bry = tr[1] - tl[1] + bl[1]

        if version >= 2:
            ratio = 1.0 - 3.0 / (dim - 7)
            est_ax = tl[0] + ratio * (est_brx - tl[0])
            est_ay = tl[1] + ratio * (est_bry - tl[1])
            al = _find_alignment(bits, w, h, est_ax, est_ay, mod_size)
            if al is not None:
                mat = _compute_homography(
                    3.5, 3.5, dim - 3.5, 3.5, dim - 6.5, dim - 6.5, 3.5, dim - 3.5,
                    tl[0], tl[1], tr[0], tr[1], al[0], al[1], bl[0], bl[1],
                )
                if mat is not None:
                    r1 = _sample_and_decode(bits, w, h, dim, mat)
                    if r1 is not None:
                        return r1

        affine = _compute_homography(
            3.5, 3.5, dim - 3.5, 3.5, dim - 3.5, dim - 3.5, 3.5, dim - 3.5,
            tl[0], tl[1], tr[0], tr[1], est_brx, est_bry, bl[0], bl[1],
        )
        if affine is not None:
            r2 = _sample_and_decode(bits, w, h, dim, affine)
            if r2 is not None:
                return r2
    return None


def _is_align_ratio(c: List[int], mod_size: float) -> bool:
    if c[0] == 0 or c[1] == 0 or c[2] == 0:
        return False
    max_var = mod_size * 0.7
    return (
        abs(c[0] - mod_size) < max_var
        and abs(c[1] - mod_size) < max_var
        and abs(c[2] - mod_size) < max_var
    )


def _cross_check_align_y(
    bits: bytearray, w: int, h: int, start_y: int, cx: int, max_count: int, mod_size: float
) -> float:
    if cx < 0 or cx >= w:
        return -1.0
    c = [0, 0, 0]
    y = start_y
    while y >= 0 and bits[y * w + cx] and c[1] <= max_count:
        c[1] += 1
        y -= 1
    if y < 0 or c[1] > max_count:
        return -1.0
    while y >= 0 and not bits[y * w + cx] and c[0] <= max_count:
        c[0] += 1
        y -= 1
    if c[0] > max_count:
        return -1.0
    y = start_y + 1
    while y < h and bits[y * w + cx] and c[1] <= max_count:
        c[1] += 1
        y += 1
    if y >= h or c[1] > max_count:
        return -1.0
    while y < h and not bits[y * w + cx] and c[2] <= max_count:
        c[2] += 1
        y += 1
    if c[2] > max_count:
        return -1.0
    return (y - c[2] - c[1] / 2.0) if _is_align_ratio(c, mod_size) else -1.0


def _find_alignment(
    bits: bytearray, w: int, h: int, cx: float, cy: float, mod_size: float
) -> Optional[Tuple[float, float]]:
    radius = int(max(6.0, mod_size * 5.0))
    x0 = max(0, int(cx) - radius)
    x1 = min(w - 1, int(cx) + radius)
    y0 = max(0, int(cy) - radius)
    y1 = min(h - 1, int(cy) + radius)
    max_count = int(max(4.0, mod_size * 3.0))

    best_dist = float("inf")
    best: Optional[Tuple[float, float]] = None
    for y in range(y0, y1 + 1):
        c = [0, 0, 0]
        state = 0
        ro = y * w
        for x in range(x0, x1 + 1):
            if bits[ro + x]:
                if state == 0:
                    c[0] += 1
                elif state == 1:
                    state = 2
                    c[2] += 1
                else:
                    c[2] += 1
            else:
                if state == 0:
                    if c[0] > 0:
                        state = 1
                        c[1] += 1
                elif state == 1:
                    c[1] += 1
                else:
                    if _is_align_ratio(c, mod_size):
                        cand_x = x - c[2] - c[1] / 2.0
                        cand_y = _cross_check_align_y(
                            bits, w, h, y, int(cand_x), max_count, mod_size
                        )
                        if cand_y >= 0:
                            d = (cand_x - cx) ** 2 + (cand_y - cy) ** 2
                            if d < best_dist:
                                best_dist = d
                                best = (cand_x, cand_y)
                    c = [c[2], 1, 0]
                    state = 1
    return best


def _square_to_quad(
    x0: float, y0: float, x1: float, y1: float,
    x2: float, y2: float, x3: float, y3: float,
) -> Optional[List[float]]:
    dx3 = x0 - x1 + x2 - x3
    dy3 = y0 - y1 + y2 - y3
    if abs(dx3) < 1e-6 and abs(dy3) < 1e-6:
        return [x1 - x0, y1 - y0, 0.0, x2 - x1, y2 - y1, 0.0, x0, y0, 1.0]
    dx1, dx2 = x1 - x2, x3 - x2
    dy1, dy2 = y1 - y2, y3 - y2
    denom = dx1 * dy2 - dx2 * dy1
    if abs(denom) < 1e-8:
        return None
    a13 = (dx3 * dy2 - dx2 * dy3) / denom
    a23 = (dx1 * dy3 - dx3 * dy1) / denom
    return [
        x1 - x0 + a13 * x1, y1 - y0 + a13 * y1, a13,
        x3 - x0 + a23 * x3, y3 - y0 + a23 * y3, a23,
        x0, y0, 1.0,
    ]


def _adjoint(m: List[float]) -> List[float]:
    return [
        m[4]*m[8]-m[5]*m[7], m[2]*m[7]-m[1]*m[8], m[1]*m[5]-m[2]*m[4],
        m[5]*m[6]-m[3]*m[8], m[0]*m[8]-m[2]*m[6], m[2]*m[3]-m[0]*m[5],
        m[3]*m[7]-m[4]*m[6], m[1]*m[6]-m[0]*m[7], m[0]*m[4]-m[1]*m[3],
    ]


def _mul_mat(a: List[float], b: List[float]) -> List[float]:
    return [
        a[0]*b[0]+a[1]*b[3]+a[2]*b[6], a[0]*b[1]+a[1]*b[4]+a[2]*b[7], a[0]*b[2]+a[1]*b[5]+a[2]*b[8],
        a[3]*b[0]+a[4]*b[3]+a[5]*b[6], a[3]*b[1]+a[4]*b[4]+a[5]*b[7], a[3]*b[2]+a[4]*b[5]+a[5]*b[8],
        a[6]*b[0]+a[7]*b[3]+a[8]*b[6], a[6]*b[1]+a[7]*b[4]+a[8]*b[7], a[6]*b[2]+a[7]*b[5]+a[8]*b[8],
    ]


def _compute_homography(
    x0: float, y0: float, x1: float, y1: float,
    x2: float, y2: float, x3: float, y3: float,
    u0: float, v0: float, u1: float, v1: float,
    u2: float, v2: float, u3: float, v3: float,
) -> Optional[List[float]]:
    s2q = _square_to_quad(x0, y0, x1, y1, x2, y2, x3, y3)
    q2d = _square_to_quad(u0, v0, u1, v1, u2, v2, u3, v3)
    if s2q is None or q2d is None:
        return None
    return _mul_mat(_adjoint(s2q), q2d)


def _sample_and_decode(
    img: bytearray, w: int, h: int, dim: int, mat: List[float]
) -> Optional[str]:
    grid = [[0] * dim for _ in range(dim)]
    m0, m1, m2, m3, m4, m5, m6, m7, m8 = mat
    for y in range(dim):
        sy = y + 0.5
        row = grid[y]
        for x in range(dim):
            sx = x + 0.5
            denom = m2 * sx + m5 * sy + m8
            if abs(denom) < 1e-8:
                return None
            ix = math.floor((m0 * sx + m3 * sy + m6) / denom)
            iy = math.floor((m1 * sx + m4 * sy + m7) / denom)
            if ix < 0 or iy < 0 or ix >= w or iy >= h:
                return None
            row[x] = img[iy * w + ix]

    res = _decode_matrix(grid, dim)
    if res is not None:
        return res

    # Fallback: 5-point majority vote per module
    offsets = ((0.0, 0.0), (-0.22, 0.0), (0.22, 0.0), (0.0, -0.22), (0.0, 0.22))
    for y in range(dim):
        row = grid[y]
        for x in range(dim):
            dark = 0
            for ox, oy in offsets:
                sx = x + 0.5 + ox
                sy = y + 0.5 + oy
                denom = m2 * sx + m5 * sy + m8
                if abs(denom) < 1e-8:
                    return None
                ix = math.floor((m0 * sx + m3 * sy + m6) / denom)
                iy = math.floor((m1 * sx + m4 * sy + m7) / denom)
                if 0 <= ix < w and 0 <= iy < h and img[iy * w + ix]:
                    dark += 1
            row[x] = 1 if dark >= 3 else 0
    return _decode_matrix(grid, dim)


def _read_format_info(g: List[List[int]], dim: int) -> Tuple[int, int, int]:
    f1 = 0
    for x in range(6):
        f1 = (f1 << 1) | g[8][x]
    f1 = (f1 << 1) | g[8][7]
    f1 = (f1 << 1) | g[8][8]
    f1 = (f1 << 1) | g[7][8]
    for y in range(5, -1, -1):
        f1 = (f1 << 1) | g[y][8]

    f2 = 0
    for y in range(dim - 1, dim - 8, -1):
        f2 = (f2 << 1) | g[y][8]
    for x in range(dim - 8, dim):
        f2 = (f2 << 1) | g[8][x]

    best_idx = -1
    best_dist = 4
    for i in range(32):
        d1 = (f1 ^ _FORMAT_TABLE[i]).bit_count()
        if d1 < best_dist:
            best_dist = d1
            best_idx = i
        d2 = (f2 ^ _FORMAT_TABLE[i]).bit_count()
        if d2 < best_dist:
            best_dist = d2
            best_idx = i
    if best_idx < 0:
        return -1, 0, 0

    raw_ec = (best_idx >> 3) & 3
    if raw_ec == 1:
        ecl = 0
    elif raw_ec == 0:
        ecl = 1
    elif raw_ec == 3:
        ecl = 2
    else:
        ecl = 3
    return best_idx, ecl, best_idx & 7


def _alignment_positions(ver: int) -> List[int]:
    if ver == 1:
        return []
    num_align = ver // 7 + 2
    size = ver * 4 + 17
    step = 26 if ver == 32 else ((ver * 4 + num_align * 2 + 1) // (num_align * 2 - 2) * 2)
    res = [0] * num_align
    res[0] = 6
    pos = size - 7
    for i in range(num_align - 1, 0, -1):
        res[i] = pos
        pos -= step
    return res


def _function_mask(ver: int, dim: int) -> List[List[bool]]:
    fn = [[False] * dim for _ in range(dim)]
    for y in range(9):
        for x in range(9):
            fn[y][x] = True
    for y in range(9):
        for x in range(dim - 8, dim):
            fn[y][x] = True
    for y in range(dim - 8, dim):
        for x in range(9):
            fn[y][x] = True
    for i in range(dim):
        fn[6][i] = True
        fn[i][6] = True
    align = _alignment_positions(ver)
    last = len(align) - 1
    for i, cy in enumerate(align):
        for j, cx in enumerate(align):
            if (i == 0 and j == 0) or (i == 0 and j == last) or (i == last and j == 0):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    fn[cy + dy][cx + dx] = True
    if ver >= 7:
        for i in range(6):
            for j in range(3):
                fn[i][dim - 11 + j] = True
                fn[dim - 11 + j][i] = True
    return fn


def _mask_bit(mask: int, r: int, c: int) -> int:
    if mask == 0:
        return 1 if ((r + c) & 1) == 0 else 0
    if mask == 1:
        return 1 if (r & 1) == 0 else 0
    if mask == 2:
        return 1 if (c % 3) == 0 else 0
    if mask == 3:
        return 1 if ((r + c) % 3) == 0 else 0
    if mask == 4:
        return 1 if (((r // 2) + (c // 3)) & 1) == 0 else 0
    if mask == 5:
        return 1 if ((r * c) % 2 + (r * c) % 3) == 0 else 0
    if mask == 6:
        return 1 if (((r * c) % 2 + (r * c) % 3) & 1) == 0 else 0
    if mask == 7:
        return 1 if (((r + c) % 2 + (r * c) % 3) & 1) == 0 else 0
    return 0


def _num_raw_data_modules(ver: int) -> int:
    result = (16 * ver + 128) * ver + 64
    if ver >= 2:
        num_align = ver // 7 + 2
        result -= (25 * num_align - 10) * num_align - 55
        if ver >= 7:
            result -= 36
    return result


def _decode_matrix(grid: List[List[int]], dim: int) -> Optional[str]:
    ver = (dim - 17) // 4
    if ver < 1 or ver > 40:
        return None
    fmt_idx, ecl, mask = _read_format_info(grid, dim)
    if fmt_idx < 0:
        return None

    is_fn = _function_mask(ver, dim)
    raw_codewords = _num_raw_data_modules(ver) // 8
    raw = bytearray(raw_codewords)

    byte_idx = 0
    bit_count = 0
    cur_byte = 0
    up = True
    right = dim - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(dim):
            y = (dim - 1 - vert) if up else vert
            for j in range(2):
                x = right - j
                if is_fn[y][x]:
                    continue
                bit = grid[y][x] ^ _mask_bit(mask, y, x)
                cur_byte = (cur_byte << 1) | bit
                bit_count += 1
                if bit_count == 8:
                    if byte_idx < raw_codewords:
                        raw[byte_idx] = cur_byte
                        byte_idx += 1
                    bit_count = 0
                    cur_byte = 0
        up = not up
        right -= 2

    num_blocks = NUM_EC_BLOCKS[ecl][ver]
    ec_len = EC_CODEWORDS_PER_BLOCK[ecl][ver]
    num_short = num_blocks - (raw_codewords % num_blocks)
    short_data_len = (raw_codewords // num_blocks) - ec_len

    data_lens = [short_data_len + (0 if i < num_short else 1) for i in range(num_blocks)]
    blocks = [bytearray(data_lens[i] + ec_len) for i in range(num_blocks)]

    pos = 0
    for j in range(short_data_len + 1):
        for i in range(num_blocks):
            if j < data_lens[i]:
                blocks[i][j] = raw[pos]
                pos += 1
    for j in range(ec_len):
        for i in range(num_blocks):
            blocks[i][data_lens[i] + j] = raw[pos]
            pos += 1

    data = bytearray()
    for i in range(num_blocks):
        if not _rs_correct(blocks[i], ec_len):
            return None
        data.extend(blocks[i][: data_lens[i]])

    return _parse_bit_stream(bytes(data), ver)


def _rs_correct(codeword: bytearray, ec_len: int) -> bool:
    n = len(codeword)
    syn = [0] * ec_len
    has_error = False
    for i in range(ec_len):
        val = 0
        alpha = _GF_EXP[i]
        for b in codeword:
            val = _gf_mul(val, alpha) ^ b
        syn[i] = val
        if val != 0:
            has_error = True
    if not has_error:
        return True

    # Berlekamp-Massey
    C = [0] * (ec_len + 1)
    B = [0] * (ec_len + 1)
    C[0] = 1
    B[0] = 1
    L = 0
    m = 1
    b_val = 1
    for step in range(ec_len):
        d = syn[step]
        for i in range(1, L + 1):
            d ^= _gf_mul(C[i], syn[step - i])
        if d == 0:
            m += 1
        else:
            T = list(C)
            coef = _gf_div(d, b_val)
            for i in range(ec_len + 1 - m):
                C[i + m] ^= _gf_mul(coef, B[i])
            if 2 * L <= step:
                L = step + 1 - L
                B = T
                b_val = d
                m = 1
            else:
                m += 1
    if L > ec_len // 2:
        return False

    # Chien search
    err_pos = []
    for i in range(n):
        x_inv = _GF_EXP[(255 - (i % 255)) % 255]
        ev = 0
        xp = 1
        for j in range(L + 1):
            ev ^= _gf_mul(C[j], xp)
            xp = _gf_mul(xp, x_inv)
        if ev == 0:
            err_pos.append(i)
    if len(err_pos) != L:
        return False

    # Error evaluator Omega(x)
    omega = [0] * ec_len
    for i in range(ec_len):
        s = 0
        for j in range(min(L, i) + 1):
            s ^= _gf_mul(syn[i - j], C[j])
        omega[i] = s

    # Forney's algorithm
    for p in err_pos:
        x_inv = _GF_EXP[(255 - (p % 255)) % 255]
        x = _GF_EXP[p % 255]
        num = 0
        xp = 1
        for j in range(ec_len):
            num ^= _gf_mul(omega[j], xp)
            xp = _gf_mul(xp, x_inv)
        den = 0
        x_inv2 = _gf_mul(x_inv, x_inv)
        xp = 1
        for j in range(1, L + 1, 2):
            den ^= _gf_mul(C[j], xp)
            xp = _gf_mul(xp, x_inv2)
        if den == 0:
            return False
        mag = _gf_mul(x, _gf_div(num, den))
        codeword[n - 1 - p] ^= mag

    # Verify syndromes
    for i in range(ec_len):
        val = 0
        alpha = _GF_EXP[i]
        for b in codeword:
            val = _gf_mul(val, alpha) ^ b
        if val != 0:
            return False
    return True


class _BitReader:
    def __init__(self, data: bytes):
        self._data = data
        self._pos = 0
        self._total = len(data) * 8

    @property
    def remaining(self) -> int:
        return self._total - self._pos

    def read(self, count: int) -> int:
        if self._pos + count > self._total:
            return -1
        v = 0
        for _ in range(count):
            v = (v << 1) | ((self._data[self._pos >> 3] >> (7 - (self._pos & 7))) & 1)
            self._pos += 1
        return v


def _parse_bit_stream(data: bytes, ver: int) -> Optional[str]:
    br = _BitReader(data)
    out: List[str] = []
    while br.remaining >= 4:
        mode = br.read(4)
        if mode == 0:
            break
        if mode == 7:  # ECI
            b1 = br.read(8)
            if b1 < 0:
                break
            if b1 & 0x80:
                if (b1 & 0xC0) == 0x80:
                    br.read(8)
                elif (b1 & 0xE0) == 0xC0:
                    br.read(16)
        elif mode == 3:  # structured append
            br.read(16)
        elif mode == 1:  # Numeric
            cc = 10 if ver <= 9 else (12 if ver <= 26 else 14)
            cnt = br.read(cc)
            if cnt < 0:
                return None
            while cnt >= 3:
                v = br.read(10)
                if v < 0 or v >= 1000:
                    return None
                out.append(f"{v:03d}")
                cnt -= 3
            if cnt == 2:
                v = br.read(7)
                if v < 0 or v >= 100:
                    return None
                out.append(f"{v:02d}")
            elif cnt == 1:
                v = br.read(4)
                if v < 0 or v >= 10:
                    return None
                out.append(str(v))
        elif mode == 2:  # Alphanumeric
            cc = 9 if ver <= 9 else (11 if ver <= 26 else 13)
            cnt = br.read(cc)
            if cnt < 0:
                return None
            while cnt >= 2:
                v = br.read(11)
                if v < 0 or v >= 45 * 45:
                    return None
                out.append(ALPHANUMERIC_CHARS[v // 45])
                out.append(ALPHANUMERIC_CHARS[v % 45])
                cnt -= 2
            if cnt == 1:
                v = br.read(6)
                if v < 0 or v >= 45:
                    return None
                out.append(ALPHANUMERIC_CHARS[v])
        elif mode == 4:  # Byte (UTF-8)
            cc = 8 if ver <= 9 else 16
            cnt = br.read(cc)
            if cnt < 0 or cnt * 8 > br.remaining:
                return None
            buf = bytearray(cnt)
            for i in range(cnt):
                b = br.read(8)
                if b < 0:
                    return None
                buf[i] = b
            out.append(buf.decode("utf-8", errors="replace"))
        elif mode == 8:  # Kanji (skip safely)
            cc = 8 if ver <= 9 else (10 if ver <= 26 else 12)
            cnt = br.read(cc)
            if cnt < 0 or cnt * 13 > br.remaining:
                return None
            for _ in range(cnt):
                br.read(13)
        else:
            return None
    res = "".join(out)
    return res if res else None
