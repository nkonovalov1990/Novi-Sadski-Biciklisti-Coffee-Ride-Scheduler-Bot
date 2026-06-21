"""Orchestration: post the forecast + poll, and close polls past their window."""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import i18n
from .config import Config
from .render import render_forecast
from .store import Store
from .telegram_api import TelegramClient
from .weather import DayForecast, fetch_forecast

log = logging.getLogger("bot")


def _fmt_day_option(d: date, lang: str) -> str:
    return f"{i18n.WEEKDAYS[lang][d.weekday()]} {d.day} {i18n.MONTHS[lang][d.month]}"


def build_poll_options(days: list[DayForecast], lang: str) -> list[str]:
    """One option per forecast day, e.g. 'Пн 22 июн'. Max 12 per Telegram."""
    lang = lang if lang in i18n.WEEKDAYS else "ru"
    return [_fmt_day_option(day.day, lang) for day in days[:12]]


def default_poll_options(lang: str, n: int = 7) -> list[str]:
    """Day options starting today — used when posting a poll without a forecast."""
    lang = lang if lang in i18n.WEEKDAYS else "ru"
    today = date.today()
    return [_fmt_day_option(today + timedelta(days=i), lang) for i in range(n)]


def _caption(cfg: Config, days: list[DayForecast], lang: str) -> str:
    if not days:
        return cfg.city_name
    first, last = days[0].day, days[-1].day
    months = i18n.MONTHS[lang]
    rng = f"{first.day} {months[first.month]} – {last.day} {months[last.month]}"
    return f"<b>{cfg.city_name}</b> · {rng}"


def do_post(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
            chat_id: str | int | None = None) -> None:
    target = chat_id or cfg.chat_id
    log.info("Fetching forecast for %s -> chat %s", cfg.city_name, target)
    days = fetch_forecast(cfg.latitude, cfg.longitude, cfg.timezone)
    if not days:
        raise RuntimeError("Open-Meteo returned no forecast days")

    image = render_forecast(days, cfg.city_name, cfg.image_lang)
    caption = _caption(cfg, days, i18n.lang_or_default(cfg.image_lang))
    tg.send_photo(image, caption=caption, chat_id=target)
    log.info("Sent forecast image (%d days)", len(days))

    options = cfg.poll_options or build_poll_options(days, cfg.poll_lang)
    poll_msg = tg.send_poll(cfg.poll_question, options, chat_id=target)
    store.add_poll(int(poll_msg["chat"]["id"]), poll_msg["message_id"], now)
    log.info("Sent poll msg_id=%s with %d options", poll_msg["message_id"], len(options))


def post_image_only(cfg: Config, tg: TelegramClient, chat_id: str | int | None = None) -> None:
    """Post just the forecast image (no poll)."""
    target = chat_id or cfg.chat_id
    days = fetch_forecast(cfg.latitude, cfg.longitude, cfg.timezone)
    if not days:
        raise RuntimeError("Open-Meteo returned no forecast days")
    image = render_forecast(days, cfg.city_name, cfg.image_lang)
    caption = _caption(cfg, days, i18n.lang_or_default(cfg.image_lang))
    tg.send_photo(image, caption=caption, chat_id=target)
    log.info("Sent forecast image only (%d days) -> chat %s", len(days), target)


def post_poll_only(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
                   chat_id: str | int | None = None) -> None:
    """Post just the poll (no image). Uses date-based options, no weather fetch."""
    target = chat_id or cfg.chat_id
    options = cfg.poll_options or default_poll_options(cfg.poll_lang)
    poll_msg = tg.send_poll(cfg.poll_question, options, chat_id=target)
    store.add_poll(int(poll_msg["chat"]["id"]), poll_msg["message_id"], now)
    log.info("Sent poll only msg_id=%s -> chat %s", poll_msg["message_id"], target)


def close_due_polls(cfg: Config, tg: TelegramClient, store: Store, now: datetime) -> None:
    cutoff = timedelta(hours=cfg.poll_open_hours)
    for chat_id, message_id, created_at in store.open_polls():
        if now - created_at < cutoff:
            continue
        try:
            tg.stop_poll(message_id, chat_id=chat_id)
            log.info("Closed poll msg_id=%s in chat %s (age >= %dh)",
                     message_id, chat_id, cfg.poll_open_hours)
        except Exception as e:  # poll may already be closed/deleted
            log.warning("Could not close poll %s in chat %s: %s", message_id, chat_id, e)
        store.mark_poll_closed(chat_id, message_id)


def scheduled_pass(cfg: Config, tg: TelegramClient, store: Store, now: datetime) -> None:
    """Close due polls, and post once/week when the local time matches the schedule."""
    close_due_polls(cfg, tg, store, now)

    if now.weekday() == cfg.post_weekday and now.hour == cfg.post_hour:
        week_key = now.strftime("%G-W%V")
        if store.has_post(week_key):
            return
        log.info("Scheduled slot hit — posting for %s", week_key)
        do_post(cfg, tg, store, now)
        store.mark_post(week_key, now)


