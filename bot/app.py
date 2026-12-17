"""Orchestration: weekly forecast + day/place polls, same-day result at
COFFEE_HOUR, poll closing, and the chat-command loop."""
from __future__ import annotations

import logging
import random
import time
from datetime import date, datetime, time as clock, timedelta
from zoneinfo import ZoneInfo

from . import i18n
from .config import Config
from .store import Store
from .telegram_api import TelegramClient, TelegramError
from .text_render import (render_hours_rich_html, render_hours_text,
                          render_morning_rich_html, render_morning_text)
from .weather import EVENING_HOURS, fetch_day_hours, fetch_forecast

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
    "Официрска плажа",
    "Шодрош",
    "Лимански парк",
    "Нови парк код СПЕНСа",
]


# The antikafa: an ad-hoc Saturday or Sunday evening, started by command rather
# than by the schedule. Both polls let people add their own answer.
SATURDAY, SUNDAY = 5, 6
DEFAULT_ANTIKAFA_OPTIONS = ["Да"]
DEFAULT_ANTIKAFA_PLACES = ["Официрска плажа", "Шодрош"]


def _next_weekday(today: date, weekday: int) -> date:
    """The nearest such weekday today or later — never one already past."""
    return today + timedelta(days=(weekday - today.weekday()) % 7)


def _option_map(poll: dict) -> list[tuple[str, str]]:
    """(persistent_id, text) from a sendPoll reply or a 'poll' update. Persistent
    ids are the stable handle: the 0-based option_ids shift as options are added."""
    return [(o["persistent_id"], o.get("text", ""))
            for o in (poll.get("options") or []) if o.get("persistent_id")]


def _send_tracked_poll(tg: TelegramClient, store: Store, now: datetime, target,
                       *, question: str, options: list[str], kind: str, role: str,
                       allow_adding_options: bool = False,
                       parent_message_id: int | None = None,
                       target_date: date | None = None) -> tuple[int, int]:
    """Send a poll and record everything the announcement will later need: the
    message, Telegram's own poll id, and what each option id means."""
    msg = tg.send_poll(question, options, chat_id=target,
                       allow_adding_options=allow_adding_options)
    chat_id = int(msg["chat"]["id"])
    message_id = msg["message_id"]
    poll = msg.get("poll") or {}
    poll_id = poll.get("id")
    store.add_poll(chat_id, message_id, now, kind, poll_id, role,
                   parent_message_id, target_date)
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
        _pin(tg, target, day_msg)   # stays up until the poll closes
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
    # pinned like the real thing, so the test exercises the same path — which
    # also means running /poll in the production group notifies everyone
    _pin(tg, target, day_msg)
    _send_tracked_poll(tg, store, now, target,
                       question=cfg.place_question,
                       options=cfg.place_options or DEFAULT_PLACE_OPTIONS,
                       kind="test", role="place",
                       allow_adding_options=True, parent_message_id=day_msg)


def pick_winner_weekday(options: list[dict]) -> tuple[int | None, list[int], int]:
    """From the poll's options pick the winning weekday (0..6).

    Returns (winner, tied weekdays, their vote count). Only options whose text is
    a day name count; the winner is None if none are day names or nobody voted.
    A draw is settled by lot, and `tied` lets the caller say so — it keeps the
    poll's own order, so the note lists the days as people saw them.
    """
    candidates = [(opt.get("voter_count", 0), wd) for opt in options
                  if (wd := i18n.name_to_weekday(opt.get("text", ""))) is not None]
    if not candidates:
        return None, [], 0
    top_votes = max(votes for votes, _wd in candidates)
    if top_votes == 0:
        return None, [], 0
    tied = [wd for votes, wd in candidates if votes == top_votes]
    return (random.choice(tied) if len(tied) > 1 else tied[0]), tied, top_votes


def _counts(poll: dict) -> list[tuple[str, str, int]]:
    """(persistent_id, text, voter_count) out of a Poll object."""
    return [(o["persistent_id"], o.get("text", ""), int(o.get("voter_count") or 0))
            for o in (poll.get("options") or []) if o.get("persistent_id")]


