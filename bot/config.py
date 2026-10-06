"""Environment-driven configuration."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _get(name: str, default: str | None = None, required: bool = False) -> str:
    val = os.environ.get(name, default)
    if required and not val:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return val  # type: ignore[return-value]


@dataclass(frozen=True)
class Config:
    bot_token: str
    chat_id: str
    latitude: float
    longitude: float
    city_name: str
    timezone: str
    post_weekday: int      # 0=Mon .. 6=Sun
    post_hour: int         # 0..23
    poll_question: str
    poll_options: list[str]
    place_question: str
    place_options: list[str]
    antikafa_options: list[str]
    antikafa_place_question: str
    antikafa_place_options: list[str]
    poll_open_hours: int
    coffee_enabled: bool
    coffee_hour: int
    image_lang: str
    data_dir: str
    admin_user_ids: list[int]
    tick_budget_seconds: int

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            bot_token=_get("TELEGRAM_BOT_TOKEN", required=True),
            chat_id=_get("TELEGRAM_CHAT_ID", required=True),
            latitude=float(_get("LATITUDE", "45.2671")),
            longitude=float(_get("LONGITUDE", "19.8335")),
            city_name=_get("CITY_NAME", "Novi Sad"),
            timezone=_get("TIMEZONE", "Europe/Belgrade"),
            post_weekday=int(_get("POST_WEEKDAY", "0")),
            post_hour=int(_get("POST_HOUR", "9")),
            poll_question=_get(
                "POLL_QUESTION",
                "Когда кафа? Можно выбрать несколько вариантов",
            ),
            poll_options=[o.strip() for o in _get("POLL_OPTIONS", "").split(",") if o.strip()],
            place_question=_get(
                "PLACE_QUESTION",
                "Где кафа? Можно выбрать несколько вариантов",
            ),
            place_options=[o.strip() for o in _get("PLACE_OPTIONS", "").split(",") if o.strip()],
            # the antikafa "are we on?" poll: one option, plus whatever people add
            antikafa_options=[
                o.strip() for o in _get("ANTIKAFA_OPTIONS", "").split(",") if o.strip()
            ],
            antikafa_place_question=_get("ANTIKAFA_PLACE_QUESTION", ""),
            antikafa_place_options=[
                o.strip() for o in _get("ANTIKAFA_PLACE_OPTIONS", "").split(",") if o.strip()
            ],
            poll_open_hours=int(_get("POLL_OPEN_HOURS", "24")),
            coffee_enabled=_get("COFFEE_ENABLED", "true").lower() in ("1", "true", "yes"),
            coffee_hour=int(_get("COFFEE_HOUR", "20")),
            image_lang=_get("IMAGE_LANG", "ru").lower(),
            data_dir=_get("DATA_DIR", "./data"),
            admin_user_ids=[
                int(x) for x in _get("ADMIN_USER_IDS", "").replace(" ", "").split(",") if x
            ],
            # Wall-clock budget for one scheduled run. Railway skips a run while
            # the previous one is still going, so this must stay comfortably
            # under the cron interval (5 minutes) or a slow run starves the next.
            tick_budget_seconds=int(_get("TICK_BUDGET_SECONDS", "120")),
        )
