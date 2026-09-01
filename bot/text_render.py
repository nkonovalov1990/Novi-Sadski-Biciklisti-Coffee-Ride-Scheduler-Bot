"""Render the morning forecast as Telegram messages.

Two views:
- render_morning_text()       -> HTML, a <pre> monospace list (the default post)
- render_morning_rich_html()  -> rich-message HTML <table> for sendRichMessage (Bot API 10.1)
"""
from __future__ import annotations

import html

from . import i18n
from .weather import DayForecast

MORNING = 1  # daypart index (see weather.DAYPART_HOURS)

# icon category -> emoji
EMOJI = {
    "clear": "☀️",
    "partly": "⛅",
    "cloudy": "☁️",
    "fog": "🌫️",
    "drizzle": "🌦️",
    "rain": "🌧️",
    "snow": "🌨️",
    "thunder": "⛈️",
}


def _emoji(icon: str) -> str:
    return EMOJI.get(icon, "·")


def _temp(t: int) -> str:
    return f"{t:+d}°C"


def _mm(v: float) -> str:
    """One decimal, so the column is a fixed 4 characters (0,0 … 99,9). Only an
    absurd downpour (100 mm in one morning) falls back to whole millimetres."""
    return f"{v:.0f}" if v >= 100 else f"{v:.1f}".replace(".", ",")


DROP = "\U0001F4A7"
MAX_DROPS = 5  # a 2-cell glyph each, so the tail has to stop somewhere

# Eighth-block glyphs, ▏ (1/8) through █ (8/8): a one-character gauge for the
# rich table, where a multi-block bar would stretch the column.
GAUGE = "\u258f\u258e\u258d\u258c\u258b\u258a\u2589\u2588"


def _gauges(values: list[float]) -> list[str]:
    """One glyph per value, its fill showing where that value sits in the column's
    range for the week: ▏ at the week's lowest, █ at its highest. With every value
    equal they are all the minimum, so they all get ▏."""
    if not values:
        return []
    lo, hi = min(values), max(values)
    span = hi - lo
    if span <= 0:
        return [GAUGE[0] for _ in values]
    return [GAUGE[int((v - lo) / span * (len(GAUGE) - 1) + 0.5)] for v in values]


# Absolute rain scale: millimetres in the 09:00–11:00 window -> glyph. Relative
# scaling is wrong for rain — it would draw a week of drizzle as a downpour just
# because 0,3 mm happened to be its maximum.
RAIN_STEPS = [(0.5, 0), (1, 1), (2, 2), (3, 3), (5, 4), (8, 5), (12, 6)]


def _rain_gauges(values: list[float]) -> list[str]:
    """Rain glyphs on the absolute scale; no glyph at all when it stays dry."""
    out = []
    for v in values:
        if v <= 0:
            out.append("")
            continue
        for limit, idx in RAIN_STEPS:
            if v < limit:
                out.append(GAUGE[idx])
                break
        else:
            out.append(GAUGE[7])
    return out
TEMP_W = 3     # width of the temperature field: "+28", " -8", "  0"



def _drops(v: float) -> int:
    """Rain as a trailing bar: one droplet per whole millimetre, nothing below
    1 mm. Capped — beyond the cap the printed number carries the detail."""
    return min(int(v), MAX_DROPS)


def _morning(day: DayForecast):
    return next((p for p in day.dayparts if p.index == MORNING), None)


BAR = "\u258a"  # one block per 2 °C above the week's coldest morning
DEGREES_PER_BAR = 2