def _stop_poll(tg: TelegramClient, store: Store, p,
               now: datetime) -> tuple[str, dict | None]:
    """Close one poll. 'ok' with the closed poll, 'gone' when Telegram refuses for
    good (already closed, message deleted), 'retry' for anything transient.

    A successful reply is written to the database before this returns, so a crash
    between closing the poll and saving its result does not lose the counts.
    """
    try:
        res = tg.stop_poll(p.message_id, chat_id=p.chat_id)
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
    if p.poll_id:
        store.save_poll_counts(p.poll_id, _counts(res), True, now)
    store.clear_needs_close(p.chat_id, p.message_id)
    return "ok", res


def _recover_counts(store: Store, p) -> dict | None:
    """Rebuild a closed poll's result from what we already stored.

    Telegram sends a final 'poll' update when a poll closes. If the stopPoll
    reply was lost and the retry only says "already closed", those stored counts
    are the whole result — without them it would be thrown away.
    """
    if not p.poll_id or not store.poll_is_closed(p.poll_id):
        return None
    counts = store.poll_counts(p.poll_id)
    if not counts:
        return None
    log.info("Recovered the result of poll %s in chat %s from stored counts",
             p.message_id, p.chat_id)
    return {"options": [{"text": text, "voter_count": n} for _pid, text, n in counts]}


def _forget(store: Store, *polls) -> None:
    """Drop the ballots of finished polls. Safe once the result is persisted: the
    announcement carries pre-rendered text, not a promise to recount."""
    for p in polls:
        if p is not None and p.poll_id:
            store.drop_poll_data(p.poll_id)


def _cohort(store: Store, day_poll, wanted: set[str]) -> set[str]:
    """Everyone whose ballot in the first poll includes one of `wanted`."""
    return {voter for voter, picks in store.votes_for(day_poll.poll_id).items()
            if wanted & set(picks)}


def _place_block(cfg: Config, store: Store, day_poll, place_poll,
                 wanted: set[str], header: str, day_tie: str = "") -> str | None:
    """The location part of an announcement, counting only the ballots of the
    people whose first-poll answer is in `wanted`.

    The cohort and the tally come from poll_answer updates this bot recorded. If
    the bot was down while somebody voted, that vote is invisible here — a poll's
    ballots cannot be read back after the fact.
    """
    if place_poll is None:
        return None
    if not day_poll.poll_id or not place_poll.poll_id:
        log.warning("Missing poll ids for the pair in chat %s — no ballots to "
                    "cross-reference", day_poll.chat_id)
        return i18n.place_block(None, [], header, cfg.image_lang)

    cohort = _cohort(store, day_poll, wanted)
    counts: dict[str, int] = {}
    for voter, picks in store.votes_for(place_poll.poll_id).items():
        if voter not in cohort:
            continue
        for pid in set(picks):
            counts[pid] = counts.get(pid, 0) + 1

    tally = [(text, counts[pid]) for pid, text
             in store.poll_options(place_poll.poll_id) if counts.get(pid)]
    tally.sort(key=lambda t: -t[1])
    log.info("Place tally in chat %s: cohort=%d, %s",
             day_poll.chat_id, len(cohort), tally)
    if not tally:
        return i18n.place_block(None, [], header, cfg.image_lang)   # no place line

    # A draw is settled by lot rather than by poll order, and the announcement
    # says so — picking the first option silently would look arbitrary.
    top = [text for text, n in tally if n == tally[0][1]]
    winner = random.choice(top) if len(top) > 1 else top[0]
    note = (i18n.tie_note(top, tally[0][1], winner, cfg.image_lang)
            if len(top) > 1 else "")
    return i18n.place_block(winner, tally, header, cfg.image_lang, tie=note,
                            day_tie=day_tie)


def _place_result(cfg: Config, store: Store, day_poll, place_poll,
                  winner: int | None, day_tie: str = "") -> str | None:
    """The coffee flavour: the cohort is whoever voted for the winning weekday,
    which Telegram's own counts decided."""
    if winner is None or place_poll is None:
        return None
    if not day_poll.poll_id:
        return i18n.place_block(None, [], "", cfg.image_lang)
    wanted = {pid for pid, text in store.poll_options(day_poll.poll_id)
              if i18n.name_to_weekday(text) == winner}
    return _place_block(cfg, store, day_poll, place_poll, wanted,
                        i18n.coffee_place_header(winner, cfg.image_lang), day_tie)


