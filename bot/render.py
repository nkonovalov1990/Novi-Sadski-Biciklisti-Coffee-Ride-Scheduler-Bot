"""Render the 7-day forecast into a PNG (bytes).

Layout: one row per day (top = first forecast day), four columns for the
dayparts (Night / Morning / Day / Evening). Each cell shows the icon,
temperature, precipitation (mm) and wind gusts (m/s).
"""
from __future__ import annotations

import io
import os

from PIL import Image, ImageDraw, ImageFont

from . import i18n
from .icons import draw_droplet, draw_icon, draw_wind
from .weather import DayForecast

# ---- palette ----
BG = (255, 255, 255)
INK = (33, 41, 54)
MUTED = (120, 130, 144)
GRID = (232, 236, 241)
ROW_ALT = (248, 250, 252)
HEADER_BG = (244, 247, 250)
WEEKEND_BG = (252, 248, 244)
PRECIP_INK = (40, 110, 180)
WIND_INK = (90, 100, 114)

# ---- layout (px) ----
MARGIN = 28
LEFT_W = 140          # day-label column
CELL_W = 152          # per daypart
CELL_H = 134          # per day
N_PARTS = 4
TITLE_H = 54
LEGEND_H = 32
HEAD_H = 40           # daypart column headers
FOOTER_H = 28

_FONT_CANDIDATES_REGULAR = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]
_FONT_CANDIDATES_BOLD = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for path in (_FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REGULAR):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default(size)


def _temp_color(t: int) -> tuple[int, int, int]:
    """Cold -> warm background tint for a temperature pill."""
    stops = [
        (-10, (180, 205, 235)),
        (0, (200, 225, 245)),
        (10, (214, 240, 220)),
        (18, (240, 244, 200)),
        (24, (250, 226, 178)),
        (30, (250, 200, 160)),
        (38, (244, 170, 150)),
    ]
    if t <= stops[0][0]:
        return stops[0][1]
    if t >= stops[-1][0]:
        return stops[-1][1]
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        if t0 <= t <= t1:
            f = (t - t0) / (t1 - t0)
            return tuple(round(a + (b - a) * f) for a, b in zip(c0, c1))  # type: ignore
    return stops[-1][1]


def _fmt_mm(v: float) -> str:
    s = f"{v:.1f}"
    return s[:-2] if s.endswith(".0") else s


def _stat(d, cx, cy, kind, text, font, color, glyph_color):
    """Draw a small glyph + value, horizontally centered on cx."""
    tw = d.textlength(text, font=font)
    gw, gap = 16, 6
    left = cx - (gw + gap + tw) / 2
    gcx = left + gw / 2
    if kind == "drop":
        draw_droplet(d, gcx, cy, 15, color=glyph_color)
    else:
        draw_wind(d, gcx, cy, 15, color=glyph_color)
    d.text((left + gw + gap, cy), text, font=font, fill=color, anchor="lm")


