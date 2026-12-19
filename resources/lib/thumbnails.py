"""Dual-team matchup thumbnail generator with Pillow and pure-Python PNG fallback."""

import concurrent.futures
import hashlib
import io
import math
import os
import struct
import threading
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .formatting import ordered_team_logos
from .models import MatchedEventChannel

try:
    from PIL import Image, ImageDraw

    PIL_AVAILABLE = True
except ImportError:
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore
    PIL_AVAILABLE = False

CANVAS_WIDTH = 512
CANVAS_HEIGHT = 288
BADGE_BOX_SIZE = 188
LEFT_CENTER_X = 132
RIGHT_CENTER_X = 380
CENTER_Y = CANVAS_HEIGHT // 2
STYLE_VERSION = "v1"
MAX_DOWNLOAD_BYTES = 8 * 1024 * 1024
BADGE_CACHE_TTL_SECONDS = 14 * 24 * 3600
MATCHUP_RETENTION_SECONDS = 7 * 24 * 3600

DEFAULT_IMAGE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Kodi SportsDB Live Sports PVR/2.1)",
    "Accept": "image/png,image/webp,image/jpeg,image/*,*/*;q=0.8",
}

# Crisp 7x9 pixel glyphs for pure-Python fallback "VS" emblem (scaled 2x -> 14x18 each)
_GLYPH_V = [
    "1100011",
    "1100011",
    "1100011",
    "0110110",
    "0110110",
    "0011100",
    "0011100",
    "0001000",
    "0001000",
]

_GLYPH_S = [
    "0111110",
    "1100011",
    "1100000",
    "0111100",
    "0001110",
    "0000011",
    "0000011",
    "1100011",
    "0111110",
]