def process_open_polls(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
                       force: bool = False, only_chat: int | None = None,
                       sync=None) -> None:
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
        in_window = cfg.coffee_enabled and _announce_window(cfg, p.created_at, now)
        expired = now - p.created_at >= timedelta(hours=cfg.poll_open_hours)
        return (force or in_window or expired, bool(force or in_window))

    # the votes still queued at Telegram belong in the tally, so they are
    # collected once, after the polls are shut and before anything is counted
    synced = [False]

    def sync_once() -> None:
        if sync is not None and not synced[0]:
            synced[0] = True
            try:
                sync()
            except Exception:
                log.exception("Could not collect the last updates before tallying")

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
                status, _ = _stop_poll(tg, store, place, now)
                if status == "retry":
                    continue  # nothing closed yet — try the pair again next pass
                store.close_poll_silently(place.chat_id, place.message_id)

        status, poll = _stop_poll(tg, store, p, now)
        if status == "retry":
            continue
        _unpin(tg, store, p.chat_id, p.message_id)   # the result takes over
        if status == "gone":
            poll = _recover_counts(store, p)
            if poll is None:
                log.error("Votes for poll %s in chat %s are unrecoverable",
                          p.message_id, p.chat_id)
                store.save_poll_result(p.chat_id, p.message_id, None, announce=False)
                _forget(store, p, place)
                continue

        sync_once()   # voting is over; pick up whatever arrived while it closed

        announce = (cfg.coffee_enabled and may_announce
                    and candidates.get(p.chat_id) == p.message_id)
        winner, tied_days, day_votes = (
            pick_winner_weekday(poll.get("options", [])) if announce
            else (None, [], 0))
        if winner is not None and _next_weekday(p.created_at.date(), winner) < now.date():
            # recovered too late: the day it would announce is already behind us
            log.warning("Poll %s in chat %s won a day that has passed; not "
                        "announcing", p.message_id, p.chat_id)
            winner, announce = None, False
        lang = cfg.image_lang
        day_tie = (i18n.tie_note([i18n.weekday_acc(wd, lang) for wd in tied_days],
                                 day_votes, i18n.weekday_name(winner, lang), lang)
                   if winner is not None and len(tied_days) > 1 else "")
        place_text = _place_result(cfg, store, p, place, winner, day_tie)
        if place_text is None and day_tie:   # no place poll: the lot still gets said
            place_text = day_tie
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
        status, _ = _stop_poll(tg, store, p, now)
        if status == "retry":
            continue
        store.close_poll_silently(p.chat_id, p.message_id)
        _forget(store, p)
        log.info("Closed stray place poll msg_id=%s in chat %s",
                 p.message_id, p.chat_id)

    _flush_announcements(cfg, tg, store, now, only_chat)


# A missed evening announcement may still go out the next morning, up to this
# hour exclusive: 07:59 still publishes, 08:00 does not. With runs every five
# minutes, the last ordinary slot before the boundary is 07:55.
RECOVERY_HOUR = 8


def _announce_deadline(created_at: datetime, tz) -> datetime:
    """08:00 on the day after the poll was published, in the bot's timezone."""
    day = created_at.astimezone(tz).date() + timedelta(days=1)
    return datetime.combine(day, clock(RECOVERY_HOUR), tzinfo=tz)


def _announce_window(cfg: Config, created_at: datetime, now: datetime) -> bool:
    """From COFFEE_HOUR on the day the poll went up, until the cut-off."""
    tz = now.tzinfo
    start = datetime.combine(created_at.astimezone(tz).date(),
                             clock(cfg.coffee_hour), tzinfo=tz)
    return start <= now < _announce_deadline(created_at, tz)