def render_forecast(days: list[DayForecast], city_name: str, lang: str = "en") -> bytes:
    lang = i18n.lang_or_default(lang)
    n_days = len(days)
    width = MARGIN * 2 + LEFT_W + CELL_W * N_PARTS
    height = MARGIN * 2 + TITLE_H + LEGEND_H + HEAD_H + CELL_H * n_days + FOOTER_H

    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)

    f_title = _load_font(30, bold=True)
    f_legend = _load_font(15)
    f_head = _load_font(17, bold=True)
    f_day = _load_font(22, bold=True)
    f_date = _load_font(15)
    f_temp = _load_font(22, bold=True)
    f_stat = _load_font(15)
    f_foot = _load_font(14)

    weekdays = i18n.WEEKDAYS[lang]
    months = i18n.MONTHS[lang]
    dayparts = i18n.DAYPARTS[lang]
    labels = i18n.LABELS[lang]

    grid_left = MARGIN + LEFT_W
    y = MARGIN

    # ---- title ----
    d.text((MARGIN, y + 6), labels["title"].format(city=city_name), font=f_title, fill=INK)
    y += TITLE_H

    # ---- legend ----
    lx, lcy = MARGIN + 2, y + LEGEND_H / 2
    draw_droplet(d, lx + 8, lcy, 15, color=PRECIP_INK)
    d.text((lx + 22, lcy), labels["precip"], font=f_legend, fill=MUTED, anchor="lm")
    lx += 22 + d.textlength(labels["precip"], font=f_legend) + 28
    draw_wind(d, lx + 8, lcy, 15, color=WIND_INK)
    d.text((lx + 22, lcy), labels["wind"], font=f_legend, fill=MUTED, anchor="lm")
    y += LEGEND_H

    # ---- daypart header ----
    d.rectangle([MARGIN, y, width - MARGIN, y + HEAD_H], fill=HEADER_BG)
    for p in range(N_PARTS):
        cx = grid_left + p * CELL_W + CELL_W / 2
        d.text((cx, y + HEAD_H / 2), dayparts[p], font=f_head, fill=INK, anchor="mm")
    head_bottom = y + HEAD_H
    y = head_bottom

    grid_top = head_bottom
    grid_bottom = grid_top + CELL_H * n_days

    # ---- day rows ----
    for i, day in enumerate(days):
        row_top = grid_top + i * CELL_H
        is_weekend = day.day.weekday() >= 5
        if is_weekend:
            bg = WEEKEND_BG
        elif i % 2 == 1:
            bg = ROW_ALT
        else:
            bg = BG
        if bg != BG:
            d.rectangle([MARGIN, row_top, width - MARGIN, row_top + CELL_H], fill=bg)

        # day label (left column)
        lcx = MARGIN + LEFT_W / 2
        d.text((lcx, row_top + CELL_H / 2 - 12), weekdays[day.day.weekday()],
               font=f_day, fill=INK, anchor="mm")
        d.text((lcx, row_top + CELL_H / 2 + 14),
               f"{day.day.day} {months[day.day.month]}", font=f_date, fill=MUTED, anchor="mm")

        parts = {p.index: p for p in day.dayparts}
        for p_i in range(N_PARTS):
            p = parts.get(p_i)
            x0 = grid_left + p_i * CELL_W
            if not p:
                d.text((x0 + CELL_W / 2, row_top + CELL_H / 2), "—",
                       font=f_stat, fill=MUTED, anchor="mm")
                continue
            cx = x0 + CELL_W / 2

            # icon (moon at night for clear/partly)
            kind = p.icon
            if p_i == 0 and kind in ("clear", "partly"):
                kind += "_night"
            draw_icon(d, kind, cx, row_top + 32, 48, bg=bg)

            # temperature pill
            pill_w, pill_h = 78, 30
            pill_top = row_top + 62
            d.rounded_rectangle([cx - pill_w / 2, pill_top, cx + pill_w / 2, pill_top + pill_h],
                                radius=9, fill=_temp_color(p.temp))
            sign = "+" if p.temp > 0 else ""
            d.text((cx, pill_top + pill_h / 2), f"{sign}{p.temp}°",
                   font=f_temp, fill=INK, anchor="mm")

            # precip + wind stats
            stat_cy = row_top + 112
            if p.precip_mm <= 0:
                _stat(d, cx - CELL_W * 0.21, stat_cy, "drop", "0", f_stat, MUTED, MUTED)
            else:
                txt = "<0.1" if p.precip_mm < 0.1 else _fmt_mm(p.precip_mm)
                _stat(d, cx - CELL_W * 0.21, stat_cy, "drop", txt, f_stat, PRECIP_INK, PRECIP_INK)
            _stat(d, cx + CELL_W * 0.21, stat_cy, "wind", str(p.gust_ms), f_stat, INK, WIND_INK)

    # ---- grid lines ----
    for p in range(N_PARTS + 1):
        x = grid_left + p * CELL_W
        d.line([(x, grid_top), (x, grid_bottom)], fill=GRID, width=2)
    for i in range(n_days + 1):
        yy = grid_top + i * CELL_H
        d.line([(MARGIN, yy), (width - MARGIN, yy)], fill=GRID, width=2)
    d.line([(MARGIN, grid_top), (MARGIN, grid_bottom)], fill=GRID, width=2)
    d.line([(width - MARGIN, grid_top), (width - MARGIN, grid_bottom)], fill=GRID, width=2)

    # ---- footer ----
    d.text((MARGIN, height - MARGIN + 2), labels["source"], font=f_foot, fill=MUTED)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