def default_download_image(url: str, timeout: int = 8) -> bytes:
    """Download an image URL over HTTP(S) with a strict byte and time limit."""
    req = urllib.request.Request(url, headers=DEFAULT_IMAGE_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(MAX_DOWNLOAD_BYTES + 1)
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise ValueError("Image exceeds maximum allowed size")
    return data


# ---------------------------------------------------------------------------
# Pure-Python PNG decoder, bilinear resizer, alpha compositor, and PNG encoder
# ---------------------------------------------------------------------------


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _decode_png_rgba(data: bytes) -> Optional[Tuple[int, int, bytearray]]:
    """Decode a non-interlaced 8/16-bit PNG byte stream into (width, height, RGBA bytearray)."""
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None

    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    palette: List[Tuple[int, int, int]] = []
    trns: bytes = b""
    idat_parts: List[bytes] = []

    while pos + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[pos : pos + 8])
        pos += 8
        if pos + length + 4 > len(data):
            return None
        chunk = data[pos : pos + length]
        pos += length + 4  # skip CRC

        if ctype == b"IHDR":
            if length != 13:
                return None
            width, height, bit_depth, color_type, comp, flt, interlace = struct.unpack(
                ">IIBBBBB", chunk
            )
            if comp != 0 or flt != 0 or interlace != 0:
                return None
            if bit_depth not in (8, 16) or color_type not in (0, 2, 3, 4, 6):
                return None
            if width <= 0 or height <= 0 or width * height > 25_000_000:
                return None
        elif ctype == b"PLTE":
            palette = [
                (chunk[i], chunk[i + 1], chunk[i + 2])
                for i in range(0, len(chunk) - 2, 3)
            ]
        elif ctype == b"tRNS":
            trns = chunk
        elif ctype == b"IDAT":
            idat_parts.append(chunk)
        elif ctype == b"IEND":
            break

    if width <= 0 or height <= 0 or not idat_parts:
        return None

    channels_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    channels = channels_map[color_type]
    bytes_per_sample = 2 if bit_depth == 16 else 1
    bpp = channels * bytes_per_sample
    stride = width * bpp

    try:
        raw = zlib.decompress(b"".join(idat_parts))
    except zlib.error:
        return None

    if len(raw) < height * (stride + 1):
        return None

    prev_line = bytearray(stride)
    rgba = bytearray(width * height * 4)

    # Pre-parse tRNS transparency values for color types 0 and 2
    trns_gray: Optional[int] = None
    trns_rgb: Optional[Tuple[int, int, int]] = None
    if color_type == 0 and len(trns) >= 2:
        val = struct.unpack(">H", trns[:2])[0]
        trns_gray = (val >> 8) if bit_depth == 16 else (val & 0xFF)
    elif color_type == 2 and len(trns) >= 6:
        r0, g0, b0 = struct.unpack(">HHH", trns[:6])
        if bit_depth == 16:
            trns_rgb = (r0 >> 8, g0 >> 8, b0 >> 8)
        else:
            trns_rgb = (r0 & 0xFF, g0 & 0xFF, b0 & 0xFF)

    in_pos = 0
    out_pos = 0
    for _y in range(height):
        flt_type = raw[in_pos]
        in_pos += 1
        scan = bytearray(raw[in_pos : in_pos + stride])
        in_pos += stride

        if flt_type == 0:
            pass
        elif flt_type == 1:
            for i in range(bpp, stride):
                scan[i] = (scan[i] + scan[i - bpp]) & 0xFF
        elif flt_type == 2:
            for i in range(stride):
                scan[i] = (scan[i] + prev_line[i]) & 0xFF
        elif flt_type == 3:
            for i in range(stride):
                a = scan[i - bpp] if i >= bpp else 0
                b = prev_line[i]
                scan[i] = (scan[i] + ((a + b) >> 1)) & 0xFF
        elif flt_type == 4:
            for i in range(stride):
                a = scan[i - bpp] if i >= bpp else 0
                b = prev_line[i]
                c = prev_line[i - bpp] if i >= bpp else 0
                scan[i] = (scan[i] + _paeth_predictor(a, b, c)) & 0xFF
        else:
            return None

        prev_line = scan

        if color_type == 6 and bit_depth == 8:
            rgba[out_pos : out_pos + stride] = scan
            out_pos += stride
        elif color_type == 6 and bit_depth == 16:
            for x in range(0, stride, 8):
                rgba[out_pos] = scan[x]
                rgba[out_pos + 1] = scan[x + 2]
                rgba[out_pos + 2] = scan[x + 4]
                rgba[out_pos + 3] = scan[x + 6]
                out_pos += 4
        elif color_type == 2:
            step = 6 if bit_depth == 16 else 3
            for x in range(0, stride, step):
                r = scan[x]
                g = scan[x + bytes_per_sample]
                b = scan[x + 2 * bytes_per_sample]
                a = 0 if (trns_rgb is not None and (r, g, b) == trns_rgb) else 255
                rgba[out_pos] = r
                rgba[out_pos + 1] = g
                rgba[out_pos + 2] = b
                rgba[out_pos + 3] = a
                out_pos += 4
        elif color_type == 3:
            if not palette:
                return None
            p_len = len(palette)
            t_len = len(trns)
            for idx in scan:
                if idx < p_len:
                    r, g, b = palette[idx]
                else:
                    r = g = b = 0
                a = trns[idx] if idx < t_len else 255
                rgba[out_pos] = r
                rgba[out_pos + 1] = g
                rgba[out_pos + 2] = b
                rgba[out_pos + 3] = a
                out_pos += 4
        elif color_type == 0:
            for x in range(0, stride, bytes_per_sample):
                g = scan[x]
                a = 0 if (trns_gray is not None and g == trns_gray) else 255
                rgba[out_pos] = g
                rgba[out_pos + 1] = g
                rgba[out_pos + 2] = g
                rgba[out_pos + 3] = a
                out_pos += 4
        elif color_type == 4:
            step = 4 if bit_depth == 16 else 2
            for x in range(0, stride, step):
                g = scan[x]
                a = scan[x + bytes_per_sample]
                rgba[out_pos] = g
                rgba[out_pos + 1] = g
                rgba[out_pos + 2] = g
                rgba[out_pos + 3] = a
                out_pos += 4

    return width, height, rgba


def _png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + chunk_type + payload + struct.pack(">I", crc)


