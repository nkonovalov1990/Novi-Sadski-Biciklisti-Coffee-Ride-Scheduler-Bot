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
                header: str, lang: str, tie: str = "",
                day_tie: str = "") -> str:
    """The location part of an announcement, under a caller-supplied header.

    Option texts can be written by anyone in the chat (polls allow adding
    answers), so they are HTML-escaped here — the announcement is sent with
    parse_mode=HTML and must not let a poll option inject markup.
    """
    lang = lang_or_default(lang)
    L = LABELS[lang]
    if winner is None:
        return f"📍 {L['place_none']}"
    lines = [f"📍 {html.escape(winner)}"]
    if day_tie:                      # the lot for the day, right under it
        lines += ["", day_tie]
    if tally:
        lines += ["", header]
        lines += [f"• {html.escape(text)} — {n}" for text, n in tally]
    if tie:
        lines += ["", tie]
    return "\n".join(lines)


def place_from_block(text: str | None, lang: str) -> str | None:
    """The winning place back out of a stored place_block(), or None."""
    first = (text or "").split("\n", 1)[0]
    none = LABELS[lang_or_default(lang)]["place_none"]
    if not first.startswith("📍 ") or first == f"📍 {none}":
        return None
    return html.unescape(first[2:])


def weekday_name(weekday: int, lang: str) -> str:
    """As the poll spelled it, so the tie note matches what people voted on."""
    return WEEKDAYS_FULL[lang_or_default(lang)][weekday]


def weekday_acc(weekday: int, lang: str) -> str:
    """«за вторник и среду» — the listing form, not the poll's own."""
    return DAYS_ACC[lang_or_default(lang)][weekday]


def coffee_place_header(weekday: int, lang: str) -> str:
    lang = lang_or_default(lang)
    return LABELS[lang]["place_header"].format(day=DAYS_ACC[lang][weekday])


# ---- antikafa: an ad-hoc Saturday/Sunday evening, run by command ----

def antikafa_question(weekday: int, lang: str) -> str:
    """«Антикафа в субботу?» — the day is fixed by the command, not voted on, so
    the only question is whether people are coming. The result message drops the
    question mark: by then it is an answer, not a question."""
    lang = lang_or_default(lang)
    return f"{LABELS[lang]['antikafa']} {COFFEE[lang]['days'][weekday]}?"


def antikafa_text(weekday: int, lang: str) -> str:
    lang = lang_or_default(lang)
    c = COFFEE[lang]
    return f"🍷 {LABELS[lang]['antikafa']} {c['days'][weekday]}"


def antikafa_place_header(lang: str) -> str:
    return LABELS[lang_or_default(lang)]["anti_place_header"]


