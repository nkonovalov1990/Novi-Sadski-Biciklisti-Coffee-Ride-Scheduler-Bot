"""Static sample data so the image can be previewed offline (no network)."""
from __future__ import annotations

from datetime import date, timedelta

from .weather import DayForecast, DaypartForecast

# Roughly mirrors the reference screenshot (hot week, storms early on).
_PATTERN = [
    # (icons night/morning/day/evening, temps, precip, gusts)
    (["partly", "clear", "thunder", "fog"],   [21, 25, 30, 20], [0.05, 0.7, 5.9, 3.3], [3, 4, 4, 2]),
    (["partly", "clear", "thunder", "cloudy"],[20, 23, 30, 24], [1.0, 2.8, 0.0, 1.5],  [3, 3, 5, 5]),
    (["partly", "clear", "partly", "cloudy"], [21, 24, 32, 26], [0, 0, 0, 0],          [3, 5, 5, 5]),
    (["partly", "clear", "partly", "clear"],  [20, 26, 34, 26], [0, 0, 0, 0],          [3, 2, 5, 4]),
    (["clear", "clear", "partly", "cloudy"],  [20, 26, 34, 27], [0, 0, 0, 0],          [3, 4, 6, 5]),
    (["clear", "clear", "partly", "clear"],   [19, 27, 34, 27], [0, 0, 0, 0],          [4, 4, 5, 1]),
    (["clear", "clear", "partly", "clear"],   [20, 28, 35, 29], [0, 0, 0, 0],          [4, 5, 6, 4]),
]


def sample_days() -> list[DayForecast]:
    start = date.today()
    out: list[DayForecast] = []
    for i, (icons, temps, precip, gusts) in enumerate(_PATTERN):
        parts = [
            DaypartForecast(index=j, temp=temps[j], icon=icons[j],
                            precip_mm=precip[j], gust_ms=gusts[j])
            for j in range(4)
        ]
        out.append(DayForecast(day=start + timedelta(days=i), dayparts=parts))
    return out
