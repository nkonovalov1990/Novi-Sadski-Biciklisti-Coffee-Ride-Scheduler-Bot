"""Orchestration: weekly forecast + poll, same-day winner announcement at
COFFEE_HOUR, poll closing, and the chat-command loop."""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import i18n
from .config import Config
from .store import Store
from .telegram_api import TelegramClient, TelegramError
from .text_render import render_morning_rich_html, render_morning_text
from .weather import fetch_forecast

log = logging.getLogger("bot")


# Fixed poll options. Override with the POLL_OPTIONS env var (comma-separated).
DEFAULT_POLL_OPTIONS = ["Вторник", "Среда", "Четверг", "Пятница"]


def do_post(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
            chat_id: str | int | None = None, week_key: str | None = None,
            stage: str = "claimed") -> None:
    """Post the morning forecast followed by the poll.

    With a week_key the two sends are recorded as they happen, so a crash between
    them resumes at the missing step instead of repeating the whole sequence. The
    residual window is one send: if the process dies after Telegram accepted a
    message but before the stage is written, that message is sent twice.
    """
    target = chat_id or cfg.chat_id
    log.info("Fetching forecast for %s -> chat %s", cfg.city_name, target)
    days = fetch_forecast(cfg.latitude, cfg.longitude, cfg.timezone)
    if not days:
        raise RuntimeError("Open-Meteo returned no forecast days")

    if stage == "claimed":
        _send_forecast(cfg, tg, days, target)
        if week_key:
            store.set_post_stage(week_key, "forecast")
    else:
        log.info("Forecast already sent for %s — resuming at the poll", week_key)

    options = cfg.poll_options or DEFAULT_POLL_OPTIONS
    poll_msg = tg.send_poll(cfg.poll_question, options, chat_id=target)
    store.add_poll(int(poll_msg["chat"]["id"]), poll_msg["message_id"], now, "scheduled")
    log.info("Sent poll msg_id=%s with %d options", poll_msg["message_id"], len(options))
    if week_key:
        store.set_post_stage(week_key, "done")


def _send_forecast(cfg: Config, tg: TelegramClient, days, target) -> None:
    """Post the forecast as a rich table, falling back to the monospace text view.

    sendRichMessage is new (Bot API 10.1); if it ever fails the weekly post must
    still go out, because the poll that follows is the point of the message.
    """
    try:
        tg.send_rich_message(html=render_morning_rich_html(days, cfg.image_lang),
                             chat_id=target)
        log.info("Sent forecast table (%d days) -> chat %s", len(days), target)
    except Exception as e:
        log.warning("sendRichMessage failed (%s) — falling back to the text view", e)
        tg.send_message(render_morning_text(days, cfg.image_lang), chat_id=target)
        log.info("Sent forecast text (%d days) -> chat %s", len(days), target)


def post_forecast_text(cfg: Config, tg: TelegramClient, chat_id: str | int | None = None) -> None:
    """Post just the forecast text (no poll)."""
    target = chat_id or cfg.chat_id
    days = fetch_forecast(cfg.latitude, cfg.longitude, cfg.timezone)
    if not days:
        raise RuntimeError("Open-Meteo returned no forecast days")
    tg.send_message(render_morning_text(days, cfg.image_lang), chat_id=target)
    log.info("Sent forecast text only (%d days) -> chat %s", len(days), target)


def post_table_test(cfg: Config, tg: TelegramClient, chat_id: str | int | None = None) -> None:
    """Post the rich-message table view via sendRichMessage (Bot API 10.1)."""
    target = chat_id or cfg.chat_id
    days = fetch_forecast(cfg.latitude, cfg.longitude, cfg.timezone)
    if not days:
        raise RuntimeError("Open-Meteo returned no forecast days")
    tg.send_rich_message(html=render_morning_rich_html(days, cfg.image_lang), chat_id=target)
    log.info("Sent rich table (%d days) -> chat %s", len(days), target)