def run_tick(cfg: Config) -> None:
    """One-shot entrypoint for a cron deployment: run a single scheduled pass."""
    tz = ZoneInfo(cfg.timezone)
    tg = TelegramClient(cfg.bot_token, cfg.chat_id)
    store = Store(cfg.data_dir)
    scheduled_pass(cfg, tg, store, datetime.now(tz))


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


# --- always-on worker: handles commands AND the weekly schedule in one process ---

_COMMANDS = [
    ("forecast", "Forecast image + poll into this chat now"),
    ("weather", "Forecast image only (no poll)"),
    ("poll", "Example coffee poll only (no image)"),
    ("closepoll", "Close any poll older than the configured window"),
    ("chatid", "Show this chat's id"),
    ("ping", "Check the bot is alive"),
    ("help", "Show available commands"),
]

_HELP = (
    "🚲☕ <b>Coffee Ride bot</b>\n"
    "/forecast — прогноз (картинка) + опрос сюда\n"
    "/weather — только картинка с прогнозом\n"
    "/poll — только опрос (тестовый)\n"
    "/closepoll — закрыть просроченные опросы\n"
    "/chatid — показать id этого чата\n"
    "/ping — проверка связи"
)


def run_serve(cfg: Config) -> None:
    """Run the bot as a long-lived service: respond to commands in chat AND
    perform the weekly post + 24h poll close on schedule — all in one process.

    Commands post into the chat they came from, so a test group stays isolated
    from the production chat (TELEGRAM_CHAT_ID).
    """
    tz = ZoneInfo(cfg.timezone)
    tg = TelegramClient(cfg.bot_token, cfg.chat_id)
    store = Store(cfg.data_dir)
    try:
        tg.set_my_commands(_COMMANDS)
    except Exception as e:
        log.warning("setMyCommands failed: %s", e)

    if cfg.admin_user_ids:
        log.info("Command access restricted to user ids: %s", cfg.admin_user_ids)
    else:
        log.warning("ADMIN_USER_IDS not set — anyone in the chat can trigger commands")

    log.info("Bot is up. Listening for commands + watching schedule "
             "(post weekday=%d hour=%d %s)…", cfg.post_weekday, cfg.post_hour, cfg.timezone)
    offset: int | None = None
    last_minute = None
    while True:
        try:
            updates = tg.get_updates(offset, timeout=30)
        except Exception as e:
            log.warning("getUpdates error: %s", e)
            time.sleep(3)
            continue
        for upd in updates:
            offset = upd["update_id"] + 1
            _handle_update(cfg, tg, store, tz, upd)

        # run the scheduled pass at most once per minute
        now = datetime.now(tz)
        minute = now.replace(second=0, microsecond=0)
        if minute != last_minute:
            last_minute = minute
            try:
                scheduled_pass(cfg, tg, store, now)
            except Exception:
                log.exception("Scheduled pass failed")


# Backwards-compatible alias for the old command name.
run_listen = run_serve


def _handle_update(cfg, tg, store, tz, upd) -> None:
    msg = upd.get("message")
    if not msg:
        return
    text = (msg.get("text") or "").strip()
    if not text.startswith("/"):
        return
    chat_id = msg["chat"]["id"]
    user_id = (msg.get("from") or {}).get("id")
    cmd = text.split()[0].lstrip("/").split("@")[0].lower()

    if cmd == "chatid":  # harmless, allow for everyone
        tg.send_message(f"Chat id: <code>{chat_id}</code>", chat_id=chat_id)
        return

    if cfg.admin_user_ids and user_id not in cfg.admin_user_ids:
        tg.send_message("⛔ You are not authorized to use this bot.", chat_id=chat_id)
        log.info("Rejected /%s from unauthorized user %s", cmd, user_id)
        return

    try:
        if cmd in ("forecast", "post", "test"):
            tg.send_message("⏳ Собираю прогноз…", chat_id=chat_id)
            do_post(cfg, tg, store, datetime.now(tz), chat_id=chat_id)
        elif cmd in ("weather", "image", "picture"):
            tg.send_message("⏳ Рисую картинку…", chat_id=chat_id)
            post_image_only(cfg, tg, chat_id=chat_id)
        elif cmd in ("poll", "testpoll"):
            post_poll_only(cfg, tg, store, datetime.now(tz), chat_id=chat_id)
        elif cmd == "closepoll":
            close_due_polls(cfg, tg, store, datetime.now(tz))
            tg.send_message("✅ Просроченные опросы закрыты.", chat_id=chat_id)
        elif cmd == "ping":
            tg.send_message("pong ✅", chat_id=chat_id)
        elif cmd in ("help", "start"):
            tg.send_message(_HELP, chat_id=chat_id)
    except Exception as e:
        log.exception("Command /%s failed", cmd)
        tg.send_message(f"⚠️ Ошибка команды: {e}", chat_id=chat_id)
