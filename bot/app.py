"""Orchestration: weekly forecast + day/place polls, same-day result at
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

# Where to meet. Unlike the day poll this one lets voters add their own answer,
# so the list below is a starting point, not the final set. Override with
# PLACE_OPTIONS (comma-separated).
DEFAULT_PLACE_OPTIONS = [
    "Рибарско острво",
    "Футошки Парк",
    "Дечје игралиште код Градске плаже «Штранд»",
]


def _option_map(poll: dict) -> list[tuple[str, str]]:
    """(persistent_id, text) from a sendPoll reply or a 'poll' update. Persistent
    ids are the stable handle: the 0-based option_ids shift as options are added."""
    return [(o["persistent_id"], o.get("text", ""))
            for o in (poll.get("options") or []) if o.get("persistent_id")]


def _send_tracked_poll(tg: TelegramClient, store: Store, now: datetime, target,
                       *, question: str, options: list[str], kind: str, role: str,
                       allow_adding_options: bool = False,
                       parent_message_id: int | None = None) -> tuple[int, int]:
    """Send a poll and record everything the announcement will later need: the
    message, Telegram's own poll id, and what each option id means."""
    msg = tg.send_poll(question, options, chat_id=target,
                       allow_adding_options=allow_adding_options)
    chat_id = int(msg["chat"]["id"])
    message_id = msg["message_id"]
    poll = msg.get("poll") or {}
    poll_id = poll.get("id")
    store.add_poll(chat_id, message_id, now, kind, poll_id, role, parent_message_id)
    if poll_id:
        store.save_poll_options(poll_id, _option_map(poll))
    else:
        log.warning("sendPoll reply carried no poll id — per-voter tracking is off "
                    "for message %s in chat %s", message_id, chat_id)
    log.info("Sent %s poll msg_id=%s (%d options, kind=%s) -> chat %s",
             role, message_id, len(options), kind, chat_id)
    return chat_id, message_id