def post_poll_only(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
                   chat_id: str | int | None = None) -> None:
    """Post just the poll, marked as a test so it can never swallow the weekly
    result of the scheduled poll."""
    target = chat_id or cfg.chat_id
    options = cfg.poll_options or DEFAULT_POLL_OPTIONS
    poll_msg = tg.send_poll(cfg.poll_question, options, chat_id=target)
    store.add_poll(int(poll_msg["chat"]["id"]), poll_msg["message_id"], now, "test")
    log.info("Sent poll only msg_id=%s -> chat %s", poll_msg["message_id"], target)


def pick_winner_weekday(options: list[dict], base: date) -> int | None:
    """From the poll's options pick the winning weekday (0..6).

    Only options whose text is a day name count. Returns None if none are day
    names or nobody voted. Ties are broken toward the nearest day on/after `base`.
    """
    candidates = []  # (votes, days_from_base, weekday)
    for opt in options:
        wd = i18n.name_to_weekday(opt.get("text", ""))
        if wd is None:
            continue
        delta = (wd - base.weekday()) % 7
        candidates.append((opt.get("voter_count", 0), delta, wd))
    if not candidates:
        return None
    top_votes = max(c[0] for c in candidates)
    if top_votes == 0:
        return None
    winners = [c for c in candidates if c[0] == top_votes]
    winners.sort(key=lambda c: c[1])  # nearest day first
    return winners[0][2]


def process_open_polls(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
                       force: bool = False, only_chat: int | None = None) -> None:
    """Close due polls, capture their result, and announce the coffee winner.

    Closing and capturing the result are a single database write, and sending the
    announcement is a separate, retryable step — so neither a crash nor a network
    blip between the two can lose the outcome. A poll whose close fails for a
    transient reason stays open and is retried on the next pass; only a refusal
    from Telegram (a 400 — poll already closed, message gone) ends its life, and
    then the result is genuinely unrecoverable and logged as such.

    Only the newest *scheduled* poll of a chat may announce, so a manual /poll
    cannot swallow the weekly result. `force` (used by /closepoll) also allows a
    test poll to announce, so the flow can be exercised.
    """
    _flush_announcements(cfg, tg, store, now, only_chat)

    due = []
    for chat_id, message_id, created_at, kind in store.open_polls():  # newest first
        if only_chat is not None and chat_id != only_chat:
            continue  # a command may only ever touch the chat it came from
        announce_window = (cfg.coffee_enabled
                           and now.date() == created_at.date()
                           and now.hour >= cfg.coffee_hour)
        due_fallback = now - created_at >= timedelta(hours=cfg.poll_open_hours)
        if force or announce_window or due_fallback:
            due.append((chat_id, message_id, created_at, kind,
                        bool(force or announce_window)))

    # one announcer per chat: the newest scheduled poll, or — only when forced —
    # the newest poll of any kind
    candidates: dict[int, int] = {}
    for chat_id, message_id, _created, kind, _may in due:
        if kind == "scheduled":
            candidates.setdefault(chat_id, message_id)
    if force:
        for chat_id, message_id, _created, _kind, _may in due:
            candidates.setdefault(chat_id, message_id)

    for chat_id, message_id, created_at, kind, may_announce in due:
        try:
            poll = tg.stop_poll(message_id, chat_id=chat_id)
        except TelegramError as e:
            if e.is_permanent:
                log.error("Poll %s in chat %s cannot be closed (%s); its votes are "
                          "unrecoverable", message_id, chat_id, e.description or e)
                store.save_poll_result(chat_id, message_id, None, announce=False)
            else:
                log.warning("Closing poll %s in chat %s failed, will retry: %s",
                            message_id, chat_id, e)
            continue
        except Exception as e:
            log.warning("Closing poll %s in chat %s failed, will retry: %s",
                        message_id, chat_id, e)
            continue

        announce = (cfg.coffee_enabled and may_announce
                    and candidates.get(chat_id) == message_id)
        winner = (pick_winner_weekday(poll.get("options", []), created_at.date())
                  if announce else None)
        store.save_poll_result(chat_id, message_id, winner, announce=announce)
        log.info("Closed poll msg_id=%s in chat %s (kind=%s, winner=%s)",
                 message_id, chat_id, kind, winner)

    _flush_announcements(cfg, tg, store, now, only_chat)


