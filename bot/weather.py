"""Fetch forecasts from Open-Meteo.

Two shapes: a 7-day forecast folded into dayparts (the weekly coffee post),
and the raw hours of one day's window (the antikafa post)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

# Daypart -> hours it covers (local time). Hours outside every range are ignored.
# The image shows the Morning daypart only — kept narrow at 09:00–11:00.
DAYPART_HOURS = {
    0: range(0, 6),    # Night   00:00–05:59
    1: range(9, 12),   # Morning 09:00–11:00
    2: range(12, 18),  # Day     12:00–17:59
    3: range(18, 24),  # Evening 18:00–23:59
}

# WMO weather code -> (icon category, severity). Highest severity in a daypart wins.
# Categories: clear, partly, cloudy, fog, drizzle, rain, snow, thunder
_CODE_MAP = {
    0: ("clear", 0),
    1: ("partly", 1), 2: ("partly", 1),
    3: ("cloudy", 2),
    45: ("fog", 3), 48: ("fog", 3),
    51: ("drizzle", 4), 53: ("drizzle", 4), 55: ("drizzle", 4),
    56: ("drizzle", 4), 57: ("drizzle", 4),
    61: ("rain", 5), 63: ("rain", 5), 65: ("rain", 6),
    66: ("rain", 5), 67: ("rain", 6),
    80: ("rain", 5), 81: ("rain", 5), 82: ("rain", 6),
    71: ("snow", 5), 73: ("snow", 5), 75: ("snow", 6),
    77: ("snow", 5), 85: ("snow", 5), 86: ("snow", 6),
    95: ("thunder", 7), 96: ("thunder", 8), 99: ("thunder", 8),
}


def code_to_icon(code: int) -> str:
    return _CODE_MAP.get(code, ("cloudy", 2))[0]


@dataclass
class DaypartForecast:
    index: int                  # 0=night .. 3=evening
    temp: int                   # representative temperature, °C
    icon: str                   # icon category, "unknown" when no codes arrived
    precip_mm: float | None     # total precipitation, None when unknown
    gust_ms: int | None         # max wind gust m/s, None when unknown


@dataclass
class DayForecast:
    day: date
    dayparts: list[DaypartForecast]


@dataclass
class HourForecast:
    """One clock hour, unaggregated — a row of the antikafa evening table."""
    hour: int                   # 0..23, local time
    temp: int | None            # °C, None when the forecast had no value
    icon: str                   # icon category, "unknown" when no code arrived
    precip_mm: float | None
    gust_ms: int | None


# The antikafa window: 18:00 through 23:00 inclusive.
EVENING_HOURS = range(18, 24)

# Open-Meteo refuses a longer horizon than this.
MAX_FORECAST_DAYS = 16


def _request_hourly(latitude: float, longitude: float, timezone: str,
                    days: int) -> dict:
    import requests

    params = {
        "latitude": latitude,
        "longitude": longitude,
        "timezone": timezone,
        "forecast_days": days,
        "wind_speed_unit": "ms",
        "hourly": "temperature_2m,precipitation,weather_code,wind_gusts_10m",
    }
    resp = requests.get(OPEN_METEO_URL, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()["hourly"]


def fetch_forecast(latitude: float, longitude: float, timezone: str,
                   days: int = 7) -> list[DayForecast]:
    """Fetch hourly data and fold it into per-day, per-daypart forecasts."""
    return _aggregate(_request_hourly(latitude, longitude, timezone, days))


def fetch_day_hours(latitude: float, longitude: float, timezone: str,
                    day: date, today: date,
                    hours: range = EVENING_HOURS) -> list[HourForecast]:
    """The raw hours of one day's window, newest API data, no aggregation.

    `today` is the bot's own idea of the current date (its TIMEZONE clock), used
    only to work out how far ahead to ask for.
    """
    span = max(1, min((day - today).days + 1, MAX_FORECAST_DAYS))
    return _hours(_request_hourly(latitude, longitude, timezone, span), day, hours)


def _hours(hourly: dict, day: date, hours: range) -> list[HourForecast]:
    times = [datetime.fromisoformat(t) for t in hourly["time"]]
    temps = hourly["temperature_2m"]
    precs = hourly["precipitation"]
    codes = hourly["weather_code"]
    gusts = hourly["wind_gusts_10m"]

    out: list[HourForecast] = []
    for i, ts in enumerate(times):
        if ts.date() != day or ts.hour not in hours:
            continue
        out.append(HourForecast(
            hour=ts.hour,
            # as in _aggregate: a missing value stays missing, never a zero
            temp=None if temps[i] is None else round(temps[i]),
            icon="unknown" if codes[i] is None else code_to_icon(int(codes[i])),
            precip_mm=None if precs[i] is None else round(precs[i], 1),
            gust_ms=None if gusts[i] is None else round(gusts[i]),
        ))
    return sorted(out, key=lambda h: h.hour)


def _aggregate(hourly: dict) -> list[DayForecast]:
    times = [datetime.fromisoformat(t) for t in hourly["time"]]
    temps = hourly["temperature_2m"]
    precs = hourly["precipitation"]
    codes = hourly["weather_code"]
    gusts = hourly["wind_gusts_10m"]

    # buckets[day][daypart] -> dict of accumulators
    buckets: dict[date, dict[int, dict]] = {}
    for i, ts in enumerate(times):
        dp = _which_daypart(ts.hour)
        if dp is None:  # hour not covered by any daypart -> ignore
            continue
        # accumulators start as None so "no data arrived" stays distinguishable
        # from a genuine zero — reporting a missing hour as 0,0 mm would tell the
        # group it is dry when nobody knows
        b = buckets.setdefault(ts.date(), {}).setdefault(
            dp, {"temps": [], "precip": None, "gust": None, "codes": []}
        )
        if temps[i] is not None:
            b["temps"].append(temps[i])
        if precs[i] is not None:
            b["precip"] = (b["precip"] or 0.0) + precs[i]
        if gusts[i] is not None:
            b["gust"] = gusts[i] if b["gust"] is None else max(b["gust"], gusts[i])
        if codes[i] is not None:
            b["codes"].append(int(codes[i]))

    result: list[DayForecast] = []
    for day in sorted(buckets):
        dayparts = []
        for dp in range(4):
            b = buckets[day].get(dp)
            if not b or not b["temps"]:
                continue
            dayparts.append(DaypartForecast(
                index=dp,
                temp=round(sum(b["temps"]) / len(b["temps"])),
                icon=_dominant_icon(b["codes"]),
                precip_mm=None if b["precip"] is None else round(b["precip"], 1),
                gust_ms=None if b["gust"] is None else round(b["gust"]),
            ))
        if dayparts:
            result.append(DayForecast(day=day, dayparts=dayparts))
    return result


def _which_daypart(hour: int) -> int | None:
    for dp, hours in DAYPART_HOURS.items():
        if hour in hours:
            return dp
    return None


def _dominant_icon(codes: list[int]) -> str:
    """Pick the most significant (highest severity) condition in the window."""
    if not codes:
        return "unknown"   # no data is not the same as overcast
    worst = max(codes, key=lambda c: _CODE_MAP.get(c, ("cloudy", 2))[1])
    return code_to_icon(worst)
