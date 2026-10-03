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
from datetime import datetime
from typing import NamedTuple


class OpenPoll(NamedTuple):
    chat_id: int
    message_id: int
    created_at: datetime
    kind: str                      # 'scheduled' | 'test'
    role: str                      # 'day' | 'place'
    poll_id: str | None            # Telegram's own poll id (keys poll_votes)
    parent_message_id: int | None  # for a 'place' poll: its 'day' poll
    closed: int                    # always 0 from open_polls(); may be 1 elsewhere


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
                CREATE TABLE IF NOT EXISTS poll_options (
                    poll_id       TEXT NOT NULL,
                    persistent_id TEXT NOT NULL,
                    text          TEXT NOT NULL,
                    position      INTEGER NOT NULL,
                    PRIMARY KEY (poll_id, persistent_id)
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
            ):
                if name not in cols:
                    c.execute(f"ALTER TABLE polls ADD COLUMN {name} {decl}")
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
                 role: str = "day", parent_message_id: int | None = None) -> None:
        """kind is 'scheduled' for the weekly post, 'test' for a manual /poll —
        only a scheduled poll may produce the coffee announcement. role is 'day'
        or 'place'; a place poll points at its day poll via parent_message_id."""
        with closing(self._conn()) as c:
            c.execute(
                "INSERT OR REPLACE INTO polls "
                "(chat_id, message_id, created_at, closed, cancelled, kind, "
                " winner, announced, role, poll_id, parent_message_id, place_text) "
                "VALUES (?, ?, ?, 0, 0, ?, NULL, 0, ?, ?, ?, NULL)",
                (chat_id, message_id, created_at.isoformat(), kind, role,
                 poll_id, parent_message_id),
            )
            c.commit()

    _POLL_COLS = ("chat_id, message_id, created_at, kind, role, poll_id, "
                  "parent_message_id, closed")

    @staticmethod
    def _as_poll(row) -> OpenPoll:
        cid, mid, ts, kind, role, poll_id, parent, closed = row
        return OpenPoll(cid, mid, datetime.fromisoformat(ts), kind, role, poll_id,
                        parent, closed)

    def open_polls(self) -> list[OpenPoll]:
        """Every unclosed poll, newest first — so when a chat has several, the
        most recent one is preferred."""
        with closing(self._conn()) as c:
            rows = c.execute(
                f"SELECT {self._POLL_COLS} FROM polls "
                "WHERE closed = 0 ORDER BY created_at DESC"
            ).fetchall()
        return [self._as_poll(r) for r in rows]

    def child_place_poll(self, chat_id: int, day_message_id: int) -> OpenPoll | None:
        """The 'place' poll that was posted together with this day poll, open or
        not — the announcement needs its votes even once it has been closed."""
        with closing(self._conn()) as c:
            row = c.execute(
                f"SELECT {self._POLL_COLS} FROM polls "
                "WHERE chat_id = ? AND parent_message_id = ? AND role = 'place' "
                "ORDER BY created_at DESC LIMIT 1",
                (chat_id, day_message_id),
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
                "AND winner IS NOT NULL ORDER BY created_at"
            ).fetchall()
        return [PendingAnnouncement(cid, mid, w, pt, datetime.fromisoformat(ts))
                for cid, mid, w, pt, ts in rows]

    def mark_announced(self, chat_id: int, message_id: int) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "UPDATE polls SET announced = 1 WHERE chat_id = ? AND message_id = ?",
                (chat_id, message_id),
            )
            c.commit()

    def latest_poll(self, chat_id: int) -> tuple[int, datetime, int, int] | None:
        """Most recent *day* poll for a chat: (message_id, created_at, closed,
        cancelled). Place polls are never the handle for cancelling a week."""
        with closing(self._conn()) as c:
            row = c.execute(
                "SELECT message_id, created_at, closed, cancelled FROM polls "
                "WHERE chat_id = ? AND role = 'day' ORDER BY created_at DESC LIMIT 1",
                (chat_id,),
            ).fetchone()
        if not row:
            return None
        mid, ts, closed, cancelled = row
        return mid, datetime.fromisoformat(ts), closed, cancelled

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

    def drop_poll_data(self, poll_id: str) -> None:
        """Forget a finished poll's ballots and option texts — they have served
        their purpose and would otherwise grow for the life of the volume."""
        with closing(self._conn()) as c:
            c.execute("DELETE FROM poll_votes WHERE poll_id = ?", (poll_id,))
            c.execute("DELETE FROM poll_options WHERE poll_id = ?", (poll_id,))
            c.commit()
