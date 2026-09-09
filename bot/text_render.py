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
    "unknown": "·",     # the forecast carried no weather code for this window
}


def _emoji(icon: str) -> str:
    return EMOJI.get(icon, "·")


def _temp(t: int) -> str:
    return f"{t:+d}°C"


UNKNOWN = "—"   # a value the forecast did not provide; never shown as a zero


def _mm(v: float | None) -> str:
    """One decimal, so the column is a fixed 4 characters (0,0 … 99,9). Only an
    absurd downpour (100 mm in one morning) falls back to whole millimetres."""
    if v is None:
        return UNKNOWN
    return f"{v:.0f}" if v >= 100 else f"{v:.1f}".replace(".", ",")


DROP = "\U0001F4A7"
MAX_DROPS = 5  # a 2-cell glyph each, so the tail has to stop somewhere
TEMP_W = 3     # width of the temperature field: "+28", " -8", "  0"


def _drops(v: float | None) -> int:
    """Rain for the text view: one droplet per whole millimetre, none below 1 mm
    and none at all when the amount is unknown."""
    return 0 if v is None else min(int(v), MAX_DROPS)

# Tally bars for the rich table. A table column stretches to its widest cell, so
# every scale is capped — past the cap the number beside the bar carries the detail.
TALLY = "|"
MAX_TALLY = 5


def _clip(n: int) -> str:
    return TALLY * max(0, min(n, MAX_TALLY))


def _num(v) -> str:
    """A value for a table cell — never the literal word None."""
    return UNKNOWN if v is None else str(v)


def _relative_tally(values: list[float | None]) -> list[str]:
    """Compared within the week: one bar for the lowest value of the column, the full
    MAX_TALLY for the highest, everything between spread evenly and rounded. Absolute
    bars would be meaningless here — 30 °C is not "30 units of warm", and a fixed bar
    per m/s pins every ordinary breeze to the cap. With all values equal they are all
    the minimum, so they all get one bar."""
    known = [v for v in values if v is not None]
    if not known:
        return ["" for _ in values]
    lo, hi = min(known), max(known)
    if hi == lo:
        return ["" if v is None else TALLY for v in values]
    span = hi - lo
    return ["" if v is None
            else TALLY * (1 + int((v - lo) / span * (MAX_TALLY - 1) + 0.5))
            for v in values]


def _rain_tally(precips: list[float]) -> list[str]:
    """Rain on an absolute scale — one bar per whole millimetre, nothing when dry.
    Absolute because relative scaling would draw a week of drizzle as a downpour."""
    return ["" if v is None or v <= 0 else _clip(int(v)) for v in precips]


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
    # the rain cell carries its own unit, so an unknown amount can be a bare "—"
    # rather than a nonsensical "—mm"; the column width follows the week
    rain_cells = [UNKNOWN if m.precip_mm is None else f"{_mm(m.precip_mm)}{u_mm}"
                  for _, m in entries]
    mm_w = max((len(c) for c in rain_cells), default=3)

    lines = []
    for (day, m), bar, cell in zip(entries, bars, rain_cells):
        name = weekdays[day.day.weekday()]
        temp = (f"{m.temp:+d}" if m.temp else "0").rjust(TEMP_W)  # no "+0"
        # the droplets trail at the end, where a variable length breaks no column
        n = _drops(m.precip_mm)
        rain = f" {DROP * n}" if n else ""
        lines.append(
            f"{name} {_emoji(m.icon)} {temp}\u00b0C {bar} {cell:>{mm_w}}{rain}"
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
    temp_g = _relative_tally([m.temp for _, m in entries])
    rain_g = _rain_tally([m.precip_mm for _, m in entries])
    wind_g = _relative_tally([m.gust_ms for _, m in entries])

    def head(icon: str, unit: str) -> str:
        # The label goes over the number and is right-aligned with it, exactly like
        # the value below; the tally column next to it gets an empty heading.
        return f'<th align="right">{esc(unit)}<br>{icon}</th><th></th>'

    rows = [
        "<tr>"
        '<th align="left" valign="bottom">\U0001F4C5</th>'   # weekday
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
            f'<td align="left">{esc(weekdays[day.day.weekday()])}</td>'
            f'<td align="center">{esc(_emoji(m.icon))}</td>'
            f'<td align="right">{esc(temp)}</td><td align="left">{tg}</td>'
            f'<td align="right">{esc(_mm(m.precip_mm))}</td><td align="left">{rg}</td>'
            f'<td align="right">{esc(_num(m.gust_ms))}</td><td align="left">{wg}</td>'
            "</tr>"
        )

    caption = esc(L["morning_note"])
    return f"<table><caption>{caption}</caption>{''.join(rows)}</table>"
