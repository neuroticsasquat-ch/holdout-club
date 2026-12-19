"""SQLite storage."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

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
-- Players. A player can be linked to an account, or be someone without one (a kid, a grandparent).
CREATE TABLE IF NOT EXISTS people (
    id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS challenges (
    id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    thing TEXT NOT NULL DEFAULT '',
    start TEXT NOT NULL,
    "end" TEXT NOT NULL,
    season TEXT NOT NULL,
    start_notified INTEGER NOT NULL DEFAULT 0,
    end_notified INTEGER NOT NULL DEFAULT 0
);
-- Yearly challenges (see yearly.py): who removed which, results by person and year, and which
-- start and end notifications have gone out.
CREATE TABLE IF NOT EXISTS yearly_optouts (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
);
CREATE TABLE IF NOT EXISTS yearly_outs (
    subject TEXT NOT NULL,
    key TEXT NOT NULL,
    year INTEGER NOT NULL,
    date TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    marked_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    PRIMARY KEY (subject, key, year)
);
CREATE TABLE IF NOT EXISTS yearly_notified (
    key TEXT NOT NULL,
    year INTEGER NOT NULL,
    kind TEXT NOT NULL,
    PRIMARY KEY (key, year, kind)
);
-- A browser or phone that turned notifications on.
CREATE TABLE IF NOT EXISTS push_subscriptions (
    endpoint TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS outs (
    challenge_id TEXT NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
    person_id TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    marked_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    PRIMARY KEY (challenge_id, person_id)
);
CREATE INDEX IF NOT EXISTS memberships_user ON memberships(user_id);
CREATE INDEX IF NOT EXISTS people_group ON people(group_id);
CREATE INDEX IF NOT EXISTS challenges_group ON challenges(group_id);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS push_user ON push_subscriptions(user_id);
CREATE INDEX IF NOT EXISTS email_tokens_user ON email_tokens(user_id, purpose);
"""


def db_path() -> Path:
    return Path(os.environ.get("DATA_DIR", "./data")) / "survive.db"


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
    cols = {r["name"] for r in db.execute("PRAGMA table_info(challenges)")}
    for col in ("start_notified", "end_notified"):
        if col not in cols:
            db.execute(f"ALTER TABLE challenges ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")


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