def _flush_announcements(cfg: Config, tg: TelegramClient, store: Store,
                         now: datetime, only_chat: int | None = None) -> None:
    """Send every captured-but-unsent result. Runs on each pass, so a failure here
    simply means the announcement waits for the next one instead of being lost."""
    for chat_id, message_id, winner, place_text, created_at in store.pending_announcements():
        if only_chat is not None and chat_id != only_chat:
            continue
        if now >= _announce_deadline(created_at, now.tzinfo):
            log.warning("Past the %02d:00 cut-off — dropping the announcement for "
                        "chat %s (poll from %s)", RECOVERY_HOUR, chat_id,
                        created_at.date())
            store.mark_announced(chat_id, message_id)
            continue
        if _next_weekday(created_at.date(), winner) < now.date():
            log.warning("The day announced for chat %s has passed — dropping it",
                        chat_id)
            store.mark_announced(chat_id, message_id)
            continue
        text = i18n.coffee_text(winner, cfg.image_lang)
        if place_text:
            # rendered when the polls were closed, so a retry can never disagree
            # with the attempt that failed
            text = f"{text}\n{place_text}"
        try:
            sent = tg.send_message(text, chat_id=chat_id)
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
        # the result stays pinned through the day it is about
        _pin_result(tg, store, chat_id, message_id, sent,
                    _next_weekday(created_at.date(), winner))
        log.info("Announced coffee winner weekday=%d -> chat %s", winner, chat_id)


def _drop_pins(tg: TelegramClient, store: Store, chat_id: int,
               message_id: int) -> None:
    """Unpin a poll and, if its result was already announced and pinned, that
    too — cancelling silently must not leave «Кофе во вторник» at the top of the
    chat all Tuesday."""
    _unpin(tg, store, chat_id, message_id)
    result_id = store.result_pin(chat_id, message_id)
    if result_id is not None:
        _unpin(tg, store, chat_id, result_id)
        store.clear_result_pin(chat_id, message_id)


def cancel_coffee(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
                  chat_id: int) -> None:
    """Cancel this week's coffee in one chat, silently.

    Every coffee poll of the current ISO week is taken — open or closed, test or
    scheduled, day or place — because a newer test poll must not hide an older
    one whose result is still sitting in the announcement queue. The suppression
    is written to the database first, before any network call, so a failure
    halfway through cannot let a cancelled result escape.
    """
    lang = i18n.lang_or_default(cfg.image_lang)
    week_key = now.strftime("%G-W%V")
    polls = store.coffee_polls_of_week(chat_id, week_key)
    if not polls:
        tg.send_message(i18n.LABELS[lang]["coffee_cancel_none"], chat_id=chat_id)
        return
    if all(p.cancelled for p in polls):
        tg.send_message(i18n.LABELS[lang]["coffee_cancel_already"], chat_id=chat_id)
        return

    for p in polls:                      # suppress first, then act on Telegram
        store.mark_poll_cancelled(p.chat_id, p.message_id)

    for p in polls:
        if not p.closed and _stop_poll(tg, store, p, now)[0] == "retry":
            # Telegram still owes us the close; until it happens people can keep
            # voting, so the task outlives this run and this process
            store.mark_needs_close(p.chat_id, p.message_id)
        _drop_pins(tg, store, p.chat_id, p.message_id)
        _forget(store, p)
    # no public notice — cancellation is silent by request
    log.info("Coffee cancelled for chat %s: %d poll(s) of %s",
             chat_id, len(polls), week_key)


def reap_closes(cfg: Config, tg: TelegramClient, store: Store,
                now: datetime) -> None:
    """Retry the closes Telegram refused earlier. A cancelled poll that is still
    open collects votes nobody will ever count."""
    for p in store.polls_needing_close():
        if _stop_poll(tg, store, p, now)[0] != "retry":
            store.clear_needs_close(p.chat_id, p.message_id)
            log.info("Closed poll %s in chat %s on retry", p.message_id, p.chat_id)


def _pin(tg: TelegramClient, chat_id, message_id: int) -> bool:
    """Pin loudly — everyone is notified, which is the point of pinning here.

    Best effort: needs the 'pin messages' admin right, and failing to pin must
    never cost the message itself.
    """
    try:
        tg.pin_chat_message(message_id, chat_id=chat_id)
        return True
    except Exception as e:
        log.warning("Could not pin %s in chat %s — the bot needs the 'pin "
                    "messages' admin right: %s", message_id, chat_id, e)
        return False


