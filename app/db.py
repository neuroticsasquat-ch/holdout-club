"""SQLite storage."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    pw_hash TEXT NOT NULL,
    email_verified_at REAL,
    created_at REAL NOT NULL
);
-- One-time links sent by email: confirming an address, or resetting a password.
CREATE TABLE IF NOT EXISTS email_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL CHECK (purpose IN ('verify', 'reset')),
    next_path TEXT,
    expires_at REAL NOT NULL,
    used_at REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS groups (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    invite_code TEXT NOT NULL UNIQUE,
    version INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS memberships (
    group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('owner', 'member')),
    joined_at REAL NOT NULL,
    PRIMARY KEY (group_id, user_id)
);
-- Players without accounts (kids, grandparents). They play every challenge their group shows.
CREATE TABLE IF NOT EXISTS kids (
    id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    created_at REAL NOT NULL
);
-- A challenge. Built-in ones (the Christmas four) have a builtin_key and no owner.
-- Yearly challenges use the anchor and offset rules (see dates.py); one-off ones use
-- start_date and end_date.
CREATE TABLE IF NOT EXISTS challenges (
    id TEXT PRIMARY KEY,
    owner_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    builtin_key TEXT UNIQUE,
    name TEXT NOT NULL,
    thing TEXT NOT NULL DEFAULT '',
    recurring INTEGER NOT NULL,
    start_anchor TEXT,
    start_offset INTEGER NOT NULL DEFAULT 0,
    end_anchor TEXT,
    end_offset INTEGER NOT NULL DEFAULT 0,
    start_date TEXT,
    end_date TEXT,
    first_year INTEGER NOT NULL,
    created_at REAL NOT NULL
);
-- Who is playing which challenge. Yearly ones carry on every year until they leave.
CREATE TABLE IF NOT EXISTS plays (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    challenge_id TEXT NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
    joined_at REAL NOT NULL,
    PRIMARY KEY (user_id, challenge_id)
);
-- One result per player, per challenge, per season. subject is "u:<user id>" or "k:<kid id>".
CREATE TABLE IF NOT EXISTS results (
    challenge_id TEXT NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
    year INTEGER NOT NULL,
    subject TEXT NOT NULL,
    date TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    marked_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    PRIMARY KEY (challenge_id, year, subject)
);
-- Which challenges a group shows on its board.
CREATE TABLE IF NOT EXISTS group_challenges (
    group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    challenge_id TEXT NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
    added_at REAL NOT NULL,
    PRIMARY KEY (group_id, challenge_id)
);
-- "Don't show me here": a member who plays a challenge but sits it out on one group's board.
CREATE TABLE IF NOT EXISTS group_hidden (
    group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    challenge_id TEXT NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, user_id, challenge_id)
);
-- Start and end notifications already sent.
CREATE TABLE IF NOT EXISTS challenge_notified (
    challenge_id TEXT NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
    year INTEGER NOT NULL,
    kind TEXT NOT NULL,
    PRIMARY KEY (challenge_id, year, kind)
);
-- A browser or phone that turned notifications on.
CREATE TABLE IF NOT EXISTS push_subscriptions (
    endpoint TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS memberships_user ON memberships(user_id);
CREATE INDEX IF NOT EXISTS kids_group ON kids(group_id);
CREATE INDEX IF NOT EXISTS plays_challenge ON plays(challenge_id);
CREATE INDEX IF NOT EXISTS group_challenges_challenge ON group_challenges(challenge_id);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS push_user ON push_subscriptions(user_id);
CREATE INDEX IF NOT EXISTS email_tokens_user ON email_tokens(user_id, purpose);
"""


def db_path() -> Path:
    return Path(os.environ.get("DATA_DIR", "./data")) / "holdout-club.db"


def init_db() -> None:
    db_path().parent.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.executescript(SCHEMA)
        _migrate(db)


def _migrate(db: sqlite3.Connection) -> None:
    """Small additive migrations for databases created by earlier versions."""
    cols = {r["name"] for r in db.execute("PRAGMA table_info(users)")}
    if "email_verified_at" not in cols:
        db.execute("ALTER TABLE users ADD COLUMN email_verified_at REAL")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
