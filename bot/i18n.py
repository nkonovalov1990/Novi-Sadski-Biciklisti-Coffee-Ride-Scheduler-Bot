"""Localized strings for the image labels and poll options."""
from __future__ import annotations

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
        "coffee_cancelled": "❌ No coffee this week",
        "coffee_cancel_none": "There's no active poll to cancel right now.",
        "coffee_cancel_already": "Coffee is already cancelled this week.",
    },
    "ru": {
        "title": "Погода в {city} на 7 дней",
        "morning_note": "Погода в утренние часы: прогноз на неделю",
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
        "coffee_cancelled": "❌ Кофе на этой неделе отменён",
        "coffee_cancel_none": "Сейчас нет активного опроса для отмены.",
        "coffee_cancel_already": "Кофе на этой неделе уже отменён.",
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
        "coffee_cancelled": "❌ Nema kafe ove nedelje",
        "coffee_cancel_none": "Trenutno nema aktivne ankete za otkazivanje.",
        "coffee_cancel_already": "Kafa je već otkazana ove nedelje.",
    },
}


def lang_or_default(lang: str) -> str:
    return lang if lang in LABELS else "en"