def _unpin(tg: TelegramClient, store: Store, chat_id, message_id: int) -> None:
    """Unpin, and queue a retry if Telegram might yet say yes.

    A dropped unpin is not a small loss: nothing else in the schema points at
    that message afterwards, so it would stay pinned in the chat forever. A 400
    (never pinned, message gone) is as final as success.
    """
    try:
        tg.unpin_chat_message(message_id, chat_id=chat_id)
    except TelegramError as e:
        if not e.is_permanent:
            log.warning("Could not unpin %s in chat %s, queued for retry: %s",
                        message_id, chat_id, e)
            store.queue_unpin(int(chat_id), message_id)
            return
        log.debug("Unpin of %s in chat %s refused: %s", message_id, chat_id, e)
    except Exception as e:
        log.warning("Could not unpin %s in chat %s, queued for retry: %s",
                    message_id, chat_id, e)
        store.queue_unpin(int(chat_id), message_id)
        return
    store.clear_unpin(int(chat_id), message_id)


def reap_unpins(cfg: Config, tg: TelegramClient, store: Store,
                now: datetime) -> None:
    """Retry the unpins that failed earlier."""
    for chat_id, message_id in store.pending_unpins():
        _unpin(tg, store, chat_id, message_id)


def _retire_antikafa(cfg: Config, tg: TelegramClient, store: Store,
                     day_polls: list, now: datetime) -> None:
    """Close and unpin antikafa sets without announcing anything — used when a
    new set supersedes an unfinished one, and when an evening has simply passed."""
    for day_poll in day_polls:
        place = store.child_place_poll(day_poll.chat_id, day_poll.message_id,
                                       role="anti_place")
        for p in (place, day_poll):
            if p is None or p.closed:
                continue
            if _stop_poll(tg, store, p, now)[0] == "retry":
                # closed here but still open in Telegram: people can keep voting
                # on a poll nothing will tally. Unpinned below, so it is at least
                # out of the way, and the replacement set is the live one.
                log.error("Retired poll %s in chat %s could not be closed in "
                          "Telegram; it is now orphaned", p.message_id, p.chat_id)
            store.close_poll_silently(p.chat_id, p.message_id)
        _unpin(tg, store, day_poll.chat_id, day_poll.message_id)
        _forget(store, day_poll, place)
        log.info("Retired antikafa set msg_id=%s in chat %s (evening %s)",
                 day_poll.message_id, day_poll.chat_id, day_poll.target_date)


def _pin_result(tg: TelegramClient, store: Store, chat_id: int, poll_message_id: int,
                sent: dict | None, until: date) -> None:
    """Pin an announcement through the day it is about.

    Written to the database *before* the pin is attempted: a row with nothing
    pinned costs one harmless unpin later, whereas a pin with no row would stay
    up forever — and a redeploy can land between the two calls.
    """
    result_id = (sent or {}).get("message_id")
    if not result_id:
        return
    store.set_result_pin(chat_id, poll_message_id, result_id, until)
    _pin(tg, chat_id, result_id)


def reap_result_pins(cfg: Config, tg: TelegramClient, store: Store,
                     now: datetime) -> None:
    """Unpin announcements whose day is over — a result pinned for Tuesday comes
    down once Tuesday has ended, not before."""
    for chat_id, result_id, poll_id in store.expired_result_pins(now.date()):
        _unpin(tg, store, chat_id, result_id)
        store.clear_result_pin(chat_id, poll_id)
        log.info("Unpinned the result message %s in chat %s", result_id, chat_id)


def reap_antikafa(cfg: Config, tg: TelegramClient, store: Store,
                  now: datetime) -> None:
    """Close sets whose evening is past. They live until the result command, but
    not past the day itself — otherwise a forgotten poll stays pinned for weeks."""
    expired = store.expired_antikafa(now.date())
    if expired:
        _retire_antikafa(cfg, tg, store, expired, now)


def _antikafa_yes_ids(cfg: Config, store: Store, day_poll) -> set[str]:
    """Persistent ids of the «Да» option — the one the bot itself created.

    Everything after it was added by a voter, and adding your own answer is not
    the same as saying you are in.
    """
    options = store.poll_options(day_poll.poll_id) if day_poll.poll_id else []
    if not options:
        return set()
    # by position, not by text: the bot's own options come first, and matching on
    # the word «Да» would let somebody add an option spelled the same way
    created = len(cfg.antikafa_options or DEFAULT_ANTIKAFA_OPTIONS)
    return {pid for pid, _text in options[:created]}