# An announcement older than this is stale — the week it belonged to has moved on.
ANNOUNCE_MAX_AGE = timedelta(hours=36)


def _flush_announcements(cfg: Config, tg: TelegramClient, store: Store,
                         now: datetime, only_chat: int | None = None) -> None:
    """Send every captured-but-unsent result. Runs on each pass, so a failure here
    simply means the announcement waits for the next one instead of being lost."""
    for chat_id, message_id, winner, created_at in store.pending_announcements():
        if only_chat is not None and chat_id != only_chat:
            continue
        if now - created_at > ANNOUNCE_MAX_AGE:
            log.warning("Dropping stale announcement for chat %s (poll from %s)",
                        chat_id, created_at.date())
            store.mark_announced(chat_id, message_id)
            continue
        try:
            tg.send_message(i18n.coffee_text(winner, cfg.image_lang), chat_id=chat_id)
        except TelegramError as e:
            if e.is_permanent:
                log.error("Announcement to chat %s refused (%s); dropping",
                          chat_id, e.description or e)
                store.mark_announced(chat_id, message_id)
            else:
                log.warning("Announcement to chat %s still pending: %s", chat_id, e)
            continue
        except Exception as e:
            log.warning("Announcement to chat %s still pending: %s", chat_id, e)
            continue
        store.mark_announced(chat_id, message_id)
        log.info("Announced coffee winner weekday=%d -> chat %s", winner, chat_id)


def cancel_coffee(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
                  chat_id: int) -> None:
    """Cancel this week's coffee: suppress the not-yet-published result (by closing the
    poll) and post a cancellation notice. If already published, the notice overrides it."""
    lang = cfg.image_lang
    latest = store.latest_poll(chat_id)
    if latest is None or latest[1].strftime("%G-W%V") != now.strftime("%G-W%V"):
        tg.send_message(i18n.LABELS[i18n.lang_or_default(lang)]["coffee_cancel_none"],
                        chat_id=chat_id)
        return
    message_id, _created_at, closed, cancelled = latest
    if cancelled:
        tg.send_message(i18n.LABELS[i18n.lang_or_default(lang)]["coffee_cancel_already"],
                        chat_id=chat_id)
        return
    if not closed:  # poll still open -> close it so the 20:00 result is suppressed
        try:
            tg.stop_poll(message_id, chat_id=chat_id)
        except Exception as e:
            log.warning("Could not close poll %s in chat %s on cancel: %s",
                        message_id, chat_id, e)
    store.mark_poll_cancelled(chat_id, message_id)
    # sweep any other still-open polls in this chat (e.g. a stray manual /poll),
    # so nothing in this chat can announce a winner later
    for cid, mid, _created in store.open_polls():
        if cid != chat_id or mid == message_id:
            continue
        try:
            tg.stop_poll(mid, chat_id=cid)
        except Exception as e:
            log.warning("Could not close extra poll %s in chat %s on cancel: %s",
                        mid, cid, e)
        store.mark_poll_cancelled(cid, mid)
    # no public notice — cancellation is silent by request
    log.info("Coffee cancelled for chat %s (poll msg_id=%s)", chat_id, message_id)


def scheduled_pass(cfg: Config, tg: TelegramClient, store: Store, now: datetime) -> None:
    """Close due polls, and post once/week on the scheduled day at/after the hour.

    Condition: weekday == POST_WEEKDAY and hour >= POST_HOUR. The once-per-week
    dedup means it fires only once even though several hourly checks may match
    (and it can catch up later that day if the bot was down at the exact hour).
    """
    process_open_polls(cfg, tg, store, now)

    if now.weekday() == cfg.post_weekday and now.hour >= cfg.post_hour:
        week_key = now.strftime("%G-W%V")
        stage = store.post_stage(week_key)
        if stage == "done":
            return
        if stage is None:
            if not store.claim_post(week_key, now):
                log.info("Week %s claimed by another worker — standing down", week_key)
                return
            stage = "claimed"
        else:
            log.info("Resuming an interrupted post for %s at stage %r", week_key, stage)
        log.info("Scheduled slot hit — posting for %s", week_key)
        do_post(cfg, tg, store, now, week_key=week_key, stage=stage)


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
    process_open_polls(cfg, tg, store, now, force=True)


