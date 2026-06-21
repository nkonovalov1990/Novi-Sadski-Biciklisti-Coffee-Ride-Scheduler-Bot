"""Simple weather icons drawn with Pillow primitives (no emoji fonts needed)."""
from __future__ import annotations

from PIL import ImageDraw

SUN = (245, 184, 0)
SUN_LIGHT = (255, 209, 71)
CLOUD = (210, 217, 224)
CLOUD_DARK = (150, 160, 172)
CLOUD_EDGE = (188, 196, 206)
RAIN = (74, 144, 226)
SNOW = (210, 230, 245)
BOLT = (245, 184, 0)
FOG = (170, 178, 188)


_BG = (255, 255, 255)


def draw_icon(draw: ImageDraw.ImageDraw, kind: str, cx: float, cy: float, size: float,
              bg: tuple[int, int, int] = (255, 255, 255)) -> None:
    """Draw a weather icon centered at (cx, cy) fitting roughly in `size` px.

    `bg` is the background color behind the icon (used to carve the moon crescent).
    """
    global _BG
    _BG = bg
    drawer = _DISPATCH.get(kind, _cloudy)
    drawer(draw, cx, cy, size)


def _sun(draw, cx, cy, size, r_factor=0.30, color=SUN):
    r = size * r_factor
    # rays
    import math
    for k in range(8):
        a = math.pi / 4 * k
        x1, y1 = cx + math.cos(a) * r * 1.35, cy + math.sin(a) * r * 1.35
        x2, y2 = cx + math.cos(a) * r * 1.85, cy + math.sin(a) * r * 1.85
        draw.line([(x1, y1), (x2, y2)], fill=color, width=max(2, int(size * 0.04)))
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)


def _cloud(draw, cx, cy, size, fill=CLOUD, edge=CLOUD_EDGE):
    w = size * 0.92
    h = size * 0.52
    left = cx - w / 2
    top = cy - h / 2
    # body: rounded rect + a couple of puffs
    r = h * 0.5
    draw.rounded_rectangle([left, cy - h * 0.1, left + w, cy + h * 0.45],
                           radius=r, fill=fill, outline=edge, width=max(1, int(size * 0.02)))
    draw.ellipse([left + w * 0.05, top, left + w * 0.5, top + h * 0.9], fill=fill)
    draw.ellipse([left + w * 0.4, top - h * 0.18, left + w * 0.95, top + h * 0.85], fill=fill)


MOON = (245, 205, 110)


def _moon(draw, cx, cy, size, r_factor=0.34):
    r = size * r_factor
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=MOON)
    # bite out a crescent with a background-colored circle
    off = r * 0.7
    draw.ellipse([cx - r + off, cy - r - off * 0.2,
                  cx + r + off, cy + r - off * 0.2], fill=_BG)


def _clear_night(draw, cx, cy, size):
    _moon(draw, cx, cy, size, r_factor=0.32)


def _partly_night(draw, cx, cy, size):
    _moon(draw, cx - size * 0.16, cy - size * 0.20, size * 0.74, r_factor=0.24)
    _cloud(draw, cx + size * 0.10, cy + size * 0.12, size * 0.92)


def _clear(draw, cx, cy, size):
    _sun(draw, cx, cy, size, r_factor=0.34)


def _partly(draw, cx, cy, size):
    _sun(draw, cx - size * 0.18, cy - size * 0.20, size * 0.78, r_factor=0.26, color=SUN_LIGHT)
    _cloud(draw, cx + size * 0.10, cy + size * 0.12, size * 0.92)


def _cloudy(draw, cx, cy, size):
    _cloud(draw, cx, cy, size, fill=CLOUD)


def _overcast(draw, cx, cy, size):
    _cloud(draw, cx - size * 0.10, cy - size * 0.06, size * 0.78, fill=CLOUD_DARK, edge=CLOUD_DARK)
    _cloud(draw, cx + size * 0.06, cy + size * 0.08, size * 0.92)


def _rain_streaks(draw, cx, cy, size, color=RAIN, n=3):
    top = cy + size * 0.22
    spacing = size * 0.22
    start_x = cx - spacing * (n - 1) / 2
    for k in range(n):
        x = start_x + spacing * k
        draw.line([(x, top), (x - size * 0.06, top + size * 0.22)],
                  fill=color, width=max(2, int(size * 0.045)))


def _drizzle(draw, cx, cy, size):
    _cloud(draw, cx, cy - size * 0.12, size * 0.92)
    _rain_streaks(draw, cx, cy, size, n=2)


def _rain(draw, cx, cy, size):
    _cloud(draw, cx, cy - size * 0.12, size * 0.92, fill=CLOUD_DARK, edge=CLOUD_DARK)
    _rain_streaks(draw, cx, cy, size, n=3)


def _snow(draw, cx, cy, size):
    _cloud(draw, cx, cy - size * 0.12, size * 0.92)
    top = cy + size * 0.26
    spacing = size * 0.24
    for k in range(3):
        x = cx - spacing + spacing * k
        r = size * 0.05
        draw.ellipse([x - r, top - r, x + r, top + r], fill=RAIN)


def _fog(draw, cx, cy, size):
    _cloud(draw, cx, cy - size * 0.16, size * 0.92, fill=CLOUD, edge=CLOUD_EDGE)
    for k in range(3):
        y = cy + size * 0.18 + k * size * 0.13
        draw.line([(cx - size * 0.34, y), (cx + size * 0.34, y)],
                  fill=FOG, width=max(2, int(size * 0.045)))


def _thunder(draw, cx, cy, size):
    _cloud(draw, cx, cy - size * 0.12, size * 0.92, fill=CLOUD_DARK, edge=CLOUD_DARK)
    bx, by = cx, cy + size * 0.16
    s = size * 0.26
    draw.polygon([
        (bx + s * 0.15, by),
        (bx - s * 0.35, by + s * 0.9),
        (bx + s * 0.02, by + s * 0.9),
        (bx - s * 0.20, by + s * 1.7),
        (bx + s * 0.45, by + s * 0.6),
        (bx + s * 0.08, by + s * 0.6),
    ], fill=BOLT)


def draw_droplet(draw: ImageDraw.ImageDraw, cx: float, cy: float, size: float,
                 color=RAIN) -> None:
    """A small teardrop, for the precipitation stat."""
    r = size * 0.5
    draw.polygon([(cx, cy - r * 1.2), (cx - r * 0.85, cy + r * 0.2),
                  (cx + r * 0.85, cy + r * 0.2)], fill=color)
    draw.ellipse([cx - r * 0.85, cy - r * 0.2, cx + r * 0.85, cy + r * 1.0], fill=color)


def draw_wind(draw: ImageDraw.ImageDraw, cx: float, cy: float, size: float,
              color=CLOUD_DARK) -> None:
    """Three stacked breeze lines, for the wind-gust stat."""
    w = size
    lw = max(2, int(size * 0.16))
    draw.line([(cx - w * 0.55, cy - w * 0.3), (cx + w * 0.35, cy - w * 0.3)],
              fill=color, width=lw)
    draw.line([(cx - w * 0.55, cy), (cx + w * 0.55, cy)], fill=color, width=lw)
    draw.line([(cx - w * 0.55, cy + w * 0.3), (cx + w * 0.2, cy + w * 0.3)],
              fill=color, width=lw)


_DISPATCH = {
    "clear": _clear,
    "clear_night": _clear_night,
    "partly": _partly,
    "partly_night": _partly_night,
    "cloudy": _overcast,
    "fog": _fog,
    "drizzle": _drizzle,
    "rain": _rain,
    "snow": _snow,
    "thunder": _thunder,
}