def post_antikafa(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
                  weekday: int, chat_id: int | str | None = None) -> None:
    """Post an antikafa set: the «Антикафа в субботу» poll (pinned, loudly), the
    location poll, then that evening's hourly forecast.

    The forecast is best effort — the polls are the point of the command, and
    re-running it to recover a failed table would duplicate them.
    """
    target = chat_id or cfg.chat_id
    chat_key = int(target)
    lang = i18n.lang_or_default(cfg.image_lang)
    day = _next_weekday(now.date(), weekday)

    # a new set supersedes anything still open in this chat
    _retire_antikafa(cfg, tg, store, store.open_antikafa_days(chat_key), now)

    try:
        _send_evening_forecast(cfg, tg, day, weekday, target, now)
    except Exception:
        # still best effort, but now it fails before anything has been posted
        log.exception("Evening forecast for %s failed; posting the polls anyway", day)

    _chat, day_msg = _send_tracked_poll(
        tg, store, now, target,
        question=i18n.antikafa_question(weekday, lang),
        options=cfg.antikafa_options or DEFAULT_ANTIKAFA_OPTIONS,
        kind="antikafa", role="anti_day",
        allow_adding_options=True, target_date=day)
    _pin(tg, target, day_msg)

    _send_tracked_poll(
        tg, store, now, target,
        question=cfg.antikafa_place_question or i18n.LABELS[lang]["anti_place_question"],
        options=cfg.antikafa_place_options or DEFAULT_ANTIKAFA_PLACES,
        kind="antikafa", role="anti_place",
        allow_adding_options=True, parent_message_id=day_msg, target_date=day)


def _send_evening_forecast(cfg: Config, tg: TelegramClient, day: date,
                           weekday: int, target, now: datetime) -> None:
    hours = fetch_day_hours(cfg.latitude, cfg.longitude, cfg.timezone,
                            day, now.date())
    if not hours:
        log.warning("Open-Meteo returned no hours for %s — no evening table", day)
        return
    title = i18n.evening_title(weekday, EVENING_HOURS.start, EVENING_HOURS.stop - 1,
                               cfg.image_lang)
    try:
        tg.send_rich_message(html=render_hours_rich_html(hours, title, cfg.image_lang),
                             chat_id=target)
        log.info("Sent evening table for %s (%d hours) -> chat %s",
                 day, len(hours), target)
    except Exception as e:
        log.warning("sendRichMessage failed (%s) — falling back to the text view", e)
        tg.send_message(render_hours_text(hours, title, cfg.image_lang), chat_id=target)


def antikafa_result(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
                    chat_id: int, sync=None) -> None:
    """Close this chat's antikafa set and post the outcome.

    The result is written to the database before it is sent, so a send that fails
    can be finished by running the command again rather than vanishing with the
    ballots. If several sets are open, the nearest evening is the one meant.
    """
    lang = i18n.lang_or_default(cfg.image_lang)
    sets = store.open_antikafa_days(chat_id)
    if not sets:
        pending = store.unannounced_antikafa(chat_id)
        if pending is None:
            tg.send_message(i18n.LABELS[lang]["anti_no_poll"], chat_id=chat_id)
            return
        message_id, text, until, poll_id = pending   # a previous send never landed
        if until < now.date():
            # that evening has been and gone; announcing it now would only
            # confuse the chat, and pinning it would be undone within the hour
            store.mark_announced(chat_id, message_id)
            if poll_id:
                store.drop_poll_data(poll_id)
            stale_place = store.child_place_poll(chat_id, message_id,
                                                 role="anti_place")
            _forget(store, stale_place)
            tg.send_message(i18n.LABELS[lang]["anti_no_poll"], chat_id=chat_id)
            log.info("Dropped a stale antikafa result (%s) in chat %s",
                     until, chat_id)
            return
        sent = tg.send_message(text, chat_id=chat_id)
        store.mark_announced(chat_id, message_id)
        _pin_result(tg, store, chat_id, message_id, sent, until)
        log.info("Re-sent a pending antikafa result in chat %s", chat_id)
        return

    day_poll = sets[0]
    place = store.child_place_poll(chat_id, day_poll.message_id, role="anti_place")
    weekday = (day_poll.target_date or now.date()).weekday()

    # close the location poll first: its ballots are already local, so a failure
    # there costs nothing, while closing the main poll is the irreversible step
    if place is not None and not place.closed:
        status, _ = _stop_poll(tg, store, place, now)
        if status == "retry":
            raise RuntimeError("could not close the antikafa location poll")
        store.close_poll_silently(place.chat_id, place.message_id)

    status, _poll = _stop_poll(tg, store, day_poll, now)
    if status == "retry":
        raise RuntimeError("could not close the antikafa poll")

    if sync is not None:
        # voting is over; collect the ballots still queued at Telegram before
        # anything is counted
        try:
            sync()
        except Exception:
            log.exception("Could not collect the last updates before tallying")
    # a 'gone' poll is fine here: unlike the coffee flow this result is counted
    # from the bot's own ballots, not from Telegram's returned totals

    yes_ids = _antikafa_yes_ids(cfg, store, day_poll)
    going = _cohort(store, day_poll, yes_ids) if day_poll.poll_id else set()
    if going:
        text = i18n.antikafa_text(weekday, lang)
        block = _place_block(cfg, store, day_poll, place, yes_ids,
                             i18n.antikafa_place_header(lang))
        if block:
            text = f"{text}\n{block}"
    else:
        text = i18n.LABELS[lang]["anti_none"]

    # persist before sending, then send, then mark it done
    evening = day_poll.target_date or now.date()
    store.save_poll_result(chat_id, day_poll.message_id, weekday,
                           announce=True, place_text=text)
    _unpin(tg, store, day_poll.chat_id, day_poll.message_id)
    sent = tg.send_message(text, chat_id=chat_id)
    store.mark_announced(chat_id, day_poll.message_id)
    _pin_result(tg, store, chat_id, day_poll.message_id, sent, evening)
    _forget(store, day_poll, place)
    log.info("Antikafa result for %s in chat %s: %d going",
             day_poll.target_date, chat_id, len(going))