def do_post(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
            chat_id: str | int | None = None, week_key: str | None = None,
            stage: str = "claimed") -> None:
    """Post the morning forecast, then the day poll, then the place poll.

    With a week_key each send is recorded as it happens, so a crash between them
    resumes at the missing step instead of repeating the whole sequence. The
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
        stage = "forecast"
    else:
        log.info("Forecast already sent for %s — resuming", week_key)

    if stage == "forecast":
        day_chat, day_msg = _send_tracked_poll(
            tg, store, now, target,
            question=cfg.poll_question,
            options=cfg.poll_options or DEFAULT_POLL_OPTIONS,
            kind="scheduled", role="day")
        if week_key:
            store.set_post_day_poll(week_key, day_chat, day_msg)
            store.set_post_stage(week_key, "day")
    else:
        parent = store.post_day_poll(week_key) if week_key else None
        if parent is None:
            # nothing to hang the place poll on; better a day-only week than a
            # place poll that can never be cross-referenced
            log.error("Resuming %s past the day poll, but it was never recorded "
                      "— skipping the place poll", week_key)
            if week_key:
                store.set_post_stage(week_key, "done")
            return
        _day_chat, day_msg = parent

    _send_tracked_poll(tg, store, now, target,
                       question=cfg.place_question,
                       options=cfg.place_options or DEFAULT_PLACE_OPTIONS,
                       kind="scheduled", role="place",
                       allow_adding_options=True, parent_message_id=day_msg)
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
    """Post both weekly polls without the forecast, marked as a test so they can
    never swallow the result of the scheduled ones."""
    target = chat_id or cfg.chat_id
    _chat, day_msg = _send_tracked_poll(
        tg, store, now, target,
        question=cfg.poll_question,
        options=cfg.poll_options or DEFAULT_POLL_OPTIONS,
        kind="test", role="day")
    _send_tracked_poll(tg, store, now, target,
                       question=cfg.place_question,
                       options=cfg.place_options or DEFAULT_PLACE_OPTIONS,
                       kind="test", role="place",
                       allow_adding_options=True, parent_message_id=day_msg)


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


def _stop_poll(tg: TelegramClient, p) -> tuple[str, dict | None]:
    """Close one poll. 'ok' with the closed poll, 'gone' when Telegram refuses for
    good (already closed, message deleted), 'retry' for anything transient."""
    try:
        return "ok", tg.stop_poll(p.message_id, chat_id=p.chat_id)
    except TelegramError as e:
        if e.is_permanent:
            log.error("Poll %s in chat %s cannot be closed (%s)",
                      p.message_id, p.chat_id, e.description or e)
            return "gone", None
        log.warning("Closing poll %s in chat %s failed, will retry: %s",
                    p.message_id, p.chat_id, e)
        return "retry", None
    except Exception as e:
        log.warning("Closing poll %s in chat %s failed, will retry: %s",
                    p.message_id, p.chat_id, e)
        return "retry", None


def _forget(store: Store, *polls) -> None:
    """Drop the ballots of finished polls. Safe once the result is persisted: the
    announcement carries pre-rendered text, not a promise to recount."""
    for p in polls:
        if p is not None and p.poll_id:
            store.drop_poll_data(p.poll_id)


def _place_result(cfg: Config, store: Store, day_poll, place_poll,
                  winner: int | None) -> str | None:
    """The location part of the announcement, counting only the ballots of people
    who voted for the winning day.

    The winning day comes from Telegram's own counts; the cohort and the place
    tally come from poll_answer updates this bot recorded. If the bot was down
    while somebody voted, that vote still counts toward the day but is invisible
    here — a poll's ballots cannot be read back after the fact.
    """
    if winner is None or place_poll is None:
        return None
    if not day_poll.poll_id or not place_poll.poll_id:
        log.warning("Missing poll ids for the pair in chat %s — no ballots to "
                    "cross-reference", day_poll.chat_id)
        return i18n.place_block(None, [], winner, cfg.image_lang)

    wanted = {pid for pid, text in store.poll_options(day_poll.poll_id)
              if i18n.name_to_weekday(text) == winner}
    cohort = {voter for voter, picks in store.votes_for(day_poll.poll_id).items()
              if wanted & set(picks)}

    counts: dict[str, int] = {}
    for voter, picks in store.votes_for(place_poll.poll_id).items():
        if voter not in cohort:
            continue
        for pid in set(picks):
            counts[pid] = counts.get(pid, 0) + 1

    # built in the poll's own order and sorted by count alone: Python's sort is
    # stable, so a tie goes to whichever place appears first in the poll
    tally = [(text, counts[pid]) for pid, text
             in store.poll_options(place_poll.poll_id) if counts.get(pid)]
    tally.sort(key=lambda t: -t[1])
    log.info("Place tally for weekday=%d in chat %s: cohort=%d, %s",
             winner, day_poll.chat_id, len(cohort), tally)
    return i18n.place_block(tally[0][0] if tally else None, tally,
                            winner, cfg.image_lang)


def process_open_polls(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
                       force: bool = False, only_chat: int | None = None) -> None:
    """Close due polls, capture their result, and announce the coffee winner.

    Closing and capturing the result are a single database write, and sending the
    announcement is a separate, retryable step — so neither a crash nor a network
    blip between the two can lose the outcome. A poll whose close fails for a
    transient reason stays open and is retried on the next pass; only a refusal
    from Telegram (a 400 — poll already closed, message gone) ends its life, and
    then the result is genuinely unrecoverable and logged as such.

    Each weekly post is a pair: a day poll and a place poll pointing at it. The
    pair is closed together, place first — the place poll's ballots are already
    stored locally, so failing there costs nothing, while closing the day poll is
    the irreversible step.

    Only the newest *scheduled* day poll of a chat may announce, so a manual
    /poll cannot swallow the weekly result. `force` (used by /closepoll) also
    allows a test poll to announce, so the flow can be exercised.
    """
    _flush_announcements(cfg, tg, store, now, only_chat)

    polls = [p for p in store.open_polls()          # newest first
             if only_chat is None or p.chat_id == only_chat]

    def due(p) -> tuple[bool, bool]:
        """(act on it now, may it announce)"""
        announce_window = (cfg.coffee_enabled and now.date() == p.created_at.date()
                           and now.hour >= cfg.coffee_hour)
        expired = now - p.created_at >= timedelta(hours=cfg.poll_open_hours)
        return (force or announce_window or expired,
                bool(force or announce_window))

    day_polls = [p for p in polls if p.role == "day"]
    # one announcer per chat: the newest scheduled day poll, or — only when
    # forced — the newest day poll of any kind
    candidates: dict[int, int] = {}
    for p in day_polls:
        if p.kind == "scheduled":
            candidates.setdefault(p.chat_id, p.message_id)
    if force:
        for p in day_polls:
            candidates.setdefault(p.chat_id, p.message_id)

    handled: set[tuple[int, int]] = set()

    for p in day_polls:
        should, may_announce = due(p)
        if not should:
            continue

        place = store.child_place_poll(p.chat_id, p.message_id)
        if place is not None:
            handled.add((place.chat_id, place.message_id))
            if not place.closed:
                status, _ = _stop_poll(tg, place)
                if status == "retry":
                    continue  # nothing closed yet — try the pair again next pass
                store.close_poll_silently(place.chat_id, place.message_id)

        status, poll = _stop_poll(tg, p)
        if status == "retry":
            continue
        if status == "gone":
            log.error("Votes for poll %s in chat %s are unrecoverable",
                      p.message_id, p.chat_id)
            store.save_poll_result(p.chat_id, p.message_id, None, announce=False)
            _forget(store, p, place)
            continue

        announce = (cfg.coffee_enabled and may_announce
                    and candidates.get(p.chat_id) == p.message_id)
        winner = (pick_winner_weekday(poll.get("options", []), p.created_at.date())
                  if announce else None)
        place_text = _place_result(cfg, store, p, place, winner)
        store.save_poll_result(p.chat_id, p.message_id, winner, announce, place_text)
        log.info("Closed poll msg_id=%s in chat %s (kind=%s, winner=%s)",
                 p.message_id, p.chat_id, p.kind, winner)
        _forget(store, p, place)

    # place polls nobody claimed above (their day poll was closed in an earlier
    # pass, or never existed) — reaped quietly; they never announce anything
    for p in polls:
        if p.role != "place" or (p.chat_id, p.message_id) in handled:
            continue
        should, _ = due(p)
        if not should:
            continue
        status, _ = _stop_poll(tg, p)
        if status == "retry":
            continue
        store.close_poll_silently(p.chat_id, p.message_id)
        _forget(store, p)
        log.info("Closed stray place poll msg_id=%s in chat %s",
                 p.message_id, p.chat_id)

    _flush_announcements(cfg, tg, store, now, only_chat)


# An announcement older than this is stale — the week it belonged to has moved on.
ANNOUNCE_MAX_AGE = timedelta(hours=36)


def _flush_announcements(cfg: Config, tg: TelegramClient, store: Store,
                         now: datetime, only_chat: int | None = None) -> None:
    """Send every captured-but-unsent result. Runs on each pass, so a failure here
    simply means the announcement waits for the next one instead of being lost."""
    for chat_id, message_id, winner, place_text, created_at in store.pending_announcements():
        if only_chat is not None and chat_id != only_chat:
            continue
        if now - created_at > ANNOUNCE_MAX_AGE:
            log.warning("Dropping stale announcement for chat %s (poll from %s)",
                        chat_id, created_at.date())
            store.mark_announced(chat_id, message_id)
            continue
        text = i18n.coffee_text(winner, cfg.image_lang)
        if place_text:
            # rendered when the polls were closed, so a retry can never disagree
            # with the attempt that failed
            text = f"{text}\n{place_text}"
        try:
            tg.send_message(text, chat_id=chat_id)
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
    # sweep every other still-open poll in this chat — the week's place poll and
    # any stray manual one — so nothing here can announce a winner later
    for other in store.open_polls():
        if other.chat_id != chat_id or other.message_id == message_id:
            continue
        try:
            tg.stop_poll(other.message_id, chat_id=other.chat_id)
        except Exception as e:
            log.warning("Could not close extra poll %s in chat %s on cancel: %s",
                        other.message_id, other.chat_id, e)
        store.mark_poll_cancelled(other.chat_id, other.message_id)
        _forget(store, other)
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
    ("poll", "Example polls — day + place, no forecast"),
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
    "/poll — только опросы: день и место (тестовые)\n"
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


def _record_poll_answer(store, answer: dict, now: datetime) -> None:
    """Remember one person's current selection in a poll the bot sent.

    Persistent option ids are stored, never the 0-based ones: those shift as soon
    as somebody adds an answer. An empty selection is a retraction.
    """
    poll_id = answer.get("poll_id")
    if not poll_id:
        return
    user = answer.get("user") or {}
    voter_chat = answer.get("voter_chat") or {}
    if user.get("id") is not None:
        voter = str(user["id"])
    elif voter_chat.get("id") is not None:
        voter = f"chat:{voter_chat['id']}"   # voting as a channel / anonymous admin
    else:
        return
    store.record_vote(poll_id, voter,
                      list(answer.get("option_persistent_ids") or []), now)


def _handle_update(cfg, tg, store, tz, upd, bot_username: str | None = None) -> None:
    answer = upd.get("poll_answer")
    if answer:
        _record_poll_answer(store, answer, datetime.now(tz))
        return

    poll = upd.get("poll")
    if poll:
        # a voter may have added an option whose text we could not know in advance
        if poll.get("id"):
            store.save_poll_options(poll["id"], _option_map(poll))
        return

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
