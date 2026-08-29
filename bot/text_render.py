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
TEMP_W = 3     # width of the temperature field: "+28", " -8", "  0"

# How many monospace cells an emoji glyph occupies *as the client draws it* —
# both the condition icon and the droplet. The header puts blanks where the rows
# put an emoji, so this has to match or both labels drift sideways together.
# Drop to 1 if a client renders emoji half-width.
EMOJI_CELLS = 2


def _drops(v: float) -> int:
    """Rain as a trailing bar: one droplet per whole millimetre, nothing below
    1 mm. Capped — beyond the cap the printed number carries the detail."""
    return min(int(v), MAX_DROPS)


def _morning(day: DayForecast):
    return next((p for p in day.dayparts if p.index == MORNING), None)


BAR = "\u258a"  # one block per 2 °C above the week's coldest morning
DEGREES_PER_BAR = 2


def _bars(temps: list[int]) -> list[str]:
    """Temperature bars: the coldest morning of the week gets one block, and every
    further 2 °C adds another. The chart answers "which day is warmer" — a single
    degree is noise — and the coarser step keeps the line narrow. Padded with plain
    spaces (one monospace cell, like the block glyph) to the longest bar."""
    if not temps:
        return []
    lo = min(temps)
    widths = [(t - lo) // DEGREES_PER_BAR + 1 for t in temps]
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

    bar_w = len(bars[0]) if bars else 1
    # Header labels are right-aligned to their columns: the "C" lands under the
    # last digit of the temperature, the last "м" under the last digit of the
    # millimetres. Positions are computed from the same layout as the rows, so
    # they follow any change in the bar or millimetre width.
    lead = 2 + 1 + EMOJI_CELLS + 1            # weekday, space, emoji, space
    temp_end = lead + TEMP_W                  # right edge of the temperature
    mm_end = temp_end + 1 + bar_w + 1 + mm_w  # right edge of the millimetres
    rain_label = f"{DROP}{u_mm}"
    rain_cells = EMOJI_CELLS + len(u_mm)      # the droplet is an emoji glyph too
    lines = [
        " " * lead + "°C".rjust(TEMP_W)
        + " " * (mm_end - rain_cells - temp_end)
        + rain_label
    ]

    for (day, m), bar in zip(entries, bars):
        name = weekdays[day.day.weekday()]
        temp = (f"{m.temp:+d}" if m.temp else "0").rjust(TEMP_W)  # no "+0"
        # the droplets trail at the end, where a variable length breaks no column
        n = _drops(m.precip_mm)
        rain = f" {DROP * n}" if n else ""
        lines.append(
            f"{name} {_emoji(m.icon)} {temp} {bar} "
            f"{_mm(m.precip_mm):>{mm_w}}{rain}"
        )
    body = html.escape("\n".join(lines))
    return f"<b>{html.escape(title)}</b>\n<pre>{body}</pre>"


def render_morning_rich_html(days: list[DayForecast], lang: str = "en") -> str:
    """Rich-message HTML for sendRichMessage: a real <table> (Bot API 10.1).

    Telegram renders this as a native bordered, striped table with proper column
    alignment — no monospace tricks needed.
    """
    lang = i18n.lang_or_default(lang)
    weekdays = i18n.WEEKDAYS[lang]
    L = i18n.LABELS[lang]

    def esc(s: str) -> str:
        return html.escape(str(s), quote=False)

    headers = [L["col_day"], L["col_sky"], L["col_temp"], L["col_precip"], L["col_wind"]]
    head_cells = "".join(f"<th>{esc(h)}</th>" for h in headers)
    rows = [f"<tr>{head_cells}</tr>"]

    for day in days:
        m = _morning(day)
        if not m:
            continue
        rows.append(
            "<tr>"
            f"<td>{esc(weekdays[day.day.weekday()])}</td>"
            f'<td align="center">{esc(_emoji(m.icon))}</td>'
            f'<td align="right">{esc(_temp(m.temp))}</td>'
            f'<td align="right">{esc(_mm(m.precip_mm))}</td>'
            f'<td align="right">{esc(m.gust_ms)}</td>'
            "</tr>"
        )

    caption = esc(L["morning_note"])
    return f"<table bordered striped><caption>{caption}</caption>{''.join(rows)}</table>"
