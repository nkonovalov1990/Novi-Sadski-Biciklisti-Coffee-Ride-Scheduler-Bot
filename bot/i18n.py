"""Localized strings for the image labels and poll options."""
from __future__ import annotations

import html

# Weekday names indexed by Python's weekday() (0=Mon .. 6=Sun)
WEEKDAYS = {
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    "ru": ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"],
    "sr": ["Pon", "Uto", "Sre", "Čet", "Pet", "Sub", "Ned"],
}

# Full weekday names (used to map poll-option text back to a weekday)
WEEKDAYS_FULL = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "ru": ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"],
    "sr": ["Ponedeljak", "Utorak", "Sreda", "Četvrtak", "Petak", "Subota", "Nedelja"],
}

# Coffee announcement phrasing: word + per-weekday "<preposition><day>" (accusative)
COFFEE = {
    "en": {"word": "Coffee", "days": [
        "on Monday", "on Tuesday", "on Wednesday", "on Thursday",
        "on Friday", "on Saturday", "on Sunday"]},
    "ru": {"word": "Кофе", "days": [
        "в понедельник", "во вторник", "в среду", "в четверг",
        "в пятницу", "в субботу", "в воскресенье"]},
    "sr": {"word": "Kafa", "days": [
        "u ponedeljak", "u utorak", "u sredu", "u četvrtak",
        "u petak", "u subotu", "u nedelju"]},
}


# Weekday in the accusative, for "кто выбрал <день>" — no preposition, unlike
# COFFEE["days"], which carries one ("во вторник").
DAYS_ACC = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday",
           "Friday", "Saturday", "Sunday"],
    "ru": ["понедельник", "вторник", "среду", "четверг",
           "пятницу", "субботу", "воскресенье"],
    "sr": ["ponedeljak", "utorak", "sredu", "četvrtak",
           "petak", "subotu", "nedelju"],
}


def name_to_weekday(text: str) -> int | None:
    """Map a poll-option text (full or abbreviated day name, any language) to 0..6."""
    key = text.strip().lower()
    for table in (WEEKDAYS_FULL, WEEKDAYS):
        for names in table.values():
            for i, name in enumerate(names):
                if name.lower() == key:
                    return i
    return None


def coffee_text(weekday: int, lang: str) -> str:
    c = COFFEE[lang_or_default(lang)]
    return f"☕ {c['word']} {c['days'][weekday]}"


def place_block(winner: str | None, tally: list[tuple[str, int]],
                weekday: int, lang: str) -> str:
    """The location part of the weekly announcement.

    Option texts can be written by anyone in the chat (polls allow adding
    answers), so they are HTML-escaped here — the announcement is sent with
    parse_mode=HTML and must not let a poll option inject markup.
    """
    lang = lang_or_default(lang)
    L = LABELS[lang]
    if winner is None:
        return f"📍 {L['place_none']}"
    lines = [f"📍 {html.escape(winner)}"]
    if tally:
        lines.append("")
        lines.append(L["place_header"].format(day=DAYS_ACC[lang][weekday]))
        lines += [f"• {html.escape(text)} — {n}" for text, n in tally]
    return "\n".join(lines)

# Month names indexed by month number (1..12); index 0 unused
MONTHS = {
    "en": ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "ru": ["", "янв", "фев", "мар", "апр", "май", "июн",
           "июл", "авг", "сен", "окт", "ноя", "дек"],
    "sr": ["", "jan", "feb", "mar", "apr", "maj", "jun",
           "jul", "avg", "sep", "okt", "nov", "dec"],
}

DAYPARTS = {
    "en": ["Night", "Morning", "Day", "Evening"],
    "ru": ["Ночь", "Утро", "День", "Вечер"],
    "sr": ["Noć", "Jutro", "Dan", "Veče"],
}

LABELS = {
    "en": {
        "title": "Weather in {city} — 7 days",
        "morning_note": "Morning forecast",
        "temp": "Temperature, °C",
        "wind": "Wind gusts, m/s",
        "precip": "Precipitation, mm",
        "unit_mm": "mm",
        "unit_ms": "m/s",
        "col_day": "Day",
        "col_sky": "Sky",
        "col_temp": "Temp, °C",
        "col_precip": "Precip, mm",
        "col_wind": "Wind, m/s",
        "source": "Source: Open-Meteo",
        "coffee_cancel_none": "There's no active poll to cancel right now.",
        "coffee_cancel_already": "Coffee is already cancelled this week.",
        "place_question": "Where? You can pick several options",
        "place_none": "No location picked — let's agree in the chat",
        "place_header": "Votes from those who picked {day}:",
    },
    "ru": {
        "title": "Погода в {city} на 7 дней",
        "morning_note": "Погода в утренние часы с 9:00 до 11:00",
        "temp": "Температура, °C",
        "wind": "Порывы ветра, м/с",
        "precip": "Осадки, мм",
        "unit_mm": "мм",
        "unit_ms": "м/с",
        "col_day": "День",
        "col_sky": "Небо",
        "col_temp": "Темп., °C",
        "col_precip": "Осадки, мм",
        "col_wind": "Ветер, м/с",
        "source": "Источник: Open-Meteo",
        "coffee_cancel_none": "Сейчас нет активного опроса для отмены.",
        "coffee_cancel_already": "Кофе на этой неделе уже отменён.",
        "place_question": "Где кафа? Можно выбрать несколько вариантов",
        "place_none": "Место не выбрали — договоримся в чате",
        "place_header": "Голоса тех, кто выбрал {day}:",
    },
    "sr": {
        "title": "Vreme u {city} — 7 dana",
        "morning_note": "Jutarnja prognoza",
        "temp": "Temperatura, °C",
        "wind": "Udari vetra, m/s",
        "precip": "Padavine, mm",
        "unit_mm": "mm",
        "unit_ms": "m/s",
        "col_day": "Dan",
        "col_sky": "Nebo",
        "col_temp": "Temp., °C",
        "col_precip": "Padav., mm",
        "col_wind": "Vetar, m/s",
        "source": "Izvor: Open-Meteo",
        "coffee_cancel_none": "Trenutno nema aktivne ankete za otkazivanje.",
        "coffee_cancel_already": "Kafa je već otkazana ove nedelje.",
        "place_question": "Gde? Možete izabrati više opcija",
        "place_none": "Mesto nije izabrano — dogovorićemo se u četu",
        "place_header": "Glasovi onih koji su izabrali {day}:",
    },
}


def lang_or_default(lang: str) -> str:
    return lang if lang in LABELS else "en"
