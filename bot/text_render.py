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
    return f"{v:.1f}".replace(".", ",")


def _morning(day: DayForecast):
    return next((p for p in day.dayparts if p.index == MORNING), None)


def render_morning_text(days: list[DayForecast], lang: str = "en") -> str:
    """HTML message: bold title + a <pre> monospace block, one line per day."""
    lang = i18n.lang_or_default(lang)
    weekdays = i18n.WEEKDAYS[lang]
    L = i18n.LABELS[lang]
    title = L["morning_note"]
    u_mm, u_ms = L["unit_mm"], L["unit_ms"]

    lines = []
    for day in days:
        m = _morning(day)
        if not m:
            continue
        name = weekdays[day.day.weekday()]
        temp = f"{m.temp:+d}".rjust(3) + "°C"   # align the numeric part
        lines.append(
            f"{name} {_emoji(m.icon)} {temp} 💧{_mm(m.precip_mm)}{u_mm} 💨{m.gust_ms}{u_ms}"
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
