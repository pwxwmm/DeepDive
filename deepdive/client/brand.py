"""DeepDive brand assets (whale mark) rendered with Pillow.

No dependency on Qt so both the UI runtime and build_app.sh can use it.
"""
from __future__ import annotations

import io
from typing import Iterable

from PIL import Image, ImageDraw


def _bezier(p0, p1, p2, p3, steps: int = 28) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(steps + 1):
        t = i / steps
        mt = 1.0 - t
        x = mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0]
        y = mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]
        pts.append((x, y))
    return pts


def _whale_polygon(size: int) -> list[tuple[float, float]]:
    """Minimal diving whale silhouette normalized in 0..100, facing right."""
    segs = [
        ((6, 37), (12, 42), (18, 46), (25, 48)),    # upper tail fluke -> tail base
        ((25, 48), (18, 51), (12, 55), (6, 63)),    # tail base -> lower fluke tip
        ((6, 63), (16, 65), (24, 62), (33, 61)),    # lower fluke -> belly rear
        ((33, 61), (46, 67), (68, 67), (78, 58)),   # belly
        ((78, 58), (86, 56), (87, 44), (81, 45)),   # head front
        ((81, 45), (78, 31), (52, 27), (30, 40)),   # back
        ((30, 40), (19, 43), (12, 39), (6, 37)),    # back -> upper fluke
    ]
    out: list[tuple[float, float]] = []
    for seg in segs:
        out.extend(_bezier(*seg)[:-1])
    s = size / 100.0
    return [(x * s, y * s) for x, y in out]


def _whale_mask(size: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    d.polygon(_whale_polygon(size), fill=255)
    # eye cutout
    ex = int(69.5 / 100.0 * size)
    ey = int(45.0 / 100.0 * size)
    er = max(1, int(1.9 / 100.0 * size))
    d.ellipse((ex - er, ey - er, ex + er, ey + er), fill=0)
    # small spout droplets above the head
    for dx, dy, rr in ((64.0, 23.0, 1.2), (69.0, 19.5, 1.0)):
        cx = int(dx / 100.0 * size)
        cy = int(dy / 100.0 * size)
        r = max(1, int(rr / 100.0 * size))
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
    return mask


def render_logo(size: int = 512, *, rounded: bool = True) -> Image.Image:
    """App / Hub / Dock logo: blue gradient badge with white whale."""
    S = max(64, int(size) * 2)  # supersample
    # vertical/diagonal gradient
    bg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    px = bg.load()
    top = (203, 190, 255)
    mid = (140, 109, 255)
    bot = (85, 48, 201)
    for y in range(S):
        t = y / max(1, S - 1)
        if t < 0.52:
            u = t / 0.52
            r = int(top[0] * (1 - u) + mid[0] * u)
            g = int(top[1] * (1 - u) + mid[1] * u)
            b = int(top[2] * (1 - u) + mid[2] * u)
        else:
            u = (t - 0.52) / 0.48
            r = int(mid[0] * (1 - u) + bot[0] * u)
            g = int(mid[1] * (1 - u) + bot[1] * u)
            b = int(mid[2] * (1 - u) + bot[2] * u)
        for x in range(S):
            px[x, y] = (r, g, b, 255)
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    if rounded:
        md.rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.235), fill=255)
    else:
        md.ellipse((0, 0, S - 1, S - 1), fill=255)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(bg, (0, 0), mask)
    # subtle top sheen
    sheen = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sheen)
    sd.ellipse((-S * 0.25, -S * 0.55, S * 1.25, S * 0.38), fill=(255, 255, 255, 24))
    out = Image.alpha_composite(out, Image.composite(sheen, Image.new("RGBA", (S, S), (0, 0, 0, 0)), mask))
    # whale scaled to ~70% and centered slightly
    ws = int(S * 0.76)
    wm = _whale_mask(ws)
    white = Image.new("RGBA", (ws, ws), (255, 255, 255, 255))
    ox = (S - ws) // 2
    oy = int((S - ws) / 2 + S * 0.01)
    out.paste(white, (ox, oy), wm)
    return out.resize((int(size), int(size)), Image.LANCZOS)


def render_template(size: int = 44) -> Image.Image:
    """Monochrome menu-bar badge: filled rounded square with whale cutout."""
    S = max(44, int(size) * 4)
    alpha = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(alpha)
    pad = int(S * 0.07)
    d.rounded_rectangle((pad, pad, S - pad - 1, S - pad - 1), radius=int(S * 0.23), fill=255)
    ws = int(S * 0.72)
    wm = _whale_mask(ws)
    ox = (S - ws) // 2
    oy = int((S - ws) / 2 + S * 0.01)
    hole = Image.new("L", (S, S), 0)
    hole.paste(wm, (ox, oy))
    from PIL import ImageChops

    alpha = ImageChops.subtract(alpha, hole)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 255))
    img.putalpha(alpha)
    return img.resize((int(size), int(size)), Image.LANCZOS)


def logo_png(size: int = 256) -> bytes:
    buf = io.BytesIO()
    render_logo(size).save(buf, format="PNG")
    return buf.getvalue()


def template_png(size: int = 44) -> bytes:
    buf = io.BytesIO()
    render_template(size).save(buf, format="PNG")
    return buf.getvalue()
