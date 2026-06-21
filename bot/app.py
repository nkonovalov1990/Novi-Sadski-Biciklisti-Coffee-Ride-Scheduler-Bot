"""Orchestration: post the forecast + poll, and close polls past their window."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import i18n
from .config import Config
from .render import render_forecast
from .store import Store
from .telegram_api import TelegramClient
from .weather import DayForecast, fetch_forecast

log = logging.getLogger("bot")


def build_poll_options(days: list[DayForecast], lang: str) -> list[str]:
    """One option per forecast day, e.g. 'Пн 22 июн'. Max 12 per Telegram."""
    lang = lang if lang in i18n.WEEKDAYS else "ru"
    weekdays = i18n.WEEKDAYS[lang]
    months = i18n.MONTHS[lang]
    opts = []
    for day in days[:12]:
        dd = day.day
        opts.append(f"{weekdays[dd.weekday()]} {dd.day} {months[dd.month]}")
    return opts


def _caption(cfg: Config, days: list[DayForecast], lang: str) -> str:
    if not days:
        return cfg.city_name
    first, last = days[0].day, days[-1].day
    months = i18n.MONTHS[lang]
    rng = f"{first.day} {months[first.month]} – {last.day} {months[last.month]}"
    return f"<b>{cfg.city_name}</b> · {rng}"


def do_post(cfg: Config, tg: TelegramClient, store: Store, now: datetime) -> None:
    log.info("Fetching forecast for %s", cfg.city_name)
    days = fetch_forecast(cfg.latitude, cfg.longitude, cfg.timezone)
    if not days:
        raise RuntimeError("Open-Meteo returned no forecast days")

    image = render_forecast(days, cfg.city_name, cfg.image_lang)
    caption = _caption(cfg, days, i18n.lang_or_default(cfg.image_lang))
    tg.send_photo(image, caption=caption)
    log.info("Sent forecast image (%d days)", len(days))

    options = cfg.poll_options or build_poll_options(days, cfg.poll_lang)
    poll_msg = tg.send_poll(cfg.poll_question, options)
    store.add_poll(poll_msg["message_id"], now)
    log.info("Sent poll msg_id=%s with %d options", poll_msg["message_id"], len(options))


def close_due_polls(cfg: Config, tg: TelegramClient, store: Store, now: datetime) -> None:
    cutoff = timedelta(hours=cfg.poll_open_hours)
    for message_id, created_at in store.open_polls():
        if now - created_at < cutoff:
            continue
        try:
            tg.stop_poll(message_id)
            log.info("Closed poll msg_id=%s (age >= %dh)", message_id, cfg.poll_open_hours)
        except Exception as e:  # poll may already be closed/deleted
            log.warning("Could not close poll %s: %s", message_id, e)
        store.mark_poll_closed(message_id)


def run_tick(cfg: Config) -> None:
    """Hourly entrypoint: maybe post (once/week at the scheduled hour) + close due polls."""
    tz = ZoneInfo(cfg.timezone)
    now = datetime.now(tz)
    tg = TelegramClient(cfg.bot_token, cfg.chat_id)
    store = Store(cfg.data_dir)

    # always reconcile poll closures
    close_due_polls(cfg, tg, store, now)

    if now.weekday() == cfg.post_weekday and now.hour == cfg.post_hour:
        week_key = now.strftime("%G-W%V")
        if store.has_post(week_key):
            log.info("Already posted for %s, skipping", week_key)
            return
        do_post(cfg, tg, store, now)
        store.mark_post(week_key, now)
    else:
        log.info("Not the scheduled slot (now %s, want weekday=%d hour=%d)",
                 now.strftime("%a %H:%M"), cfg.post_weekday, cfg.post_hour)


def run_post_now(cfg: Config) -> None:
    """Force a post immediately (manual trigger / testing)."""
    tz = ZoneInfo(cfg.timezone)
    now = datetime.now(tz)
    tg = TelegramClient(cfg.bot_token, cfg.chat_id)
    store = Store(cfg.data_dir)
    do_post(cfg, tg, store, now)


def run_close_due(cfg: Config) -> None:
    tz = ZoneInfo(cfg.timezone)
    now = datetime.now(tz)
    tg = TelegramClient(cfg.bot_token, cfg.chat_id)
    store = Store(cfg.data_dir)
    close_due_polls(cfg, tg, store, now)
