"""Render the 7-day **morning** forecast into a PNG (bytes).

One row per day (top = first forecast day); columns are: day, sky (icon),
temperature, precipitation (mm), wind gusts (m/s). Only the morning daypart
(06:00–12:00) is shown.
"""
from __future__ import annotations

import io
import os

from PIL import Image, ImageDraw, ImageFont

from . import i18n
from .icons import draw_icon
from .weather import DayForecast

MORNING = 1  # daypart index (see weather.DAYPART_HOURS)

# ---- palette ----
BG = (255, 255, 255)
INK = (33, 41, 54)
MUTED = (120, 130, 144)
GRID = (232, 236, 241)
ROW_ALT = (248, 250, 252)
HEADER_BG = (244, 247, 250)
WEEKEND_BG = (252, 248, 244)
PRECIP_INK = (40, 110, 180)

# ---- layout (px) ----
MARGIN = 28
ROW_H = 80
TITLE_H = 50
SUB_H = 28
HEAD_H = 42
FOOTER_H = 28

# columns: (label-key or None, width)
COLUMNS = [
    ("day", 176),
    ("col_sky", 96),
    ("col_temp", 120),
    ("col_precip", 140),
    ("col_wind", 150),
]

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


def render_forecast(days: list[DayForecast], city_name: str, lang: str = "en") -> bytes:
    lang = i18n.lang_or_default(lang)
    n_days = len(days)
    grid_w = sum(w for _, w in COLUMNS)
    width = MARGIN * 2 + grid_w
    height = MARGIN * 2 + TITLE_H + SUB_H + HEAD_H + ROW_H * n_days + FOOTER_H

    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)

    f_title = _load_font(28, bold=True)
    f_sub = _load_font(16)
    f_head = _load_font(15, bold=True)
    f_day = _load_font(21, bold=True)
    f_date = _load_font(14)
    f_temp = _load_font(21, bold=True)
    f_val = _load_font(18)
    f_foot = _load_font(14)

    weekdays = i18n.WEEKDAYS[lang]
    months = i18n.MONTHS[lang]
    labels = i18n.LABELS[lang]

    # precompute each column's left edge and center
    x = MARGIN
    col_x = []
    for _, w in COLUMNS:
        col_x.append((x, x + w / 2, x + w))
        x += w

    y = MARGIN

    # ---- title + subtitle ----
    d.text((MARGIN, y + 4), labels["title"].format(city=city_name), font=f_title, fill=INK)
    y += TITLE_H
    d.text((MARGIN, y), labels["morning_note"], font=f_sub, fill=MUTED)
    y += SUB_H

    # ---- column header ----
    d.rectangle([MARGIN, y, width - MARGIN, y + HEAD_H], fill=HEADER_BG)
    for (key, _), (x0, cx, x1) in zip(COLUMNS, col_x):
        if key == "day":
            continue
        d.text((cx, y + HEAD_H / 2), labels[key], font=f_head, fill=INK, anchor="mm")
    grid_top = y + HEAD_H
    y = grid_top
    grid_bottom = grid_top + ROW_H * n_days

    # ---- rows ----
    for i, day in enumerate(days):
        row_top = grid_top + i * ROW_H
        rcy = row_top + ROW_H / 2
        is_weekend = day.day.weekday() >= 5
        bg = WEEKEND_BG if is_weekend else (ROW_ALT if i % 2 == 1 else BG)
        if bg != BG:
            d.rectangle([MARGIN, row_top, width - MARGIN, row_top + ROW_H], fill=bg)

        morning = next((p for p in day.dayparts if p.index == MORNING), None)

        # column 0: day
        (x0, cx, x1) = col_x[0]
        d.text((cx, rcy - 11), weekdays[day.day.weekday()], font=f_day, fill=INK, anchor="mm")
        d.text((cx, rcy + 13), f"{day.day.day} {months[day.day.month]}",
               font=f_date, fill=MUTED, anchor="mm")

        if not morning:
            (x0, cx, x1) = col_x[2]
            d.text((cx, rcy), "—", font=f_val, fill=MUTED, anchor="mm")
            continue

        # column 1: sky icon (morning -> daytime icon)
        (x0, cx, x1) = col_x[1]
        draw_icon(d, morning.icon, cx, rcy, 46, bg=bg)

        # column 2: temperature pill
        (x0, cx, x1) = col_x[2]
        pill_w, pill_h = 84, 32
        d.rounded_rectangle([cx - pill_w / 2, rcy - pill_h / 2, cx + pill_w / 2, rcy + pill_h / 2],
                            radius=9, fill=_temp_color(morning.temp))
        sign = "+" if morning.temp > 0 else ""
        d.text((cx, rcy), f"{sign}{morning.temp}°", font=f_temp, fill=INK, anchor="mm")

        # column 3: precipitation
        (x0, cx, x1) = col_x[3]
        if morning.precip_mm is None:
            d.text((cx, rcy), "—", font=f_val, fill=MUTED, anchor="mm")
        elif morning.precip_mm <= 0:
            d.text((cx, rcy), "0", font=f_val, fill=MUTED, anchor="mm")
        else:
            txt = "<0.1" if morning.precip_mm < 0.1 else _fmt_mm(morning.precip_mm)
            d.text((cx, rcy), txt, font=f_val, fill=PRECIP_INK, anchor="mm")

        # column 4: wind gusts
        (x0, cx, x1) = col_x[4]
        d.text((cx, rcy), "—" if morning.gust_ms is None else str(morning.gust_ms),
               font=f_val, fill=INK, anchor="mm")

    # ---- grid lines ----
    for (x0, cx, x1) in col_x:
        d.line([(x0, grid_top), (x0, grid_bottom)], fill=GRID, width=2)
    d.line([(width - MARGIN, grid_top), (width - MARGIN, grid_bottom)], fill=GRID, width=2)
    for i in range(n_days + 1):
        yy = grid_top + i * ROW_H
        d.line([(MARGIN, yy), (width - MARGIN, yy)], fill=GRID, width=2)

    # ---- footer ----
    d.text((MARGIN, height - MARGIN + 2), labels["source"], font=f_foot, fill=MUTED)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