# How long one worker owns the weekly post. It must outlast a normal run, since
# an expired lease is the only evidence available that the owner has died.
POST_LEASE_SECONDS = 900


def scheduled_pass(cfg: Config, tg: TelegramClient, store: Store, now: datetime,
                   owner: str = "local", sync=None) -> None:
    """Close due polls, run the reapers, and post once a week on the scheduled day.

    Condition for posting: weekday == POST_WEEKDAY and hour >= POST_HOUR. The
    weekly dedup means it fires once even though many scheduled runs may match,
    and it can catch up later the same day if a run was missed.
    """
    process_open_polls(cfg, tg, store, now, sync=sync)
    reap_antikafa(cfg, tg, store, now)
    reap_result_pins(cfg, tg, store, now)
    reap_unpins(cfg, tg, store, now)
    reap_closes(cfg, tg, store, now)

    # Before the weekly block: that one returns early once the week is posted,
    # and 25 July lands on a Monday often enough to matter.
    if ((now.month, now.day) == (i18n.FIRST_COFFEE_MONTH, i18n.FIRST_COFFEE_DAY)
            and now.hour >= cfg.post_hour):
        # The posts table is just an atomic once-per-key gate here.
        # shortcut: claimed before sending, so a failed send drops that year's
        # greeting; give it a stage like the weekly post if that ever matters.
        if store.claim_post(f"anniversary-{now.year}", now):
            years = now.year - i18n.FIRST_COFFEE_YEAR
            tg.send_message(i18n.anniversary_text(years, cfg.image_lang),
                            chat_id=cfg.chat_id)
            log.info("Posted the %d-year anniversary greeting", years)

    if now.weekday() == cfg.post_weekday and now.hour >= cfg.post_hour:
        week_key = now.strftime("%G-W%V")
        if store.post_stage(week_key) == "done":
            return
        # A half-finished stage is not proof that the worker died — it may still
        # be sending. Only an expired lease is, so ownership is taken explicitly.
        lease = f"post:{week_key}"
        if not store.acquire_lease(lease, owner, now, POST_LEASE_SECONDS):
            holder = store.lease_holder(lease)
            log.info("Week %s is owned by %s until %s — standing down", week_key,
                     holder[0] if holder else "?", holder[1] if holder else "?")
            return
        try:
            stage = store.post_stage(week_key)
            if stage is None:
                store.claim_post(week_key, now)
                stage = "claimed"
            else:
                log.info("Resuming an interrupted post for %s at stage %r",
                         week_key, stage)
            log.info("Scheduled slot hit — posting for %s", week_key)
            do_post(cfg, tg, store, now, week_key=week_key, stage=stage)
        finally:
            store.release_lease(lease, owner)


