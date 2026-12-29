"""Tiny SQLite state: weekly-post dedup, open polls awaiting close/announcement,
and the per-voter answers needed to cross-reference the two weekly polls.

On Railway, mount a Volume at DATA_DIR so this state survives restarts. If the
path is ephemeral the bot still posts; dedup, poll closing and — now — the whole
record of who voted for what degrade with it.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from typing import NamedTuple


class OpenPoll(NamedTuple):
    chat_id: int
    message_id: int
    created_at: datetime
    kind: str                      # 'scheduled' | 'test'
    role: str                      # 'day' | 'place' | 'anti_day' | 'anti_place'
    poll_id: str | None            # Telegram's own poll id (keys poll_votes)
    parent_message_id: int | None  # for a place poll: the poll it belongs to
    closed: int                    # always 0 from open_polls(); may be 1 elsewhere
    target_date: date | None       # the day being planned, once it is known
    cancelled: int


class PendingAnnouncement(NamedTuple):
    chat_id: int
    message_id: int
    winner: int                 # weekday 0..6
    place_text: str | None      # extra lines rendered at capture time, or None
    created_at: datetime


class Store:
    def __init__(self, data_dir: str):
        os.makedirs(data_dir, exist_ok=True)
        self.path = os.path.join(data_dir, "state.db")
        self._init()

    def _conn(self):
        return sqlite3.connect(self.path)

    def _init(self):
        with closing(self._conn()) as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS posts (
                    week_key  TEXT PRIMARY KEY,
                    posted_at TEXT NOT NULL,
                    stage     TEXT NOT NULL DEFAULT 'done',
                    -- where the day poll landed, so a post interrupted between
                    -- its two polls can attach the place poll to the right parent
                    chat_id         INTEGER,
                    day_message_id  INTEGER
                );
                CREATE TABLE IF NOT EXISTS polls (
                    chat_id    INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    closed     INTEGER NOT NULL DEFAULT 0,
                    cancelled  INTEGER NOT NULL DEFAULT 0,
                    kind       TEXT NOT NULL DEFAULT 'scheduled',
                    winner     INTEGER,
                    announced  INTEGER NOT NULL DEFAULT 0,
                    role       TEXT NOT NULL DEFAULT 'day',
                    poll_id    TEXT,
                    parent_message_id INTEGER,
                    place_text TEXT,
                    target_date TEXT,
                    result_message_id INTEGER,
                    result_pinned INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (chat_id, message_id)
                );
                -- One row per voter per poll, overwritten as they change their
                -- mind. Options are stored as PERSISTENT ids: the 0-based
                -- option_ids shift whenever somebody adds an answer.
                CREATE TABLE IF NOT EXISTS poll_votes (
                    poll_id    TEXT NOT NULL,
                    voter      TEXT NOT NULL,
                    options    TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (poll_id, voter)
                );
                -- What each persistent id means. Seeded from the sendPoll reply
                -- and refreshed from 'poll' updates, because voters may add
                -- options whose text the bot could not know in advance.
                -- Unpins Telegram refused for a transient reason. An unpin
                -- that is simply dropped leaves a message pinned forever, and
                -- nothing else in the schema would ever point at it again.
                CREATE TABLE IF NOT EXISTS pending_unpins (
                    chat_id    INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    PRIMARY KEY (chat_id, message_id)
                );
                CREATE TABLE IF NOT EXISTS poll_options (
                    poll_id       TEXT NOT NULL,
                    persistent_id TEXT NOT NULL,
                    text          TEXT NOT NULL,
                    position      INTEGER NOT NULL,
                    voter_count   INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (poll_id, persistent_id)
                );
                -- The last counts Telegram reported for a poll, and whether it
                -- said the poll was closed. This is what makes a lost stopPoll
                -- reply recoverable: the retry answers "already closed" and
                -- returns nothing, but a 'poll' update told us the totals.
                CREATE TABLE IF NOT EXISTS poll_state (
                    poll_id    TEXT PRIMARY KEY,
                    is_closed  INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                -- Named integers that must survive the process. Today only the
                -- getUpdates read position lives here.
                CREATE TABLE IF NOT EXISTS cursors (
                    name  TEXT PRIMARY KEY,
                    value INTEGER NOT NULL
                );
                -- Every update fetched from Telegram, stored BEFORE it is acted
                -- on and before the offset that confirms it is advanced. state:
                -- 'new' -> 'started' -> 'done'. A command left in 'started' was
                -- interrupted mid-flight and is never retried: it may already
                -- have posted to the chat.
                CREATE TABLE IF NOT EXISTS update_log (
                    update_id   INTEGER PRIMARY KEY,
                    kind        TEXT NOT NULL,
                    payload     TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    state       TEXT NOT NULL DEFAULT 'new'
                );
                -- Cooperative leases. Only meaningful for processes sharing this
                -- very database file: two containers with separate volumes do not
                -- coordinate, and nothing here can make them.
                CREATE TABLE IF NOT EXISTS leases (
                    name       TEXT PRIMARY KEY,
                    owner      TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                """
            )
            # add columns older databases predate; each ALTER keeps existing rows
            post_cols = [r[1] for r in c.execute("PRAGMA table_info(posts)")]
            if "stage" not in post_cols:
                # rows written before staging existed were complete posts
                c.execute("ALTER TABLE posts ADD COLUMN stage TEXT NOT NULL DEFAULT 'done'")
            for name in ("chat_id", "day_message_id"):
                if name not in post_cols:
                    c.execute(f"ALTER TABLE posts ADD COLUMN {name} INTEGER")

            cols = [r[1] for r in c.execute("PRAGMA table_info(polls)")]
            for name, decl in (
                ("cancelled", "INTEGER NOT NULL DEFAULT 0"),
                ("kind", "TEXT NOT NULL DEFAULT 'scheduled'"),
                ("winner", "INTEGER"),
                ("announced", "INTEGER NOT NULL DEFAULT 0"),
                # pre-existing polls are all day polls with no place poll attached
                ("role", "TEXT NOT NULL DEFAULT 'day'"),
                ("poll_id", "TEXT"),
                ("parent_message_id", "INTEGER"),
                ("place_text", "TEXT"),
                ("target_date", "TEXT"),
                ("result_message_id", "INTEGER"),
                ("result_pinned", "INTEGER NOT NULL DEFAULT 0"),
                # a close Telegram owes us: set when stopPoll fails for a
                # transient reason, cleared once the poll is really closed
                ("needs_close", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if name not in cols:
                    c.execute(f"ALTER TABLE polls ADD COLUMN {name} {decl}")

            opt_cols = [r[1] for r in c.execute("PRAGMA table_info(poll_options)")]
            if "voter_count" not in opt_cols:
                c.execute("ALTER TABLE poll_options ADD COLUMN voter_count "
                          "INTEGER NOT NULL DEFAULT 0")
            c.commit()

    # ---- weekly post: claim first, then record progress ----
    # stage: 'claimed' -> 'forecast' -> 'day' (day poll sent) -> 'done'
    def claim_post(self, week_key: str, when: datetime) -> bool:
        """Take ownership of this week's post. Atomic: the primary key means only
        one caller can insert the row, so two workers cannot both start posting."""
        with closing(self._conn()) as c:
            cur = c.execute(
                "INSERT INTO posts (week_key, posted_at, stage) VALUES (?, ?, 'claimed') "
                "ON CONFLICT(week_key) DO NOTHING",
                (week_key, when.isoformat()),
            )
            c.commit()
            return cur.rowcount == 1

    def post_stage(self, week_key: str) -> str | None:
        """How far this week's post got, or None if it was never started."""
        with closing(self._conn()) as c:
            row = c.execute(
                "SELECT stage FROM posts WHERE week_key = ?", (week_key,)
            ).fetchone()
            return row[0] if row else None

    def set_post_stage(self, week_key: str, stage: str) -> None:
        with closing(self._conn()) as c:
            c.execute("UPDATE posts SET stage = ? WHERE week_key = ?", (stage, week_key))
            c.commit()

    def set_post_day_poll(self, week_key: str, chat_id: int, message_id: int) -> None:
        """Remember which poll the week's place poll must be attached to."""
        with closing(self._conn()) as c:
            c.execute(
                "UPDATE posts SET chat_id = ?, day_message_id = ? WHERE week_key = ?",
                (chat_id, message_id, week_key),
            )
            c.commit()

    def post_day_poll(self, week_key: str) -> tuple[int, int] | None:
        with closing(self._conn()) as c:
            row = c.execute(
                "SELECT chat_id, day_message_id FROM posts WHERE week_key = ?",
                (week_key,),
            ).fetchone()
        if not row or row[0] is None or row[1] is None:
            return None
        return int(row[0]), int(row[1])

    # ---- polls ----
    def add_poll(self, chat_id: int, message_id: int, created_at: datetime,
                 kind: str = "scheduled", poll_id: str | None = None,
                 role: str = "day", parent_message_id: int | None = None,
                 target_date: date | None = None) -> None:
        """kind is 'scheduled' for the weekly post, 'test' for a manual /poll —
        only a scheduled poll may produce the coffee announcement. role is 'day'
        or 'place' for the weekly pair and 'anti_day'/'anti_place' for an
        antikafa one, which the coffee pipeline ignores entirely; a place poll
        points at its own day poll via parent_message_id. target_date is the
        evening an antikafa set is planning, and bounds how long it stays open."""
        with closing(self._conn()) as c:
            c.execute(
                "INSERT OR REPLACE INTO polls "
                "(chat_id, message_id, created_at, closed, cancelled, kind, "
                " winner, announced, role, poll_id, parent_message_id, place_text, "
                " target_date) VALUES (?, ?, ?, 0, 0, ?, NULL, 0, ?, ?, ?, NULL, ?)",
                (chat_id, message_id, created_at.isoformat(), kind, role,
                 poll_id, parent_message_id,
                 target_date.isoformat() if target_date else None),
            )
            c.commit()

    _POLL_COLS = ("chat_id, message_id, created_at, kind, role, poll_id, "
                  "parent_message_id, closed, target_date, cancelled")

    @staticmethod
    def _as_poll(row) -> OpenPoll:
        cid, mid, ts, kind, role, poll_id, parent, closed, target, cancelled = row
        return OpenPoll(cid, mid, datetime.fromisoformat(ts), kind, role, poll_id,
                        parent, closed,
                        date.fromisoformat(target) if target else None, cancelled)

    def open_antikafa_days(self, chat_id: int) -> list[OpenPoll]:
        """Open antikafa 'are we on?' polls in one chat, the nearest evening
        first — that is the one a result command means."""
        with closing(self._conn()) as c:
            rows = c.execute(
                f"SELECT {self._POLL_COLS} FROM polls "
                "WHERE closed = 0 AND role = 'anti_day' AND chat_id = ? "
                "ORDER BY target_date IS NULL, target_date, created_at",
                (chat_id,),
            ).fetchall()
        return [self._as_poll(r) for r in rows]

    def open_polls(self) -> list[OpenPoll]:
        """Every unclosed poll, newest first — so when a chat has several, the
        most recent one is preferred."""
        with closing(self._conn()) as c:
            rows = c.execute(
                f"SELECT {self._POLL_COLS} FROM polls "
                "WHERE closed = 0 ORDER BY created_at DESC"
            ).fetchall()
        return [self._as_poll(r) for r in rows]

    def child_place_poll(self, chat_id: int, day_message_id: int,
                         role: str = "place") -> OpenPoll | None:
        """The location poll posted together with this day poll, open or not —
        the announcement needs its votes even once it has been closed."""
        with closing(self._conn()) as c:
            row = c.execute(
                f"SELECT {self._POLL_COLS} FROM polls "
                "WHERE chat_id = ? AND parent_message_id = ? AND role = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (chat_id, day_message_id, role),
            ).fetchone()
        return self._as_poll(row) if row else None

    # announced: 0 = still to send, 1 = sent, 2 = deliberately not announced
    def save_poll_result(self, chat_id: int, message_id: int, winner: int | None,
                         announce: bool, place_text: str | None = None) -> None:
        """Close the poll and persist its outcome in one write, so a crash between
        closing and announcing cannot lose the result.

        `place_text` holds the already-rendered extra lines about the location —
        rendered now, while the counts are in hand, so a retried announcement can
        never disagree with the one that failed. None means "say nothing about
        the place at all" (no place poll was part of this post)."""
        with closing(self._conn()) as c:
            c.execute(
                "UPDATE polls SET closed = 1, winner = ?, announced = ?, place_text = ? "
                "WHERE chat_id = ? AND message_id = ?",
                (winner, 0 if (announce and winner is not None) else 2,
                 place_text, chat_id, message_id),
            )
            c.commit()

    def close_poll_silently(self, chat_id: int, message_id: int) -> None:
        """Mark a poll closed with nothing to announce — a place poll (its result
        rides along with the day poll) or a stray that only timed out."""
        with closing(self._conn()) as c:
            c.execute(
                "UPDATE polls SET closed = 1, announced = 2 "
                "WHERE chat_id = ? AND message_id = ?",
                (chat_id, message_id),
            )
            c.commit()

    def pending_announcements(self) -> list[PendingAnnouncement]:
        """Results captured but not yet sent — the queue that survives a restart
        between closing a poll and announcing its outcome."""
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT chat_id, message_id, winner, place_text, created_at FROM polls "
                "WHERE closed = 1 AND cancelled = 0 AND announced = 0 "
                "AND winner IS NOT NULL AND role = 'day' ORDER BY created_at"
            ).fetchall()
        return [PendingAnnouncement(cid, mid, w, pt, datetime.fromisoformat(ts))
                for cid, mid, w, pt, ts in rows]

    def expired_antikafa(self, today: date) -> list[OpenPoll]:
        """Open antikafa polls whose evening is already in the past, in every
        chat — they were never resolved by command and should be retired."""
        with closing(self._conn()) as c:
            rows = c.execute(
                f"SELECT {self._POLL_COLS} FROM polls "
                "WHERE closed = 0 AND role = 'anti_day' "
                "AND target_date IS NOT NULL AND target_date < ? "
                "ORDER BY target_date",
                (today.isoformat(),),
            ).fetchall()
        return [self._as_poll(r) for r in rows]

    def unannounced_antikafa(self, chat_id: int) -> tuple[int, str, date, str | None] | None:
        """(message_id, text, evening, poll_id) of a result captured but whose
        message never got through — so a repeated command can finish the job
        instead of losing the outcome along with the ballots."""
        with closing(self._conn()) as c:
            row = c.execute(
                "SELECT message_id, place_text, target_date, poll_id FROM polls "
                "WHERE chat_id = ? AND role = 'anti_day' AND closed = 1 "
                "AND cancelled = 0 AND announced = 0 AND place_text IS NOT NULL "
                "ORDER BY created_at DESC LIMIT 1",
                (chat_id,),
            ).fetchone()
        if not row:
            return None
        return (row[0], row[1],
                date.fromisoformat(row[2]) if row[2] else date.today(), row[3])

    def set_result_pin(self, chat_id: int, message_id: int,
                       result_message_id: int, until: date) -> None:
        """Remember the announcement message we pinned, and the day it stops
        being relevant — it is unpinned once that day is over."""
        with closing(self._conn()) as c:
            c.execute(
                "UPDATE polls SET result_message_id = ?, result_pinned = 1, "
                "target_date = ? WHERE chat_id = ? AND message_id = ?",
                (result_message_id, until.isoformat(), chat_id, message_id),
            )
            c.commit()

    def expired_result_pins(self, today: date) -> list[tuple[int, int, int]]:
        """(chat_id, result_message_id, poll_message_id) for pinned results whose
        day has passed."""
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT chat_id, result_message_id, message_id FROM polls "
                "WHERE result_pinned = 1 AND result_message_id IS NOT NULL "
                "AND target_date IS NOT NULL AND target_date < ? "
                "ORDER BY target_date",
                (today.isoformat(),),
            ).fetchall()
        return [(int(c_), int(r), int(m)) for c_, r, m in rows]

    def announced_coffees(self) -> list[tuple[int, date, str | None, datetime]]:
        """(message_id, day, place_text, created_at) of every weekly coffee whose
        result reached the chat and was not cancelled, oldest first."""
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT message_id, target_date, place_text, created_at FROM polls "
                "WHERE role = 'day' AND kind = 'scheduled' AND cancelled = 0 "
                "AND result_message_id IS NOT NULL AND target_date IS NOT NULL "
                "ORDER BY target_date, message_id").fetchall()
        return [(int(m), date.fromisoformat(t), pt, datetime.fromisoformat(ts))
                for m, t, pt, ts in rows]

    def queue_unpin(self, chat_id: int, message_id: int) -> None:
        with closing(self._conn()) as c:
            c.execute("INSERT OR REPLACE INTO pending_unpins (chat_id, message_id) "
                      "VALUES (?, ?)", (chat_id, message_id))
            c.commit()

    def clear_unpin(self, chat_id: int, message_id: int) -> None:
        with closing(self._conn()) as c:
            c.execute("DELETE FROM pending_unpins WHERE chat_id = ? AND message_id = ?",
                      (chat_id, message_id))
            c.commit()

    def pending_unpins(self) -> list[tuple[int, int]]:
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT chat_id, message_id FROM pending_unpins").fetchall()
        return [(int(c_), int(m)) for c_, m in rows]

    def result_pin(self, chat_id: int, message_id: int) -> int | None:
        """The pinned announcement message of this poll, if there is one."""
        with closing(self._conn()) as c:
            row = c.execute(
                "SELECT result_message_id FROM polls WHERE chat_id = ? "
                "AND message_id = ? AND result_pinned = 1",
                (chat_id, message_id),
            ).fetchone()
        return int(row[0]) if row and row[0] is not None else None

    def clear_result_pin(self, chat_id: int, message_id: int) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "UPDATE polls SET result_pinned = 0 "
                "WHERE chat_id = ? AND message_id = ?",
                (chat_id, message_id),
            )
            c.commit()

    def mark_announced(self, chat_id: int, message_id: int) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "UPDATE polls SET announced = 1 WHERE chat_id = ? AND message_id = ?",
                (chat_id, message_id),
            )
            c.commit()

    def mark_poll_cancelled(self, chat_id: int, message_id: int) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "UPDATE polls SET closed = 1, cancelled = 1, announced = 2 "
                "WHERE chat_id = ? AND message_id = ?",
                (chat_id, message_id),
            )
            c.commit()

    # ---- per-voter answers (from poll_answer updates) ----
    def record_vote(self, poll_id: str, voter: str, options: list[str],
                    when: datetime) -> None:
        """Remember this voter's current selection. An empty selection is a
        retraction, so the row goes away rather than lingering as a ghost vote."""
        if not options:
            self.retract_vote(poll_id, voter)
            return
        with closing(self._conn()) as c:
            c.execute(
                "INSERT OR REPLACE INTO poll_votes (poll_id, voter, options, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (poll_id, voter, json.dumps(options), when.isoformat()),
            )
            c.commit()

    def retract_vote(self, poll_id: str, voter: str) -> None:
        with closing(self._conn()) as c:
            c.execute("DELETE FROM poll_votes WHERE poll_id = ? AND voter = ?",
                      (poll_id, voter))
            c.commit()

    def votes_for(self, poll_id: str) -> dict[str, list[str]]:
        """voter -> the persistent ids of the options they currently hold."""
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT voter, options FROM poll_votes WHERE poll_id = ?", (poll_id,)
            ).fetchall()
        out: dict[str, list[str]] = {}
        for voter, raw in rows:
            try:
                out[voter] = list(json.loads(raw))
            except (ValueError, TypeError):
                continue  # a corrupt row must not sink the whole tally
        return out

    # ---- option texts (from the sendPoll reply and later 'poll' updates) ----
    def save_poll_options(self, poll_id: str, options: list[tuple[str, str]]) -> None:
        """Record persistent id -> text, in the poll's own order. Called again on
        every 'poll' update, so options added by voters are picked up."""
        with closing(self._conn()) as c:
            c.executemany(
                "INSERT OR REPLACE INTO poll_options "
                "(poll_id, persistent_id, text, position) VALUES (?, ?, ?, ?)",
                [(poll_id, pid, text, i) for i, (pid, text) in enumerate(options)],
            )
            c.commit()

    def poll_options(self, poll_id: str) -> list[tuple[str, str]]:
        """(persistent_id, text) in the order the options appear in the poll —
        which is also the tie-break order when two places draw."""
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT persistent_id, text FROM poll_options WHERE poll_id = ? "
                "ORDER BY position",
                (poll_id,),
            ).fetchall()
        return [(pid, text) for pid, text in rows]

    def save_poll_counts(self, poll_id: str, options: list[tuple[str, str, int]],
                         is_closed: bool, now: datetime) -> None:
        """Record the counts Telegram reported, alongside the option texts.

        Called for every 'poll' update and for every successful stopPoll reply,
        so the totals are on disk before anything is computed from them.
        """
        with closing(self._conn()) as c:
            c.executemany(
                "INSERT INTO poll_options "
                "(poll_id, persistent_id, text, position, voter_count) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(poll_id, persistent_id) DO UPDATE SET "
                "text = excluded.text, position = excluded.position, "
                "voter_count = excluded.voter_count",
                [(poll_id, pid, text, i, count)
                 for i, (pid, text, count) in enumerate(options)],
            )
            # is_closed only ever goes from 0 to 1: a later update that omits it
            # must not un-close a poll we already saw closed
            c.execute(
                "INSERT INTO poll_state (poll_id, is_closed, updated_at) "
                "VALUES (?, ?, ?) ON CONFLICT(poll_id) DO UPDATE SET "
                "is_closed = MAX(poll_state.is_closed, excluded.is_closed), "
                "updated_at = excluded.updated_at",
                (poll_id, 1 if is_closed else 0, now.isoformat()),
            )
            c.commit()

    def poll_counts(self, poll_id: str) -> list[tuple[str, str, int]]:
        """(persistent_id, text, voter_count) in the poll's own order."""
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT persistent_id, text, voter_count FROM poll_options "
                "WHERE poll_id = ? ORDER BY position", (poll_id,)
            ).fetchall()
        return [(pid, text, int(n)) for pid, text, n in rows]

    def poll_is_closed(self, poll_id: str) -> bool:
        with closing(self._conn()) as c:
            row = c.execute("SELECT is_closed FROM poll_state WHERE poll_id = ?",
                            (poll_id,)).fetchone()
        return bool(row and row[0])

    # ---- small persistent integers ----
    def get_cursor(self, name: str) -> int | None:
        with closing(self._conn()) as c:
            row = c.execute("SELECT value FROM cursors WHERE name = ?",
                            (name,)).fetchone()
        return int(row[0]) if row else None

    def set_cursor(self, name: str, value: int) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "INSERT INTO cursors (name, value) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                (name, value),
            )
            c.commit()

    # ---- the getUpdates queue ----
    def update_cursor(self) -> int | None:
        return self.get_cursor("updates")

    def record_updates(self, updates: list[tuple[int, str, str]],
                       now: datetime) -> int:
        """Persist a batch and advance the read cursor in ONE transaction.

        Nothing is confirmed back to Telegram until the cursor moves, and the
        cursor only moves with the rows. A crash before the commit means
        Telegram redelivers; a crash after it means the rows are already here.
        Re-delivery is harmless because update_id is the primary key.
        """
        if not updates:
            return 0
        highest = max(u[0] for u in updates)
        with closing(self._conn()) as c:
            c.execute("BEGIN IMMEDIATE")
            c.executemany(
                "INSERT OR IGNORE INTO update_log "
                "(update_id, kind, payload, received_at, state) "
                "VALUES (?, ?, ?, ?, 'new')",
                [(uid, kind, payload, now.isoformat())
                 for uid, kind, payload in updates],
            )
            c.execute(
                "INSERT INTO cursors (name, value) VALUES ('updates', ?) "
                "ON CONFLICT(name) DO UPDATE SET value = MAX(cursors.value, "
                "excluded.value)",
                (highest,),
            )
            c.commit()
        return len(updates)

    def pending_updates(self, limit: int = 500) -> list[tuple[int, str, str]]:
        """(update_id, kind, payload) still to be applied, oldest first."""
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT update_id, kind, payload FROM update_log "
                "WHERE state = 'new' ORDER BY update_id LIMIT ?", (limit,)
            ).fetchall()
        return [(int(u), k, p) for u, k, p in rows]

    def set_update_state(self, update_id: int, state: str) -> None:
        with closing(self._conn()) as c:
            c.execute("UPDATE update_log SET state = ? WHERE update_id = ?",
                      (state, update_id))
            c.commit()

    def interrupted_updates(self) -> list[int]:
        """Updates whose handler started and never finished."""
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT update_id FROM update_log WHERE state = 'started' "
                "ORDER BY update_id").fetchall()
        return [int(r[0]) for r in rows]

    def prune_updates(self, before: datetime) -> int:
        with closing(self._conn()) as c:
            cur = c.execute(
                "DELETE FROM update_log WHERE state <> 'new' AND received_at < ?",
                (before.isoformat(),))
            c.commit()
            return cur.rowcount

    # ---- cooperative leases ----
    def acquire_lease(self, name: str, owner: str, now: datetime,
                      ttl_seconds: int) -> bool:
        """Take or extend a lease. Succeeds when it is free, already ours, or
        expired — an expired lease is the only evidence available that the
        previous owner is gone, so the ttl must outlast a normal run."""
        until = (now + timedelta(seconds=ttl_seconds)).isoformat()
        with closing(self._conn()) as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT owner, expires_at FROM leases WHERE name = ?",
                            (name,)).fetchone()
            if row is not None and row[0] != owner and row[1] > now.isoformat():
                c.rollback()
                return False
            c.execute(
                "INSERT INTO leases (name, owner, expires_at) VALUES (?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET owner = excluded.owner, "
                "expires_at = excluded.expires_at",
                (name, owner, until),
            )
            c.commit()
        return True

    def release_lease(self, name: str, owner: str) -> None:
        with closing(self._conn()) as c:
            c.execute("DELETE FROM leases WHERE name = ? AND owner = ?",
                      (name, owner))
            c.commit()

    def lease_holder(self, name: str) -> tuple[str, datetime] | None:
        with closing(self._conn()) as c:
            row = c.execute("SELECT owner, expires_at FROM leases WHERE name = ?",
                            (name,)).fetchone()
        return (row[0], datetime.fromisoformat(row[1])) if row else None

    # ---- cancelling a whole week ----
    def coffee_polls_of_week(self, chat_id: int, week_key: str) -> list[OpenPoll]:
        """Every coffee poll of one ISO week in one chat, open or closed, test or
        scheduled, day or place. Cancelling has to reach all of them: a newer
        test poll must not hide an older one whose result is still queued."""
        with closing(self._conn()) as c:
            rows = c.execute(
                f"SELECT {self._POLL_COLS} FROM polls "
                "WHERE chat_id = ? AND role IN ('day', 'place') "
                "ORDER BY created_at DESC", (chat_id,)
            ).fetchall()
        return [p for p in (self._as_poll(r) for r in rows)
                if p.created_at.strftime("%G-W%V") == week_key]

    def mark_needs_close(self, chat_id: int, message_id: int) -> None:
        with closing(self._conn()) as c:
            c.execute("UPDATE polls SET needs_close = 1 "
                      "WHERE chat_id = ? AND message_id = ?", (chat_id, message_id))
            c.commit()

    def clear_needs_close(self, chat_id: int, message_id: int) -> None:
        with closing(self._conn()) as c:
            c.execute("UPDATE polls SET needs_close = 0 "
                      "WHERE chat_id = ? AND message_id = ?", (chat_id, message_id))
            c.commit()

    def polls_needing_close(self) -> list[OpenPoll]:
        with closing(self._conn()) as c:
            rows = c.execute(
                f"SELECT {self._POLL_COLS} FROM polls WHERE needs_close = 1 "
                "ORDER BY created_at").fetchall()
        return [self._as_poll(r) for r in rows]

    def drop_poll_data(self, poll_id: str) -> None:
        """Forget a finished poll's ballots and option texts — they have served
        their purpose and would otherwise grow for the life of the volume."""
        with closing(self._conn()) as c:
            c.execute("DELETE FROM poll_votes WHERE poll_id = ?", (poll_id,))
            c.execute("DELETE FROM poll_options WHERE poll_id = ?", (poll_id,))
            c.execute("DELETE FROM poll_state WHERE poll_id = ?", (poll_id,))
            c.commit()