# --- always-on worker: handles commands AND the weekly schedule in one process ---

_COMMANDS = [
    ("weather", "Forecast text only (no poll)"),
    ("table", "Rich-message table view (Bot API 10.1, test)"),
    ("poll", "Example coffee poll only (no forecast)"),
    ("closepoll", "Close the open poll now and announce the winner (test)"),
    ("cancel", "Cancel this week's coffee — the result won't be published"),
    ("chatid", "Show this chat's id"),
    ("ping", "Check the bot is alive"),
    ("help", "Show available commands"),
]

# Every command token (incl. aliases) the bot acts on — used to decide whether to
# delete the triggering command message.
_KNOWN_COMMANDS = {
    "weather", "text", "table", "md", "poll", "testpoll",
    "closepoll", "cancel", "cancel-publication-of-voting-results", "cancelcoffee",
    "chatid", "ping", "help", "start",
}

_HELP = (
    "🚲☕ <b>Coffee Ride bot</b>\n"
    "/weather — только текстовый прогноз\n"
    "/table — тестовый вид: rich-таблица (Bot API 10.1)\n"
    "/poll — только опрос (тестовый)\n"
    "/closepoll — закрыть опрос и подвести итог (тест)\n"
    "/cancel — отменить кофе на эту неделю (итог не публикуется)\n"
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

    try:
        bot_username = tg.get_me().get("username")
        log.info("Bot username: @%s", bot_username)
    except Exception as e:
        bot_username = None
        log.warning("getMe failed (%s) — commands addressed to other bots in the "
                    "same chat cannot be told apart and will still run", e)

    if cfg.admin_user_ids:
        log.info("Command access restricted to user ids: %s", cfg.admin_user_ids)
    else:
        log.info("ADMIN_USER_IDS not set — commands allowed for group admins only")

    log.info("Bot is up. Listening for commands + watching schedule "
             "(post weekday=%d hour=%d %s)…", cfg.post_weekday, cfg.post_hour, cfg.timezone)
    offset: int | None = None
    last_hour = None
    while True:
        try:
            updates = tg.get_updates(offset, timeout=30)
        except Exception as e:
            # Don't skip the scheduled pass below: with a persistent polling
            # failure (e.g. 409 from a second bot instance) the weekly post and
            # poll closing must still run — sending APIs may well be fine.
            log.warning("getUpdates error: %s", e)
            updates = []
            time.sleep(3)
        for upd in updates:
            offset = upd["update_id"] + 1
            try:
                _handle_update(cfg, tg, store, tz, upd, bot_username)
            except Exception:
                # one bad update must never take the whole service down
                log.exception("Update %s failed", upd.get("update_id"))

        # run the scheduled pass at most once per hour (also once right at startup)
        now = datetime.now(tz)
        hour = now.replace(minute=0, second=0, microsecond=0)
        if hour != last_hour:
            last_hour = hour
            try:
                scheduled_pass(cfg, tg, store, now)
            except Exception:
                log.exception("Scheduled pass failed")


# Backwards-compatible alias for the old command name.
run_listen = run_serve


# chat_id -> (fetched_at_monotonic, admin user ids); refreshed every 10 minutes
_admin_cache: dict[int, tuple[float, set[int]]] = {}
_ADMIN_CACHE_TTL = 600.0


def _is_authorized(cfg: Config, tg: TelegramClient, chat_id: int,
                   user_id: int | None, chat_type: str) -> bool:
    """Commands are admin-only.

    With ADMIN_USER_IDS set, only those user ids qualify. Otherwise the sender
    must be an administrator (or the creator) of the group the command came
    from — looked up via getChatAdministrators and cached. Private chats with
    the bot are always allowed (posts go to the sender only).
    """
    if cfg.admin_user_ids:
        return user_id in cfg.admin_user_ids
    if chat_type == "private":
        return True
    cached = _admin_cache.get(chat_id)
    now = time.monotonic()
    if cached and now - cached[0] < _ADMIN_CACHE_TTL:
        admins = cached[1]
    else:
        try:
            members = tg.get_chat_administrators(chat_id)
            admins = {m["user"]["id"] for m in members if "user" in m}
            _admin_cache[chat_id] = (now, admins)
        except Exception as e:
            log.warning("getChatAdministrators failed for chat %s: %s", chat_id, e)
            if cached:  # fall back to a stale list rather than locking everyone out
                admins = cached[1]
            else:
                return False  # fail closed
    return user_id in admins


def _handle_update(cfg, tg, store, tz, upd, bot_username: str | None = None) -> None:
    msg = upd.get("message")
    if not msg:
        return
    text = (msg.get("text") or "").strip()
    if not text.startswith("/"):
        return
    chat_id = msg["chat"]["id"]
    chat_type = msg["chat"].get("type", "")
    user_id = (msg.get("from") or {}).get("id")

    # "/cmd@SomeBot" is addressed to that bot only. Bail out before deleting or
    # running anything — a command meant for another bot is none of our business.
    cmd, _, addressee = text.split()[0].lstrip("/").partition("@")
    cmd = cmd.lower()
    if addressee and bot_username and addressee.lower() != bot_username.lower():
        log.debug("Ignoring /%s addressed to @%s", cmd, addressee)
        return
    if cmd not in _KNOWN_COMMANDS:
        return

    # Delete the triggering command message — including from non-admins, so
    # unauthorized attempts don't clutter the chat (needs admin "delete messages"
    # right in groups). Best-effort: failure must not block the command.
    if msg.get("message_id") is not None:
        try:
            tg.delete_message(msg["message_id"], chat_id=chat_id)
        except Exception as e:
            log.debug("Could not delete command message in chat %s: %s", chat_id, e)

    # Admin-only: commands from non-admins are silently ignored (no reply).
    if not _is_authorized(cfg, tg, chat_id, user_id, chat_type):
        log.info("Ignored /%s from non-admin user %s in chat %s", cmd, user_id, chat_id)
        return

    try:
        if cmd == "chatid":
            tg.send_message(f"Chat id: <code>{chat_id}</code>", chat_id=chat_id)
        elif cmd in ("weather", "text"):
            post_forecast_text(cfg, tg, chat_id=chat_id)
        elif cmd in ("table", "md"):
            post_table_test(cfg, tg, chat_id=chat_id)
        elif cmd in ("poll", "testpoll"):
            post_poll_only(cfg, tg, store, datetime.now(tz), chat_id=chat_id)
        elif cmd == "closepoll":
            process_open_polls(cfg, tg, store, datetime.now(tz),
                               force=True, only_chat=chat_id)
            tg.send_message("✅ Опрос закрыт, итог подведён.", chat_id=chat_id)
        elif cmd in ("cancel", "cancel-publication-of-voting-results", "cancelcoffee"):
            cancel_coffee(cfg, tg, store, datetime.now(tz), chat_id)
        elif cmd == "ping":
            tg.send_message("pong ✅", chat_id=chat_id)
        elif cmd in ("help", "start"):
            tg.send_message(_HELP, chat_id=chat_id)
    except Exception:
        # details only to the log (already token-redacted); the chat gets a short,
        # markup-free line, and even that is best-effort
        log.exception("Command /%s failed", cmd)
        try:
            tg.send_message("⚠️ Не удалось выполнить команду.",
                            chat_id=chat_id, parse_mode=None)
        except Exception:
            log.warning("Could not report the failure of /%s to chat %s", cmd, chat_id)
