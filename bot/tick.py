"""One scheduled run: drain the update queue, apply it, run the schedule, exit.

This is the production entrypoint. Nothing here waits for the next hour — the
process ends and Railway's cron starts the next one. That shapes the design:

* Voting needs no process at all. Telegram holds undelivered updates for about
  24 hours, so minutes between runs are comfortably inside the window; a much
  longer outage is not, and those individual ballots are simply gone.
* Updates are written to the database *before* the read offset that confirms
  them moves, so a crash costs a redelivery, never an event.
* Every run has a finite budget. Railway skips a scheduled run while the
  previous one is still going, so a run that overstays starves the schedule.
  Railway also refuses schedules closer together than five minutes.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import time
import uuid
import zlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import app, calendar_feed
from .config import Config
from .store import Store
from .telegram_api import TelegramClient

log = logging.getLogger("bot.tick")

RUN_LEASE = "tick"
#  Telegram caps one getUpdates reply at 100 updates.
BATCH = 100
MAX_BATCHES = 50          # 5000 updates in one run is already pathological
RESERVE_SECONDS = 15      # never start another round trip with less than this
KEEP_UPDATES = timedelta(days=3)


def sync_command_menu(tg: TelegramClient, store: Store) -> None:
    """Register the /-menu with Telegram, but only when it has actually changed.

    `serve` used to do this at start-up; a scheduled run has no start-up, and
    calling setMyCommands on every run would be thousands of pointless requests
    a month. The fingerprint of the list is kept in the database instead, so the
    call happens once after a deploy that changed the commands.
    """
    fingerprint = zlib.crc32(
        json.dumps(app._COMMANDS, ensure_ascii=False).encode("utf-8"))
    if store.get_cursor("commands") == fingerprint:
        return
    try:
        tg.set_my_commands(app._COMMANDS)
    except Exception as e:
        log.warning("setMyCommands failed, will retry next run: %s", e)
        return
    store.set_cursor("commands", fingerprint)
    log.info("Command menu registered (%d commands)", len(app._COMMANDS))


def _owner() -> str:
    """Identifies this run in the lease table; unique per process."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def _kind(upd: dict) -> str:
    for key in ("poll_answer", "poll", "message"):
        if key in upd:
            return "command" if key == "message" else key
    return "other"


class Budget:
    """Wall-clock allowance for one run."""

    def __init__(self, seconds: float):
        self.deadline = time.monotonic() + seconds

    @property
    def left(self) -> float:
        return self.deadline - time.monotonic()

    def spent(self, reserve: float = 0.0) -> bool:
        return self.left <= reserve


def drain(tg: TelegramClient, store: Store, now: datetime, budget: Budget) -> int:
    """Fetch everything Telegram is holding, in short polls, and persist it.

    The cursor advances in the same transaction as the rows, and Telegram only
    treats an update as delivered once a later call carries a higher offset — so
    the database is always at least as far along as Telegram believes we are.
    """
    fetched = 0
    for _ in range(MAX_BATCHES):
        if budget.spent(RESERVE_SECONDS):
            log.warning("Budget nearly spent — leaving the rest of the queue for "
                        "the next run")
            break
        cursor = store.update_cursor()
        try:
            updates = tg.get_updates(cursor + 1 if cursor is not None else None,
                                     timeout=0)
        except Exception as e:
            log.warning("getUpdates failed: %s", e)
            break
        if not updates:
            break
        store.record_updates(
            [(u["update_id"], _kind(u), json.dumps(u, ensure_ascii=False))
             for u in updates], now)
        fetched += len(updates)
        if len(updates) < BATCH:
            break   # the queue is drained; the next call only confirms it
    if fetched:
        log.info("Fetched %d update(s)", fetched)
    return fetched


def apply_pending(cfg: Config, tg: TelegramClient, store: Store, tz,
                  budget: Budget, bot_username: str | None,
                  only_data: bool = False, sync=None) -> int:
    """Act on everything stored but not yet handled, oldest first.

    A command is marked 'started' before it runs and is never retried if the run
    dies mid-flight: it may already have posted to the chat, and Telegram and
    SQLite are not one transaction. Losing a command is the lesser harm.
    """
    if not only_data:
        for uid in store.interrupted_updates():
            log.error("Update %s was interrupted while running a command; not "
                      "retrying it — it may already have acted on the chat", uid)
            store.set_update_state(uid, "done")

    applied = 0
    while not budget.spent(RESERVE_SECONDS):
        batch = store.pending_updates(200)
        if not batch or (only_data and not any(
                k in ("poll_answer", "poll") for _u, k, _p in batch)):
            break
        for update_id, kind, payload in batch:
            if budget.spent(RESERVE_SECONDS):
                log.warning("Budget spent — %d update(s) left for the next run",
                            len(store.pending_updates(1)))
                return applied
            if only_data and kind not in ("poll_answer", "poll"):
                # called from inside a command that is counting votes: take the
                # ballots, leave other commands for the outer loop
                continue
            try:
                upd = json.loads(payload)
            except ValueError:
                log.error("Update %s is not valid JSON; dropping it", update_id)
                store.set_update_state(update_id, "done")
                continue
            if kind == "command":
                store.set_update_state(update_id, "started")
            try:
                app._handle_update(cfg, tg, store, tz, upd, bot_username, sync=sync)
            except Exception:
                log.exception("Update %s failed", update_id)
            store.set_update_state(update_id, "done")
            applied += 1
            if kind == "command":
                # the command may have pulled in and applied newer ballots via
                # sync; replaying the rest of this stale batch would overwrite
                # them with older ones, so re-read the queue instead
                break
    if applied:
        log.info("Applied %d update(s)", applied)
    return applied


def run_tick(cfg: Config) -> int:
    """One run. Returns a process exit code."""
    tz = ZoneInfo(cfg.timezone)
    budget = Budget(cfg.tick_budget_seconds)
    tg = TelegramClient(cfg.bot_token, cfg.chat_id)
    store = Store(cfg.data_dir)
    owner = _owner()

    # The lease outlives the budget, so a run killed mid-flight still blocks the
    # next one briefly rather than letting two runs share the queue.
    if not store.acquire_lease(RUN_LEASE, owner, datetime.now(tz),
                               cfg.tick_budget_seconds + 60):
        holder = store.lease_holder(RUN_LEASE)
        log.warning("Another run holds the lease until %s — exiting",
                    holder[1] if holder else "?")
        return 0

    try:
        bot_username = app.resolve_bot_username(tg)
        sync_command_menu(tg, store)

        def sync() -> None:
            """Collect what arrived while the polls were being closed.

            Only votes and poll state are applied here — running further commands
            from inside a command would nest without end.
            """
            drain(tg, store, datetime.now(tz), budget)
            apply_pending(cfg, tg, store, tz, budget, bot_username, only_data=True)

        drain(tg, store, datetime.now(tz), budget)
        apply_pending(cfg, tg, store, tz, budget, bot_username, sync=sync)

        if budget.spent(RESERVE_SECONDS):
            # Better a late schedule than a half-counted result: whatever is left
            # in the queue is still on disk, and the next run starts with it.
            log.warning("Budget spent on the queue — skipping the schedule this run")
            return 0

        app.scheduled_pass(cfg, tg, store, datetime.now(tz), owner=owner, sync=sync)
        calendar_feed.publish(store, tz, cfg.image_lang)
        store.prune_updates(datetime.now(tz) - KEEP_UPDATES)
    finally:
        store.release_lease(RUN_LEASE, owner)
    log.info("Run finished with %.0fs of budget left", max(budget.left, 0))
    return 0