def evening_title(weekday: int, first_hour: int, last_hour: int, lang: str) -> str:
    """«Погода в субботу с 18:00 до 23:00»."""
    lang = lang_or_default(lang)
    return LABELS[lang]["evening_note"].format(
        day=COFFEE[lang]["days"][weekday],
        start=f"{first_hour}:00", end=f"{last_hour}:00")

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
        "calendar_link": "Add to your calendar",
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
        "antikafa": "Antikafa",
        "anti_place_question": "Where is the antikafa?",
        "anti_place_header": "Votes from those who said «Да»:",
        "anti_none": "Nobody is in — no antikafa this time.",
        "anti_no_poll": "There's no open antikafa poll in this chat.",
        "evening_note": "Weather {day} from {start} to {end}",
        "and": "and",
        "tie_coin": "🪙 For {names} — {n} {votes} each. Tossed a coin → {winner}",
        "tie_dice": "🎲 For {names} — {n} {votes} each. Rolled a die → {winner}",
        "anniversary": (
            "🎂 Happy anniversary!\n\n"
            "On 25 July 2025 we had our first kafa — that is where this chat "
            "began.\nTogether for {years} now.\n\n"
            "Thank you to everyone who came along. Those who dropped by once, "
            "and those who are with us almost every week.\n\n"
            "Peace to all! 🚲 ☕ ☮️"
        ),
    },
    "ru": {
        "calendar_link": "Добавить в свой календарь",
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
        "antikafa": "Антикафа",
        "anti_place_question": "Где антикафа?",
        "anti_place_header": "Голоса тех, кто ответил «Да»:",
        "anti_none": "Никто не собрался — антикафы не будет.",
        "anti_no_poll": "В этом чате нет открытого опроса про антикафу.",
        "evening_note": "Погода {day} с {start} до {end}",
        "and": "и",
        "tie_coin": "🪙 За {names} — по {n} {votes}. Подбросил монетку → {winner}",
        "tie_dice": "🎲 За {names} — по {n} {votes}. Бросил кубик → {winner}",
        "anniversary": (
            "🎂 Сегодня годовщина!\n\n"
            "25 июля 2025 года была первая кафа — с неё начался этот чат.\n"
            "Вместе уже {years}.\n\n"
            "Спасибо всем, кто приезжал. Тем, кто заглянул на один раз, и тем, "
            "кто с нами почти каждую неделю.\n\n"
            "Всем мир! 🚲 ☕ ☮️"
        ),
    },
    "sr": {
        "calendar_link": "Dodaj u svoj kalendar",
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
        "antikafa": "Antikafa",
        "anti_place_question": "Gde je antikafa?",
        "anti_place_header": "Glasovi onih koji su rekli «Да»:",
        "anti_none": "Niko se nije prijavio — nema antikafe.",
        "anti_no_poll": "U ovom četu nema otvorene ankete o antikafi.",
        "evening_note": "Vreme {day} od {start} do {end}",
        "and": "i",
        "tie_coin": "🪙 Za {names} — po {n} {votes}. Bacio novčić → {winner}",
        "tie_dice": "🎲 Za {names} — po {n} {votes}. Bacio kockicu → {winner}",
        "anniversary": (
            "🎂 Danas je godišnjica!\n\n"
            "25. jula 2025. bila je prva kafa — tu je počeo ovaj čet.\n"
            "Zajedno već {years}.\n\n"
            "Hvala svima koji su dolazili. I onima koji su svratili jednom, i "
            "onima koji su s nama skoro svake nedelje.\n\n"
            "Mir svima! 🚲 ☕ ☮️"
        ),
    },
}


# The first kafa, 25 July 2025 — the chat's birthday.
FIRST_COFFEE_YEAR, FIRST_COFFEE_MONTH, FIRST_COFFEE_DAY = 2025, 7, 25

# (1, 2-4, 5+): Russian and Serbian decline alike; English only needs 1 vs rest.
YEAR_FORMS = {
    "ru": ("год", "года", "лет"),
    "sr": ("godina", "godine", "godina"),
    "en": ("year", "years", "years"),
}


VOTE_FORMS = {
    "ru": ("голос", "голоса", "голосов"),
    "sr": ("glas", "glasa", "glasova"),
    "en": ("vote", "votes", "votes"),
}


def _plural(n: int, one: str, few: str, many: str) -> str:
    if 11 <= n % 100 <= 14:
        return many
    if n % 10 == 1:
        return one
    if 2 <= n % 10 <= 4:
        return few
    return many


def years_old(n: int, lang: str) -> str:
    return f"{n} {_plural(n, *YEAR_FORMS[lang_or_default(lang)])}"


def tie_note(tied: list[str], votes: int, winner: str, lang: str) -> str:
    """«За A и B — по 3 голоса. Подбросил монетку → A»

    A coin for two places, a die for more. Names come from poll options anyone
    can write, so they are escaped like the rest of the announcement.
    """
    lang = lang_or_default(lang)
    L = LABELS[lang]
    safe = [html.escape(t) for t in tied]
    names = f" {L['and']} ".join([", ".join(safe[:-1]), safe[-1]] if len(safe) > 2
                                 else safe)
    key = "tie_coin" if len(tied) == 2 else "tie_dice"
    return L[key].format(names=names, n=votes,
                         votes=_plural(votes, *VOTE_FORMS[lang]),
                         winner=html.escape(winner))


def anniversary_text(years: int, lang: str) -> str:
    lang = lang_or_default(lang)
    return LABELS[lang]["anniversary"].format(years=years_old(years, lang))


def lang_or_default(lang: str) -> str:
    return lang if lang in LABELS else "en"