def _bars(temps: list[int], degrees_per_bar: int = DEGREES_PER_BAR) -> list[str]:
    """Temperature bars: the coldest morning of the week gets one block, and every
    further `degrees_per_bar` °C adds another. The text view uses a coarse 2 °C step
    (a single degree is noise there, and the line has to stay narrow); the table has
    room for 1 °C. Padded with plain spaces to the longest bar."""
    if not temps:
        return []
    lo = min(temps)
    widths = [(t - lo) // degrees_per_bar + 1 for t in temps]
    pad = max(widths)
    return [BAR * w + " " * (pad - w) for w in widths]


def render_morning_text(days: list[DayForecast], lang: str = "en") -> str:
    """HTML message: bold title + a <pre> monospace block, one line per day."""
    lang = i18n.lang_or_default(lang)
    weekdays = i18n.WEEKDAYS[lang]
    L = i18n.LABELS[lang]
    title = L["morning_note"]
    u_mm = L["unit_mm"]

    entries = [(day, m) for day in days if (m := _morning(day))]
    bars = _bars([m.temp for _, m in entries])
    # width of the mm column follows the week too: a dry week needs no room for
    # a two-digit downpour
    mm_w = max((len(_mm(m.precip_mm)) for _, m in entries), default=3)

    lines = []
    for (day, m), bar in zip(entries, bars):
        name = weekdays[day.day.weekday()]
        temp = (f"{m.temp:+d}" if m.temp else "0").rjust(TEMP_W)  # no "+0"
        # the droplets trail at the end, where a variable length breaks no column
        n = _drops(m.precip_mm)
        rain = f" {DROP * n}" if n else ""
        lines.append(
            f"{name} {_emoji(m.icon)} {temp}\u00b0C {bar} "
            f"{_mm(m.precip_mm):>{mm_w}}{u_mm}{rain}"
        )
    body = html.escape("\n".join(lines))
    return f"<b>{html.escape(title)}</b>\n<pre>{body}</pre>"


def render_morning_rich_html(days: list[DayForecast], lang: str = "en") -> str:
    """Rich-message HTML for sendRichMessage: a real <table> (Bot API 10.1).

    Columns: weekday, condition icon, then temperature, millimetres and wind gusts,
    each paired with a one-character gauge (icon and unit stacked in the heading,
    which spans both cells). Telegram lays the columns out itself, so the numbers
    are right-aligned against left-aligned gauges without any padding tricks.
    """
    lang = i18n.lang_or_default(lang)
    weekdays = i18n.WEEKDAYS[lang]
    L = i18n.LABELS[lang]

    def esc(s: str) -> str:
        return html.escape(str(s), quote=False)

    entries = [(day, m) for day in days if (m := _morning(day))]
    temp_g = _gauges([m.temp for _, m in entries])
    rain_g = _rain_gauges([m.precip_mm for _, m in entries])
    wind_g = _gauges([m.gust_ms for _, m in entries])

    def head(icon: str, unit: str) -> str:
        # unit on the first line, icon under it — 📅 is bottom-aligned so the
        # icons all sit on one line
        return f'<th colspan="2" align="center">{esc(unit)}<br>{icon}</th>'

    rows = [
        "<tr>"
        '<th valign="bottom">\U0001F4C5</th>'   # weekday
        "<th></th>"                             # condition icon
        + head("\U0001F321\uFE0F", "°C")
        + head(DROP, L["unit_mm"])
        + head("\U0001F4A8", L["unit_ms"])
        + "</tr>"
    ]
    for (day, m), tg, rg, wg in zip(entries, temp_g, rain_g, wind_g):
        temp = f"{m.temp:+d}" if m.temp else "0"   # no "+0"
        rows.append(
            "<tr>"
            f"<td>{esc(weekdays[day.day.weekday()])}</td>"
            f'<td align="center">{esc(_emoji(m.icon))}</td>'
            f'<td align="right">{esc(temp)}</td><td align="left">{tg}</td>'
            f'<td align="right">{esc(_mm(m.precip_mm))}</td><td align="left">{rg}</td>'
            f'<td align="right">{esc(m.gust_ms)}</td><td align="left">{wg}</td>'
            "</tr>"
        )

    caption = esc(L["morning_note"])
    return f"<table><caption>{caption}</caption>{''.join(rows)}</table>"
