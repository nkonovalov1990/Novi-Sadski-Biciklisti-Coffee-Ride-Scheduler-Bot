"""Tiny SQLite state: weekly-post dedup + open polls awaiting close/announcement.

On Railway, mount a Volume at DATA_DIR so this state survives restarts. If the
path is ephemeral the bot still posts; only dedup and poll closing degrade.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from datetime import datetime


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
                    stage     TEXT NOT NULL DEFAULT 'done'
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
                    PRIMARY KEY (chat_id, message_id)
                );
                """
            )
            # add columns older databases predate; each ALTER keeps existing rows
            post_cols = [r[1] for r in c.execute("PRAGMA table_info(posts)")]
            if "stage" not in post_cols:
                # rows written before staging existed were complete posts
                c.execute("ALTER TABLE posts ADD COLUMN stage TEXT NOT NULL DEFAULT 'done'")

            cols = [r[1] for r in c.execute("PRAGMA table_info(polls)")]
            for name, decl in (
                ("cancelled", "INTEGER NOT NULL DEFAULT 0"),
                ("kind", "TEXT NOT NULL DEFAULT 'scheduled'"),
                ("winner", "INTEGER"),
                ("announced", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if name not in cols:
                    c.execute(f"ALTER TABLE polls ADD COLUMN {name} {decl}")
            c.commit()

    # ---- weekly post: claim first, then record progress ----
    # stage: 'claimed' -> 'forecast' (forecast sent) -> 'done' (poll sent too)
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

    # ---- polls ----
    def add_poll(self, chat_id: int, message_id: int, created_at: datetime,
                 kind: str = "scheduled") -> None:
        """kind is 'scheduled' for the weekly poll, 'test' for a manual /poll —
        only a scheduled poll may produce the coffee announcement."""
        with closing(self._conn()) as c:
            c.execute(
                "INSERT OR REPLACE INTO polls "
                "(chat_id, message_id, created_at, closed, cancelled, kind, "
                " winner, announced) VALUES (?, ?, ?, 0, 0, ?, NULL, 0)",
                (chat_id, message_id, created_at.isoformat(), kind),
            )
            c.commit()

    def open_polls(self) -> list[tuple[int, int, datetime, str]]:
        """(chat_id, message_id, created_at, kind) for each unclosed poll, newest
        first — so when a chat has several, the most recent one is preferred."""
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT chat_id, message_id, created_at, kind FROM polls "
                "WHERE closed = 0 ORDER BY created_at DESC"
            ).fetchall()
        return [(cid, mid, datetime.fromisoformat(ts), kind) for cid, mid, ts, kind in rows]

    # announced: 0 = still to send, 1 = sent, 2 = deliberately not announced
    def save_poll_result(self, chat_id: int, message_id: int,
                         winner: int | None, announce: bool) -> None:
        """Close the poll and persist its outcome in one write, so a crash between
        closing and announcing cannot lose the result."""
        with closing(self._conn()) as c:
            c.execute(
                "UPDATE polls SET closed = 1, winner = ?, announced = ? "
                "WHERE chat_id = ? AND message_id = ?",
                (winner, 0 if (announce and winner is not None) else 2,
                 chat_id, message_id),
            )
            c.commit()

    def pending_announcements(self) -> list[tuple[int, int, int, datetime]]:
        """(chat_id, message_id, winner, created_at) for results captured but not
        yet sent — the queue that survives a restart between closing and sending."""
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT chat_id, message_id, winner, created_at FROM polls "
                "WHERE closed = 1 AND cancelled = 0 AND announced = 0 "
                "AND winner IS NOT NULL ORDER BY created_at"
            ).fetchall()
        return [(cid, mid, w, datetime.fromisoformat(ts)) for cid, mid, w, ts in rows]

    def mark_announced(self, chat_id: int, message_id: int) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "UPDATE polls SET announced = 1 WHERE chat_id = ? AND message_id = ?",
                (chat_id, message_id),
            )
            c.commit()

    def latest_poll(self, chat_id: int) -> tuple[int, datetime, int, int] | None:
        """Most recent poll for a chat: (message_id, created_at, closed, cancelled)."""
        with closing(self._conn()) as c:
            row = c.execute(
                "SELECT message_id, created_at, closed, cancelled FROM polls "
                "WHERE chat_id = ? ORDER BY created_at DESC LIMIT 1",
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