def _encode_png_rgba(rgba: bytes, width: int, height: int) -> bytes:
    """Encode an RGBA buffer into a valid PNG byte string."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    stride = width * 4
    rows = bytearray((stride + 1) * height)
    dst = 0
    src = 0
    for _y in range(height):
        rows[dst] = 0  # filter type: None
        rows[dst + 1 : dst + 1 + stride] = rgba[src : src + stride]
        dst += stride + 1
        src += stride
    compressed = zlib.compress(bytes(rows), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


def _fit_dimensions(src_w: int, src_h: int, max_box: int) -> Tuple[int, int]:
    if src_w <= 0 or src_h <= 0:
        return max_box, max_box
    scale = min(max_box / float(src_w), max_box / float(src_h))
    return max(1, int(round(src_w * scale))), max(1, int(round(src_h * scale)))


def _resize_rgba(
    src: bytearray, sw: int, sh: int, dw: int, dh: int
) -> bytearray:
    """Alpha-aware bilinear resize of an RGBA buffer."""
    if sw == dw and sh == dh:
        return bytearray(src)
    dst = bytearray(dw * dh * 4)
    x_ratio = (sw - 1) / float(max(1, dw - 1)) if dw > 1 else 0.0
    y_ratio = (sh - 1) / float(max(1, dh - 1)) if dh > 1 else 0.0

    for dy in range(dh):
        sy = dy * y_ratio
        y0 = int(sy)
        y1 = min(y0 + 1, sh - 1)
        fy = sy - y0
        wy0 = 1.0 - fy
        wy1 = fy
        row0 = y0 * sw * 4
        row1 = y1 * sw * 4
        d_row = dy * dw * 4

        for dx in range(dw):
            sx = dx * x_ratio
            x0 = int(sx)
            x1 = min(x0 + 1, sw - 1)
            fx = sx - x0
            wx0 = 1.0 - fx
            wx1 = fx

            i00 = row0 + x0 * 4
            i10 = row0 + x1 * 4
            i01 = row1 + x0 * 4
            i11 = row1 + x1 * 4

            w00 = wx0 * wy0
            w10 = wx1 * wy0
            w01 = wx0 * wy1
            w11 = wx1 * wy1

            a00 = src[i00 + 3]
            a10 = src[i10 + 3]
            a01 = src[i01 + 3]
            a11 = src[i11 + 3]

            wa00 = w00 * a00
            wa10 = w10 * a10
            wa01 = w01 * a01
            wa11 = w11 * a11
            wa_sum = wa00 + wa10 + wa01 + wa11

            di = d_row + dx * 4
            if wa_sum > 0.0:
                dst[di] = int((src[i00] * wa00 + src[i10] * wa10 + src[i01] * wa01 + src[i11] * wa11) / wa_sum)
                dst[di + 1] = int((src[i00 + 1] * wa00 + src[i10 + 1] * wa10 + src[i01 + 1] * wa01 + src[i11 + 1] * wa11) / wa_sum)
                dst[di + 2] = int((src[i00 + 2] * wa00 + src[i10 + 2] * wa10 + src[i01 + 2] * wa01 + src[i11 + 2] * wa11) / wa_sum)
                dst[di + 3] = min(255, int(round(wa_sum)))
            else:
                dst[di + 3] = 0
    return dst


def _alpha_blit(
    canvas: bytearray,
    cw: int,
    ch: int,
    sprite: bytearray,
    sw: int,
    sh: int,
    ox: int,
    oy: int,
) -> None:
    """Alpha-composite RGBA sprite onto an opaque RGBA canvas at (ox, oy)."""
    for sy in range(sh):
        dy = oy + sy
        if dy < 0 or dy >= ch:
            continue
        s_row = sy * sw * 4
        c_row = dy * cw * 4
        for sx in range(sw):
            dx = ox + sx
            if dx < 0 or dx >= cw:
                continue
            si = s_row + sx * 4
            sa = sprite[si + 3]
            if sa == 0:
                continue
            ci = c_row + dx * 4
            if sa == 255:
                canvas[ci] = sprite[si]
                canvas[ci + 1] = sprite[si + 1]
                canvas[ci + 2] = sprite[si + 2]
                canvas[ci + 3] = 255
            else:
                inv = 255 - sa
                canvas[ci] = (sprite[si] * sa + canvas[ci] * inv) // 255
                canvas[ci + 1] = (sprite[si + 1] * sa + canvas[ci + 1] * inv) // 255
                canvas[ci + 2] = (sprite[si + 2] * sa + canvas[ci + 2] * inv) // 255
                canvas[ci + 3] = 255


def _build_background_rgba(width: int = CANVAS_WIDTH, height: int = CANVAS_HEIGHT) -> bytearray:
    """Generate the split dark-slate studio background with soft radial spotlights & divider."""
    buf = bytearray(width * height * 4)
    half_h = height / 2.0
    inv_w = 1.0 / max(1, width - 1)
    inv_h = 1.0 / max(1, height - 1)
    cx = width / 2.0
    cy = height / 2.0
    lx = LEFT_CENTER_X * (width / float(CANVAS_WIDTH))
    rx = RIGHT_CENTER_X * (width / float(CANVAS_WIDTH))
    spot_r = 128.0 * (height / float(CANVAS_HEIGHT))
    spot_r2 = spot_r * spot_r

    for y in range(height):
        ty = y * inv_h
        # Slanted divider line running gently from top-right of center to bottom-left of center
        divider_x = cx + (half_h - y) * 0.14
        dy_c = y - cy
        dy_c2 = dy_c * dy_c
        row_off = y * width * 4

        for x in range(width):
            tx = x * inv_w
            dist_div = x - divider_x

            if dist_div < 0:
                # Left half: rich midnight navy gradient
                r = 18.0 + 16.0 * ty + 8.0 * tx
                g = 28.0 + 22.0 * ty + 10.0 * tx
                b = 48.0 + 30.0 * ty + 14.0 * tx
                dx_s = x - lx
            else:
                # Right half: deep slate-charcoal gradient
                r = 24.0 + 18.0 * ty + 8.0 * (1.0 - tx)
                g = 30.0 + 20.0 * ty + 9.0 * (1.0 - tx)
                b = 46.0 + 26.0 * ty + 12.0 * (1.0 - tx)
                dx_s = x - rx

            # Soft radial spotlight behind each badge so dark logos stay clearly legible
            d2 = dx_s * dx_s + dy_c2
            if d2 < spot_r2:
                glow = 1.0 - math.sqrt(d2) / spot_r
                glow *= glow
                r += 42.0 * glow
                g += 52.0 * glow
                b += 72.0 * glow

            # Subtle diagonal divider stripe
            ad = abs(dist_div)
            if ad < 2.2:
                stripe = max(0.0, 1.0 - ad / 2.2)
                r = r * (1.0 - 0.55 * stripe) + 148.0 * (0.55 * stripe)
                g = g * (1.0 - 0.55 * stripe) + 168.0 * (0.55 * stripe)
                b = b * (1.0 - 0.55 * stripe) + 196.0 * (0.55 * stripe)

            # Subtle 2px border highlight
            if x < 2 or x >= width - 2 or y < 2 or y >= height - 2:
                r += 16.0
                g += 20.0
                b += 26.0

            idx = row_off + x * 4
            buf[idx] = min(255, int(r))
            buf[idx + 1] = min(255, int(g))
            buf[idx + 2] = min(255, int(b))
            buf[idx + 3] = 255

    return buf


def _draw_vs_emblem_rgba(canvas: bytearray, width: int, height: int) -> None:
    """Draw a crisp circular 'VS' emblem in the center of an RGBA canvas (pure Python)."""
    cx = width // 2
    cy = height // 2
    outer_r = 28
    ring_r = 25
    inner_r = 23

    for y in range(max(0, cy - outer_r - 2), min(height, cy + outer_r + 3)):
        dy = y - cy
        row = y * width * 4
        for x in range(max(0, cx - outer_r - 2), min(width, cx + outer_r + 3)):
            dx = x - cx
            dist = math.hypot(dx, dy)
            idx = row + x * 4
            if dist <= inner_r:
                # Deep slate badge interior
                canvas[idx] = 15
                canvas[idx + 1] = 23
                canvas[idx + 2] = 42
                canvas[idx + 3] = 255
            elif dist <= ring_r:
                # Crisp bright silver ring
                canvas[idx] = 226
                canvas[idx + 1] = 232
                canvas[idx + 2] = 240
                canvas[idx + 3] = 255
            elif dist <= outer_r:
                # Soft drop shadow outside ring
                t = 1.0 - (dist - ring_r) / float(outer_r - ring_r)
                alpha = int(140 * t)
                inv = 255 - alpha
                canvas[idx] = (8 * alpha + canvas[idx] * inv) // 255
                canvas[idx + 1] = (12 * alpha + canvas[idx + 1] * inv) // 255
                canvas[idx + 2] = (20 * alpha + canvas[idx + 2] * inv) // 255

    # Draw 2x scaled "V" and "S" glyphs centered inside the circle
    scale = 2
    glyph_w = 7 * scale
    glyph_h = 9 * scale
    gap = 4
    total_w = glyph_w * 2 + gap
    start_x = cx - total_w // 2
    start_y = cy - glyph_h // 2

    for glyph_idx, glyph in enumerate((_GLYPH_V, _GLYPH_S)):
        gx0 = start_x + glyph_idx * (glyph_w + gap)
        for gy, row_str in enumerate(glyph):
            for gx, ch in enumerate(row_str):
                if ch != "1":
                    continue
                for sy in range(scale):
                    py = start_y + gy * scale + sy
                    if py < 0 or py >= height:
                        continue
                    row_off = py * width * 4
                    for sx in range(scale):
                        px = gx0 + gx * scale + sx
                        if 0 <= px < width:
                            idx = row_off + px * 4
                            canvas[idx] = 248
                            canvas[idx + 1] = 250
                            canvas[idx + 2] = 252
                            canvas[idx + 3] = 255


def _compose_pure_python(left_bytes: bytes, right_bytes: bytes) -> Optional[bytes]:
    """Compose two PNG team badges onto a styled matchup thumbnail using stdlib only."""
    left_dec = _decode_png_rgba(left_bytes)
    right_dec = _decode_png_rgba(right_bytes)
    if left_dec is None or right_dec is None:
        return None

    lw, lh, l_rgba = left_dec
    rw, rh, r_rgba = right_dec

    ldw, ldh = _fit_dimensions(lw, lh, BADGE_BOX_SIZE)
    rdw, rdh = _fit_dimensions(rw, rh, BADGE_BOX_SIZE)

    l_resized = _resize_rgba(l_rgba, lw, lh, ldw, ldh)
    r_resized = _resize_rgba(r_rgba, rw, rh, rdw, rdh)

    canvas = _build_background_rgba(CANVAS_WIDTH, CANVAS_HEIGHT)
    _alpha_blit(
        canvas,
        CANVAS_WIDTH,
        CANVAS_HEIGHT,
        l_resized,
        ldw,
        ldh,
        LEFT_CENTER_X - ldw // 2,
        CENTER_Y - ldh // 2,
    )
    _alpha_blit(
        canvas,
        CANVAS_WIDTH,
        CANVAS_HEIGHT,
        r_resized,
        rdw,
        rdh,
        RIGHT_CENTER_X - rdw // 2,
        CENTER_Y - rdh // 2,
    )
    _draw_vs_emblem_rgba(canvas, CANVAS_WIDTH, CANVAS_HEIGHT)
    return _encode_png_rgba(bytes(canvas), CANVAS_WIDTH, CANVAS_HEIGHT)


# ---------------------------------------------------------------------------
# Pillow-accelerated compositor (supports PNG, JPEG, WebP, Lanczos scaling)
# ---------------------------------------------------------------------------


def _pil_lanczos():
    resampling = getattr(Image, "Resampling", None)
    if resampling is not None:
        return resampling.LANCZOS
    return getattr(Image, "LANCZOS", getattr(Image, "ANTIALIAS", 1))


def _render_vs_badge_pillow(diameter: int = 58):
    """Render an anti-aliased circular 'VS' emblem using 4x supersampled vector strokes."""
    scale = 4
    sz = diameter * scale
    img = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Outer soft shadow ring
    pad_shadow = 2 * scale
    draw.ellipse(
        (pad_shadow, pad_shadow, sz - pad_shadow, sz - pad_shadow),
        fill=(8, 12, 22, 165),
    )

    # Crisp metallic ring + dark slate fill
    pad_ring = 4 * scale
    draw.ellipse(
        (pad_ring, pad_ring, sz - pad_ring, sz - pad_ring),
        fill=(15, 23, 42, 255),
        outline=(226, 232, 240, 255),
        width=2 * scale,
    )

    # Vector "V" and "S" drawn with clean bold strokes (zero external font dependency)
    stroke = int(3.2 * scale)
    fg = (248, 250, 252, 255)
    cy = sz / 2.0
    top = cy - 9.0 * scale
    bot = cy + 9.0 * scale
    mid = cy

    def _round_polyline(pts):
        draw.line(pts, fill=fg, width=stroke, joint="curve")
        r = stroke / 2.0
        for px, py in pts:
            draw.ellipse((px - r, py - r, px + r, py + r), fill=fg)

    # "V" on left half of circle
    vx_l = sz / 2.0 - 13.5 * scale
    vx_m = sz / 2.0 - 8.2 * scale
    vx_r = sz / 2.0 - 2.9 * scale
    _round_polyline([(vx_l, top), (vx_m, bot), (vx_r, top)])

    # Smooth "S" on right half of circle using cubic Bezier curves
    def _cubic_bezier(p0, p1, p2, p3, steps=16):
        pts = []
        for i in range(steps + 1):
            t = i / float(steps)
            mt = 1.0 - t
            x = (
                mt * mt * mt * p0[0]
                + 3 * mt * mt * t * p1[0]
                + 3 * mt * t * t * p2[0]
                + t * t * t * p3[0]
            )
            y = (
                mt * mt * mt * p0[1]
                + 3 * mt * mt * t * p1[1]
                + 3 * mt * t * t * p2[1]
                + t * t * t * p3[1]
            )
            pts.append((x, y))
        return pts

    sx_l = sz / 2.0 + 3.0 * scale
    sx_r = sz / 2.0 + 13.6 * scale
    sx_m = (sx_l + sx_r) / 2.0
    s_top = _cubic_bezier(
        (sx_r - 0.5 * scale, top + 2.2 * scale),
        (sx_r - 1.5 * scale, top - 1.2 * scale),
        (sx_l - 0.8 * scale, top - 0.8 * scale),
        (sx_l + 0.2 * scale, top + 4.0 * scale),
    )
    s_mid = _cubic_bezier(
        (sx_l + 0.2 * scale, top + 4.0 * scale),
        (sx_l + 0.8 * scale, mid - 0.4 * scale),
        (sx_r - 0.8 * scale, mid + 0.4 * scale),
        (sx_r - 0.2 * scale, bot - 4.0 * scale),
    )
    s_bot = _cubic_bezier(
        (sx_r - 0.2 * scale, bot - 4.0 * scale),
        (sx_r + 0.8 * scale, bot + 0.8 * scale),
        (sx_l + 1.5 * scale, bot + 1.2 * scale),
        (sx_l + 0.5 * scale, bot - 2.2 * scale),
    )
    s_pts = s_top + s_mid[1:] + s_bot[1:]
    draw.line(s_pts, fill=fg, width=stroke, joint="curve")
    cap_r = stroke / 2.0
    for px, py in (s_pts[0], s_pts[-1]):
        draw.ellipse((px - cap_r, py - cap_r, px + cap_r, py + cap_r), fill=fg)

    return img.resize((diameter, diameter), _pil_lanczos())


# Cache background and VS emblem across matchup renders in-process
_PIL_CACHE_LOCK = threading.Lock()
_PIL_BG_CACHE = None
_PIL_VS_CACHE = None


def _compose_with_pillow(left_bytes: bytes, right_bytes: bytes) -> Optional[bytes]:
    """Compose two team badges onto a crisp 16:9 matchup PNG using Pillow."""
    global _PIL_BG_CACHE, _PIL_VS_CACHE
    if not PIL_AVAILABLE:
        return None

    try:
        with Image.open(io.BytesIO(left_bytes)) as im_l:
            left_img = im_l.convert("RGBA")
        with Image.open(io.BytesIO(right_bytes)) as im_r:
            right_img = im_r.convert("RGBA")
    except Exception:
        return None

    with _PIL_CACHE_LOCK:
        if _PIL_BG_CACHE is None:
            bg_rgba = bytes(_build_background_rgba(CANVAS_WIDTH, CANVAS_HEIGHT))
            _PIL_BG_CACHE = Image.frombytes("RGBA", (CANVAS_WIDTH, CANVAS_HEIGHT), bg_rgba)
        if _PIL_VS_CACHE is None:
            _PIL_VS_CACHE = _render_vs_badge_pillow(58)
        bg_base = _PIL_BG_CACHE
        vs_badge = _PIL_VS_CACHE

    canvas = bg_base.copy()
    resample = _pil_lanczos()

    ldw, ldh = _fit_dimensions(left_img.width, left_img.height, BADGE_BOX_SIZE)
    rdw, rdh = _fit_dimensions(right_img.width, right_img.height, BADGE_BOX_SIZE)
    left_resized = left_img.resize((ldw, ldh), resample)
    right_resized = right_img.resize((rdw, rdh), resample)

    canvas.alpha_composite(
        left_resized,
        (LEFT_CENTER_X - ldw // 2, CENTER_Y - ldh // 2),
    )
    canvas.alpha_composite(
        right_resized,
        (RIGHT_CENTER_X - rdw // 2, CENTER_Y - rdh // 2),
    )
    vs_size = vs_badge.width
    canvas.alpha_composite(
        vs_badge,
        (CANVAS_WIDTH // 2 - vs_size // 2, CENTER_Y - vs_size // 2),
    )

    out = io.BytesIO()
    canvas.save(out, format="PNG", optimize=True)
    return out.getvalue()


def compose_matchup_png(
    left_bytes: bytes,
    right_bytes: bytes,
    prefer_pillow: bool = True,
) -> Optional[bytes]:
    """Compose two team badge images into a single dual-team matchup PNG."""
    if not left_bytes or not right_bytes:
        return None
    if prefer_pillow and PIL_AVAILABLE:
        rendered = _compose_with_pillow(left_bytes, right_bytes)
        if rendered:
            return rendered
    return _compose_pure_python(left_bytes, right_bytes)


class MatchupThumbnailGenerator:
    """Downloads team badges, composites dual-team matchup thumbnails, and manages disk cache."""

    def __init__(
        self,
        addon_data_dir: str,
        addon_profile_uri: str = "",
        download_fn: Callable[[str], bytes] = default_download_image,
        max_workers: int = 4,
    ) -> None:
        self.addon_data_dir = addon_data_dir or "."
        self.addon_profile_uri = (addon_profile_uri or "").strip()
        self._download_fn = download_fn
        self._max_workers = max(1, int(max_workers))
        self.badges_dir = os.path.join(self.addon_data_dir, "thumbs", "badges")
        self.matchups_dir = os.path.join(self.addon_data_dir, "thumbs", "matchups")

    def _uri_for_matchup_file(self, filename: str, abs_path: str) -> str:
        """Return a Kodi special:// URI when running in Kodi, or a file:// URI otherwise."""
        if self.addon_profile_uri.startswith("special://"):
            base = self.addon_profile_uri.rstrip("/")
            return f"{base}/thumbs/matchups/{filename}"
        return Path(os.path.abspath(abs_path)).as_uri()

    def _get_badge_bytes(self, url: str) -> Optional[bytes]:
        cleaned = (url or "").strip()
        if not cleaned:
            return None
        key = hashlib.sha1(cleaned.encode("utf-8")).hexdigest()[:20]
        cache_path = os.path.join(self.badges_dir, f"{key}.img")

        if os.path.isfile(cache_path):
            age = time.time() - os.path.getmtime(cache_path)
            if age <= BADGE_CACHE_TTL_SECONDS:
                try:
                    with open(cache_path, "rb") as f:
                        data = f.read()
                    if data:
                        return data
                except OSError:
                    pass

        try:
            data = self._download_fn(cleaned)
        except urllib.error.HTTPError as exc:
            exc.close()
            return None
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return None

        if not data:
            return None

        try:
            os.makedirs(self.badges_dir, exist_ok=True)
            tmp = f"{cache_path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, cache_path)
        except OSError:
            pass
        return data

    def get_or_create_matchup_thumbnail(
        self,
        left_logo_url: str,
        right_logo_url: str,
    ) -> Optional[str]:
        """Return URI to cached or freshly rendered dual-team PNG, or None if unavailable."""
        left_u = (left_logo_url or "").strip()
        right_u = (right_logo_url or "").strip()
        if not left_u or not right_u:
            return None

        os.makedirs(self.matchups_dir, exist_ok=True)
        digest = hashlib.sha1(
            f"{STYLE_VERSION}|{left_u}|{right_u}".encode("utf-8")
        ).hexdigest()[:16]
        filename = f"matchup_{digest}.png"
        out_path = os.path.join(self.matchups_dir, filename)

        if os.path.isfile(out_path) and os.path.getsize(out_path) > 0:
            try:
                os.utime(out_path, None)
            except OSError:
                pass
            return self._uri_for_matchup_file(filename, out_path)

        left_bytes = self._get_badge_bytes(left_u)
        right_bytes = self._get_badge_bytes(right_u)
        if not left_bytes or not right_bytes:
            return None

        png_bytes = compose_matchup_png(left_bytes, right_bytes)
        if not png_bytes:
            return None

        tmp = f"{out_path}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            with open(tmp, "wb") as f:
                f.write(png_bytes)
            os.replace(tmp, out_path)
        except OSError:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            return None

        return self._uri_for_matchup_file(filename, out_path)

    def _prune_old_files(self) -> None:
        now = time.time()
        for folder, ttl in (
            (self.matchups_dir, MATCHUP_RETENTION_SECONDS),
            (self.badges_dir, BADGE_CACHE_TTL_SECONDS * 2),
        ):
            if not os.path.isdir(folder):
                continue
            try:
                for name in os.listdir(folder):
                    fpath = os.path.join(folder, name)
                    if os.path.isfile(fpath) and (now - os.path.getmtime(fpath) > ttl):
                        try:
                            os.remove(fpath)
                        except OSError:
                            pass
            except OSError:
                pass

    def populate_thumbnails(self, matched_channels: Sequence[MatchedEventChannel]) -> int:
        """Generate dual-team matchup PNGs for all eligible matched channels in parallel.

        Returns the number of channels populated with a dual-team matchup thumbnail.
        """
        pair_to_channels: Dict[Tuple[str, str], List[MatchedEventChannel]] = {}
        for mc in matched_channels:
            ev = mc.event
            left_u, right_u = ordered_team_logos(
                ev.home_logo_url, ev.away_logo_url, ev.league_key
            )
            if left_u and right_u:
                pair_to_channels.setdefault((left_u, right_u), []).append(mc)

        if not pair_to_channels:
            return 0

        pairs = list(pair_to_channels.keys())
        results: Dict[Tuple[str, str], Optional[str]] = {}
        workers = min(self._max_workers, len(pairs))

        if workers <= 1:
            for pair in pairs:
                results[pair] = self.get_or_create_matchup_thumbnail(pair[0], pair[1])
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                future_map = {
                    pool.submit(
                        self.get_or_create_matchup_thumbnail, pair[0], pair[1]
                    ): pair
                    for pair in pairs
                }
                for future in concurrent.futures.as_completed(future_map):
                    pair = future_map[future]
                    try:
                        results[pair] = future.result()
                    except Exception:
                        results[pair] = None

        populated = 0
        for pair, channels in pair_to_channels.items():
            uri = results.get(pair)
            if uri:
                for mc in channels:
                    mc.thumbnail_url = uri
                    populated += 1

        self._prune_old_files()
        return populated