def run_tick(cfg: Config) -> int:
    """The production entrypoint — one scheduled run, then exit. See bot/tick.py."""
    from .tick import run_tick as _run
    return _run(cfg)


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
    ("antikafa_subota", "Antikafa on the nearest Saturday: polls + evening forecast"),
    ("antikafa_nedelja", "Antikafa on the nearest Sunday: polls + evening forecast"),
    ("antikafa_itog", "Close the antikafa polls and post the result"),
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
    "antikafa_subota", "antikafa_nedelja", "antikafa_itog",
    "chatid", "ping", "help", "start",
}

_HELP = (
    "🚲☕ <b>Coffee Ride bot</b>\n"
    "/weather — только текстовый прогноз\n"
    "/table — тестовый вид: rich-таблица (Bot API 10.1)\n"
    "/poll — только опросы: день и место (тестовые)\n"
    "/closepoll — закрыть опрос и подвести итог (тест)\n"
    "/cancel — отменить кофе на эту неделю (итог не публикуется)\n"
    "/antikafa_subota — антикафа в ближайшую субботу: опросы + прогноз на вечер\n"
    "/antikafa_nedelja — антикафа в ближайшее воскресенье\n"
    "/antikafa_itog — закрыть опросы антикафы и подвести итог\n"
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

    bot_username = resolve_bot_username(tg)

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
        return user_id in cached[1]
    try:
        members = tg.get_chat_administrators(chat_id)
    except Exception as e:
        # An expired list is not evidence of anything: somebody removed as admin
        # a month ago would still pass. Refuse instead, and drop the stale entry.
        log.warning("getChatAdministrators failed for chat %s — refusing the "
                    "command rather than trusting an expired list: %s", chat_id, e)
        _admin_cache.pop(chat_id, None)
        return False
    admins = {m["user"]["id"] for m in members if "user" in m}
    _admin_cache[chat_id] = (now, admins)
    return user_id in admins


def resolve_bot_username(tg: TelegramClient, attempts: int = 3,
                         delay: float = 2.0) -> str | None:
    """The bot's own @name, retried a few times.

    Without it a command addressed to another bot cannot be told apart, so the
    caller must skip those rather than run them. One failed call at start-up
    used to poison the whole process; here every run tries again.
    """
    for i in range(1, attempts + 1):
        try:
            name = tg.get_me().get("username")
            log.info("Bot username: @%s", name)
            return name
        except Exception as e:
            log.warning("getMe failed (%d/%d): %s", i, attempts, e)
            if i < attempts:
                time.sleep(delay)
    log.error("Own username unknown — commands addressed with @ will be ignored")
    return None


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


def _handle_update(cfg, tg, store, tz, upd, bot_username: str | None = None,
                   sync=None) -> None:
    """Apply one update. `sync` collects the ballots still queued at Telegram and
    is handed to the commands that close and count a poll, so a command cannot
    tally on a staler picture than the schedule would."""
    answer = upd.get("poll_answer")
    if answer:
        _record_poll_answer(store, answer, datetime.now(tz))
        return

    poll = upd.get("poll")
    if poll:
        # Option texts (a voter may have added one), and the counts, which are
        # what makes a lost stopPoll reply recoverable.
        if poll.get("id"):
            store.save_poll_counts(poll["id"], _counts(poll),
                                   bool(poll.get("is_closed")), datetime.now(tz))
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
    if addressee:
        if bot_username is None:
            # cannot tell «mine» from «someone else's»; leave it entirely alone,
            # including the deletion below
            log.warning("Ignoring /%s@%s — own username unknown", cmd, addressee)
            return
        if addressee.lower() != bot_username.lower():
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
                               force=True, only_chat=chat_id, sync=sync)
            tg.send_message("✅ Опрос закрыт, итог подведён.", chat_id=chat_id)
        elif cmd == "antikafa_subota":
            post_antikafa(cfg, tg, store, datetime.now(tz), SATURDAY, chat_id=chat_id)
        elif cmd == "antikafa_nedelja":
            post_antikafa(cfg, tg, store, datetime.now(tz), SUNDAY, chat_id=chat_id)
        elif cmd == "antikafa_itog":
            antikafa_result(cfg, tg, store, datetime.now(tz), chat_id, sync=sync)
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
