"""Render the morning forecast as Telegram messages.

Two views:
- render_morning_text()       -> HTML, a <pre> monospace list (the fallback)
- render_morning_rich_html()  -> rich-message HTML <table> for sendRichMessage (Bot API 10.1)

Both show bare numbers: the gauge columns (tally bars, blocks, droplets) were
dropped by request, so a value is read from its figure alone.
"""
from __future__ import annotations

import html

from . import i18n
from .weather import DayForecast, HourForecast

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


UNKNOWN = "—"   # a value the forecast did not provide; never shown as a zero

DROP = "\U0001F4A7"   # heads the millimetres column in the table
TEMP_W = 3            # width of the temperature field: "+28", " -8", "  0"


def _mm(v: float | None) -> str:
    """One decimal, so the column is a fixed 4 characters (0,0 … 99,9). Only an
    absurd downpour (100 mm in one morning) falls back to whole millimetres."""
    if v is None:
        return UNKNOWN
    return f"{v:.0f}" if v >= 100 else f"{v:.1f}".replace(".", ",")


def _num(v) -> str:
    """A value for a table cell — never the literal word None."""
    return UNKNOWN if v is None else str(v)


def _morning(day: DayForecast):
    return next((p for p in day.dayparts if p.index == MORNING), None)


def render_morning_text(days: list[DayForecast], lang: str = "en") -> str:
    """HTML message: bold title + a <pre> monospace block, one line per day."""
    lang = i18n.lang_or_default(lang)
    weekdays = i18n.WEEKDAYS[lang]
    L = i18n.LABELS[lang]
    title = L["morning_note"]
    u_mm = L["unit_mm"]

    entries = [(day, m) for day in days if (m := _morning(day))]
    # the rain cell carries its own unit, so an unknown amount can be a bare "—"
    # rather than a nonsensical "—mm"; the column width follows the week
    rain_cells = [UNKNOWN if m.precip_mm is None else f"{_mm(m.precip_mm)}{u_mm}"
                  for _, m in entries]
    mm_w = max((len(c) for c in rain_cells), default=3)

    lines = []
    for (day, m), cell in zip(entries, rain_cells):
        name = weekdays[day.day.weekday()]
        temp = (f"{m.temp:+d}" if m.temp else "0").rjust(TEMP_W)  # no "+0"
        lines.append(f"{name} {_emoji(m.icon)} {temp}°C {cell:>{mm_w}}")
    body = html.escape("\n".join(lines))
    return f"<b>{html.escape(title)}</b>\n<pre>{body}</pre>"


def render_morning_rich_html(days: list[DayForecast], lang: str = "en") -> str:
    """Rich-message HTML for sendRichMessage: a real <table> (Bot API 10.1).

    Columns: weekday, condition icon, temperature, millimetres, wind gusts. Each
    unit heading sits over its number and shares its right alignment; Telegram
    lays the columns out itself, so no padding tricks are needed.
    """
    lang = i18n.lang_or_default(lang)
    weekdays = i18n.WEEKDAYS[lang]
    L = i18n.LABELS[lang]

    def esc(s: str) -> str:
        return html.escape(str(s), quote=False)

    entries = [(day, m) for day in days if (m := _morning(day))]

    def head(icon: str, unit: str) -> str:
        return f'<th align="right">{esc(unit)}<br>{icon}</th>'

    rows = [
        "<tr>"
        '<th align="left" valign="bottom">\U0001F4C5</th>'   # weekday
        "<th></th>"                             # condition icon
        + head("\U0001F321️", "°C")
        + head(DROP, L["unit_mm"])
        + head("\U0001F4A8", L["unit_ms"])
        + "</tr>"
    ]
    for day, m in entries:
        temp = f"{m.temp:+d}" if m.temp else "0"   # no "+0"
        rows.append(
            "<tr>"
            f'<td align="left">{esc(weekdays[day.day.weekday()])}</td>'
            f'<td align="center">{esc(_emoji(m.icon))}</td>'
            f'<td align="right">{esc(temp)}</td>'
            f'<td align="right">{esc(_mm(m.precip_mm))}</td>'
            f'<td align="right">{esc(_num(m.gust_ms))}</td>'
            "</tr>"
        )

    caption = esc(L["morning_note"])
    return f"<table><caption>{caption}</caption>{''.join(rows)}</table>"


# --- the antikafa evening: same columns, but a row per clock hour ---

CLOCK = "\U0001F552"   # heads the hour column, where the weekly table has 📅


def _temp_cell(t: int | None) -> str:
    """Signed temperature, with no "+0" and a dash when the hour has no value."""
    if t is None:
        return UNKNOWN
    return f"{t:+d}" if t else "0"


def render_hours_text(hours: list[HourForecast], title: str,
                      lang: str = "en") -> str:
    """HTML message: bold title + a <pre> block, one line per hour."""
    lang = i18n.lang_or_default(lang)
    u_mm = i18n.LABELS[lang]["unit_mm"]

    rain_cells = [UNKNOWN if h.precip_mm is None else f"{_mm(h.precip_mm)}{u_mm}"
                  for h in hours]
    mm_w = max((len(c) for c in rain_cells), default=3)

    lines = []
    for h, cell in zip(hours, rain_cells):
        temp = _temp_cell(h.temp).rjust(TEMP_W)
        lines.append(f"{h.hour:02d}:00 {_emoji(h.icon)} {temp}°C {cell:>{mm_w}}")
    body = html.escape("\n".join(lines))
    return f"<b>{html.escape(title)}</b>\n<pre>{body}</pre>"


def render_hours_rich_html(hours: list[HourForecast], title: str,
                           lang: str = "en") -> str:
    """Rich-message <table> for one evening: hour, condition, °C, mm, gusts."""
    lang = i18n.lang_or_default(lang)
    L = i18n.LABELS[lang]

    def esc(s: str) -> str:
        return html.escape(str(s), quote=False)

    def head(icon: str, unit: str) -> str:
        return f'<th align="right">{esc(unit)}<br>{icon}</th>'

    rows = [
        "<tr>"
        f'<th align="left" valign="bottom">{CLOCK}</th>'
        "<th></th>"
        + head("\U0001F321️", "°C")
        + head(DROP, L["unit_mm"])
        + head("\U0001F4A8", L["unit_ms"])
        + "</tr>"
    ]
    for h in hours:
        rows.append(
            "<tr>"
            f'<td align="left">{h.hour:02d}:00</td>'
            f'<td align="center">{esc(_emoji(h.icon))}</td>'
            f'<td align="right">{esc(_temp_cell(h.temp))}</td>'
            f'<td align="right">{esc(_mm(h.precip_mm))}</td>'
            f'<td align="right">{esc(_num(h.gust_ms))}</td>'
            "</tr>"
        )
    return f"<table><caption>{esc(title)}</caption>{''.join(rows)}</table>"
