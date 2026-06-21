"""Render the 7-day forecast into a PNG (bytes), mimicking the reference layout."""
from __future__ import annotations

import io
import os

from PIL import Image, ImageDraw, ImageFont

from . import i18n
from .icons import draw_icon
from .weather import DayForecast

# ---- palette ----
BG = (255, 255, 255)
INK = (33, 41, 54)
MUTED = (120, 130, 144)
GRID = (232, 236, 241)
COL_ALT = (248, 250, 252)
HEADER_BG = (244, 247, 250)
PRECIP_BG = (224, 240, 252)
PRECIP_INK = (40, 110, 180)

# ---- layout (px) ----
MARGIN = 28
LEFT_W = 150
COL_W = 74            # per daypart
DAY_W = COL_W * 4
TITLE_H = 56
DAYHEAD_H = 46
PARTLABEL_H = 34
ICON_H = 84
TEMP_H = 64
WIND_H = 50
PRECIP_H = 50
FOOTER_H = 30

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
    """Cold -> warm background tint for a temperature cell."""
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


def _center_text(draw, cx, cy, text, font, fill):
    l, t, r, b = draw.textbbox((0, 0), text, font=font)
    draw.text((cx - (r - l) / 2, cy - (b - t) / 2 - t), text, font=font, fill=fill)


def render_forecast(days: list[DayForecast], city_name: str, lang: str = "en") -> bytes:
    lang = i18n.lang_or_default(lang)
    n_days = len(days)
    width = MARGIN * 2 + LEFT_W + DAY_W * n_days
    height = (MARGIN * 2 + TITLE_H + DAYHEAD_H + PARTLABEL_H + ICON_H
              + TEMP_H + WIND_H + PRECIP_H + FOOTER_H)

    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)

    f_title = _load_font(30, bold=True)
    f_day = _load_font(20, bold=True)
    f_part = _load_font(16)
    f_temp = _load_font(22, bold=True)
    f_val = _load_font(18)
    f_rowlabel = _load_font(16, bold=True)
    f_foot = _load_font(14)

    weekdays = i18n.WEEKDAYS[lang]
    months = i18n.MONTHS[lang]
    dayparts = i18n.DAYPARTS[lang]
    labels = i18n.LABELS[lang]

    grid_left = MARGIN + LEFT_W
    x_top = MARGIN

    # ---- title ----
    d.text((MARGIN, x_top + 8), labels["title"].format(city=city_name),
           font=f_title, fill=INK)
    y = x_top + TITLE_H

    def col_x(day_i, part_i):
        return grid_left + day_i * DAY_W + part_i * COL_W

    # ---- alternating day background (whole grid height) ----
    grid_top = y
    grid_bottom = y + DAYHEAD_H + PARTLABEL_H + ICON_H + TEMP_H + WIND_H + PRECIP_H
    for i in range(n_days):
        if i % 2 == 1:
            x0 = grid_left + i * DAY_W
            d.rectangle([x0, grid_top, x0 + DAY_W, grid_bottom], fill=COL_ALT)

    # ---- day header row ----
    d.rectangle([MARGIN, y, width - MARGIN, y + DAYHEAD_H], fill=HEADER_BG)
    for i, day in enumerate(days):
        cx = grid_left + i * DAY_W + DAY_W / 2
        txt = f"{weekdays[day.day.weekday()]}, {day.day.day} {months[day.day.month]}"
        _center_text(d, cx, y + DAYHEAD_H / 2, txt, f_day, INK)
    y += DAYHEAD_H

    # ---- daypart labels row ----
    for i, day in enumerate(days):
        for part_i in range(4):
            cx = col_x(i, part_i) + COL_W / 2
            _center_text(d, cx, y + PARTLABEL_H / 2, dayparts[part_i], f_part, MUTED)
    y += PARTLABEL_H

    # ---- icons row ----
    for i, day in enumerate(days):
        cell_bg = COL_ALT if i % 2 == 1 else BG
        parts = {p.index: p for p in day.dayparts}
        for part_i in range(4):
            p = parts.get(part_i)
            if not p:
                continue
            kind = p.icon
            if part_i == 0 and kind in ("clear", "partly"):  # night column
                kind += "_night"
            cx = col_x(i, part_i) + COL_W / 2
            cy = y + ICON_H / 2
            draw_icon(d, kind, cx, cy, ICON_H * 0.62, bg=cell_bg)
    y += ICON_H

    # ---- temperature row ----
    d.text((MARGIN, y + TEMP_H / 2 - 8), labels["temp"], font=f_rowlabel, fill=MUTED)
    for i, day in enumerate(days):
        parts = {p.index: p for p in day.dayparts}
        for part_i in range(4):
            p = parts.get(part_i)
            if not p:
                continue
            x0 = col_x(i, part_i)
            pad = 6
            d.rounded_rectangle([x0 + pad, y + 8, x0 + COL_W - pad, y + TEMP_H - 8],
                                radius=8, fill=_temp_color(p.temp))
            cx = x0 + COL_W / 2
            sign = "+" if p.temp > 0 else ""
            _center_text(d, cx, y + TEMP_H / 2, f"{sign}{p.temp}°", f_temp, INK)
    y += TEMP_H

    # ---- wind row ----
    d.text((MARGIN, y + WIND_H / 2 - 8), labels["wind"], font=f_rowlabel, fill=MUTED)
    for i, day in enumerate(days):
        parts = {p.index: p for p in day.dayparts}
        for part_i in range(4):
            p = parts.get(part_i)
            if not p:
                continue
            cx = col_x(i, part_i) + COL_W / 2
            _center_text(d, cx, y + WIND_H / 2, str(p.gust_ms), f_val, INK)
    y += WIND_H

    # ---- precipitation row ----
    d.text((MARGIN, y + PRECIP_H / 2 - 8), labels["precip"], font=f_rowlabel, fill=MUTED)
    for i, day in enumerate(days):
        parts = {p.index: p for p in day.dayparts}
        for part_i in range(4):
            p = parts.get(part_i)
            if not p:
                continue
            x0 = col_x(i, part_i)
            cx = x0 + COL_W / 2
            cy = y + PRECIP_H / 2
            if p.precip_mm <= 0:
                _center_text(d, cx, cy, "0", f_val, MUTED)
            else:
                pad = 6
                d.rounded_rectangle([x0 + pad, y + 8, x0 + COL_W - pad, y + PRECIP_H - 8],
                                    radius=8, fill=PRECIP_BG)
                txt = "<0.1" if p.precip_mm < 0.1 else _fmt_mm(p.precip_mm)
                _center_text(d, cx, cy, txt, f_val, PRECIP_INK)
    y += PRECIP_H

    # ---- grid lines ----
    for i in range(n_days + 1):
        x = grid_left + i * DAY_W
        d.line([(x, grid_top), (x, grid_bottom)], fill=GRID, width=2)
    d.line([(MARGIN, grid_bottom), (width - MARGIN, grid_bottom)], fill=GRID, width=2)

    # ---- footer ----
    d.text((MARGIN, height - MARGIN - 4), labels["source"], font=f_foot, fill=MUTED)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _fmt_mm(v: float) -> str:
    s = f"{v:.1f}"
    return s[:-2] if s.endswith(".0") else s
