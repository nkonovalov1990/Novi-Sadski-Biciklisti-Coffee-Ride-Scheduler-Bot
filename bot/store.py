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
                    posted_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS polls (
                    chat_id    INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    closed     INTEGER NOT NULL DEFAULT 0,
                    cancelled  INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (chat_id, message_id)
                );
                """
            )
            # migrate older DBs that predate the 'cancelled' column
            cols = [r[1] for r in c.execute("PRAGMA table_info(polls)")]
            if "cancelled" not in cols:
                c.execute("ALTER TABLE polls ADD COLUMN cancelled INTEGER NOT NULL DEFAULT 0")
            c.commit()

    # ---- weekly post dedup ----
    def has_post(self, week_key: str) -> bool:
        with closing(self._conn()) as c:
            row = c.execute(
                "SELECT 1 FROM posts WHERE week_key = ?", (week_key,)
            ).fetchone()
            return row is not None

    def mark_post(self, week_key: str, when: datetime) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "INSERT OR REPLACE INTO posts (week_key, posted_at) VALUES (?, ?)",
                (week_key, when.isoformat()),
            )
            c.commit()

    # ---- polls ----
    def add_poll(self, chat_id: int, message_id: int, created_at: datetime) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "INSERT OR REPLACE INTO polls (chat_id, message_id, created_at, closed) "
                "VALUES (?, ?, ?, 0)",
                (chat_id, message_id, created_at.isoformat()),
            )
            c.commit()

    def open_polls(self) -> list[tuple[int, int, datetime]]:
        """Returns (chat_id, message_id, created_at) for each unclosed poll,
        newest first — so when a chat somehow has several open polls, the most
        recent one is the one that gets to announce a winner."""
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT chat_id, message_id, created_at FROM polls "
                "WHERE closed = 0 ORDER BY created_at DESC"
            ).fetchall()
        return [(cid, mid, datetime.fromisoformat(ts)) for cid, mid, ts in rows]

    def mark_poll_closed(self, chat_id: int, message_id: int) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "UPDATE polls SET closed = 1 WHERE chat_id = ? AND message_id = ?",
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
                "UPDATE polls SET closed = 1, cancelled = 1 "
                "WHERE chat_id = ? AND message_id = ?",
                (chat_id, message_id),
            )
            c.commit()
