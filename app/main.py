"""Survive the Season: a group scorekeeper for avoid-the-thing challenges."""

from __future__ import annotations

import os
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager, contextmanager
from datetime import date
from pathlib import Path
from typing import Iterator

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

DATA_DIR = Path(os.environ.get("DATA_DIR", "./data"))
DB_PATH = DATA_DIR / "survive.db"
STATIC_DIR = Path(__file__).parent / "static"

SCHEMA = """
CREATE TABLE IF NOT EXISTS groups (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS people (
    id TEXT PRIMARY KEY,
    group_code TEXT NOT NULL REFERENCES groups(code) ON DELETE CASCADE,
    name TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS challenges (
    id TEXT PRIMARY KEY,
    group_code TEXT NOT NULL REFERENCES groups(code) ON DELETE CASCADE,
    name TEXT NOT NULL,
    thing TEXT NOT NULL DEFAULT '',
    start TEXT NOT NULL,
    "end" TEXT NOT NULL,
    season TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outs (
    challenge_id TEXT NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
    person_id TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (challenge_id, person_id)
);
CREATE INDEX IF NOT EXISTS people_group ON people(group_code);
CREATE INDEX IF NOT EXISTS challenges_group ON challenges(group_code);
"""

XMAS_TEMPLATE = [
    ("Little Drummer Boy Challenge", "Any version of “The Little Drummer Boy”"),
    ("Whamageddon", "Wham!, “Last Christmas” (original only)"),
    ("Mariah Challenge", "Mariah Carey, “All I Want for Christmas Is You”"),
    ("Darlene Challenge", "Darlene Love, “Christmas (Baby Please Come Home)”"),
]


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.executescript(SCHEMA)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def new_id() -> str:
    return secrets.token_urlsafe(9)


# ---------- models ----------

def _iso(v: str) -> str:
    date.fromisoformat(v)
    return v


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    template: str | None = Field(default=None, description="'xmas' seeds the four Christmas songs")


class GroupPatch(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class PersonIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class ChallengeIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    thing: str = Field(default="", max_length=200)
    start: str
    end: str
    season: str = Field(min_length=1, max_length=40)

    _dates = field_validator("start", "end")(_iso)

    def check(self) -> "ChallengeIn":
        if self.end < self.start:
            raise HTTPException(422, "The end date is before the start date.")
        return self


class OutIn(BaseModel):
    date: str
    note: str = Field(default="", max_length=200)

    _date = field_validator("date")(_iso)


# ---------- helpers ----------

def require_group(db: sqlite3.Connection, code: str) -> sqlite3.Row:
    row = db.execute("SELECT * FROM groups WHERE code = ?", (code,)).fetchone()
    if row is None:
        raise HTTPException(404, "Group not found.")
    return row


def bump(db: sqlite3.Connection, code: str) -> None:
    db.execute("UPDATE groups SET version = version + 1 WHERE code = ?", (code,))


def state(db: sqlite3.Connection, code: str) -> dict:
    g = require_group(db, code)
    people = db.execute(
        "SELECT id, name FROM people WHERE group_code = ? ORDER BY created_at", (code,)
    ).fetchall()
    challenges = db.execute(
        'SELECT id, name, thing, start, "end", season FROM challenges WHERE group_code = ?',
        (code,),
    ).fetchall()
    outs = db.execute(
        "SELECT o.challenge_id, o.person_id, o.date, o.note FROM outs o "
        "JOIN challenges c ON c.id = o.challenge_id WHERE c.group_code = ?",
        (code,),
    ).fetchall()
    return {
        "code": g["code"],
        "name": g["name"],
        "version": g["version"],
        "people": [dict(p) for p in people],
        "challenges": [dict(c) for c in challenges],
        "outs": [
            {"challenge_id": o["challenge_id"], "person_id": o["person_id"], "date": o["date"], "note": o["note"]}
            for o in outs
        ],
    }


def owned(db: sqlite3.Connection, table: str, code: str, item_id: str) -> None:
    row = db.execute(f"SELECT 1 FROM {table} WHERE id = ? AND group_code = ?", (item_id, code)).fetchone()
    if row is None:
        raise HTTPException(404, "Not found.")


# ---------- app ----------

@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="Survive the Season", lifespan=lifespan)


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.post("/api/groups", status_code=201)
def create_group(body: GroupIn) -> dict:
    code = secrets.token_urlsafe(9)
    with connect() as db:
        db.execute("INSERT INTO groups (code, name, created_at) VALUES (?, ?, ?)", (code, body.name.strip(), time.time()))
        if body.template == "xmas":
            y = date.today().year
            for name, thing in XMAS_TEMPLATE:
                db.execute(
                    'INSERT INTO challenges (id, group_code, name, thing, start, "end", season) VALUES (?,?,?,?,?,?,?)',
                    (new_id(), code, name, thing, f"{y}-12-01", f"{y}-12-24", str(y)),
                )
        return state(db, code)


@app.get("/api/groups/{code}")
def get_group(code: str) -> dict:
    with connect() as db:
        return state(db, code)


@app.get("/api/groups/{code}/version")
def get_version(code: str) -> dict:
    with connect() as db:
        return {"version": require_group(db, code)["version"]}


@app.patch("/api/groups/{code}")
def rename_group(code: str, body: GroupPatch) -> dict:
    with connect() as db:
        require_group(db, code)
        db.execute("UPDATE groups SET name = ? WHERE code = ?", (body.name.strip(), code))
        bump(db, code)
        return state(db, code)


@app.post("/api/groups/{code}/people", status_code=201)
def add_person(code: str, body: PersonIn) -> dict:
    with connect() as db:
        require_group(db, code)
        db.execute(
            "INSERT INTO people (id, group_code, name, created_at) VALUES (?,?,?,?)",
            (new_id(), code, body.name.strip(), time.time()),
        )
        bump(db, code)
        return state(db, code)


@app.patch("/api/groups/{code}/people/{pid}")
def rename_person(code: str, pid: str, body: PersonIn) -> dict:
    with connect() as db:
        owned(db, "people", code, pid)
        db.execute("UPDATE people SET name = ? WHERE id = ?", (body.name.strip(), pid))
        bump(db, code)
        return state(db, code)


@app.delete("/api/groups/{code}/people/{pid}")
def delete_person(code: str, pid: str) -> dict:
    with connect() as db:
        owned(db, "people", code, pid)
        db.execute("DELETE FROM people WHERE id = ?", (pid,))
        bump(db, code)
        return state(db, code)


@app.post("/api/groups/{code}/challenges", status_code=201)
def add_challenge(code: str, body: ChallengeIn) -> dict:
    body.check()
    with connect() as db:
        require_group(db, code)
        db.execute(
            'INSERT INTO challenges (id, group_code, name, thing, start, "end", season) VALUES (?,?,?,?,?,?,?)',
            (new_id(), code, body.name.strip(), body.thing.strip(), body.start, body.end, body.season.strip()),
        )
        bump(db, code)
        return state(db, code)


@app.put("/api/groups/{code}/challenges/{cid}")
def update_challenge(code: str, cid: str, body: ChallengeIn) -> dict:
    body.check()
    with connect() as db:
        owned(db, "challenges", code, cid)
        db.execute(
            'UPDATE challenges SET name=?, thing=?, start=?, "end"=?, season=? WHERE id=?',
            (body.name.strip(), body.thing.strip(), body.start, body.end, body.season.strip(), cid),
        )
        bump(db, code)
        return state(db, code)


@app.delete("/api/groups/{code}/challenges/{cid}")
def delete_challenge(code: str, cid: str) -> dict:
    with connect() as db:
        owned(db, "challenges", code, cid)
        db.execute("DELETE FROM challenges WHERE id = ?", (cid,))
        bump(db, code)
        return state(db, code)


@app.post("/api/groups/{code}/seasons/{season}/copy")
def copy_season(code: str, season: str, body: GroupPatch) -> dict:
    """Copy every challenge in `season` into a new season named body.name, dates moved forward a year."""
    with connect() as db:
        require_group(db, code)
        rows = db.execute(
            'SELECT name, thing, start, "end" FROM challenges WHERE group_code = ? AND season = ?', (code, season)
        ).fetchall()
        if not rows:
            raise HTTPException(404, "No challenges in that season.")

        def shift(d: str) -> str:
            x = date.fromisoformat(d)
            try:
                return x.replace(year=x.year + 1).isoformat()
            except ValueError:  # Feb 29
                return x.replace(year=x.year + 1, day=28).isoformat()

        for r in rows:
            db.execute(
                'INSERT INTO challenges (id, group_code, name, thing, start, "end", season) VALUES (?,?,?,?,?,?,?)',
                (new_id(), code, r["name"], r["thing"], shift(r["start"]), shift(r["end"]), body.name.strip()),
            )
        bump(db, code)
        return state(db, code)


@app.put("/api/groups/{code}/challenges/{cid}/outs/{pid}")
def mark_out(code: str, cid: str, pid: str, body: OutIn) -> dict:
    with connect() as db:
        owned(db, "challenges", code, cid)
        owned(db, "people", code, pid)
        c = db.execute('SELECT start, "end" FROM challenges WHERE id = ?', (cid,)).fetchone()
        if not (c["start"] <= body.date <= c["end"]):
            raise HTTPException(422, "That date is outside the challenge.")
        db.execute(
            "INSERT INTO outs (challenge_id, person_id, date, note) VALUES (?,?,?,?) "
            "ON CONFLICT(challenge_id, person_id) DO UPDATE SET date = excluded.date, note = excluded.note",
            (cid, pid, body.date, body.note.strip()),
        )
        bump(db, code)
        return state(db, code)


@app.delete("/api/groups/{code}/challenges/{cid}/outs/{pid}")
def undo_out(code: str, cid: str, pid: str) -> dict:
    with connect() as db:
        owned(db, "challenges", code, cid)
        db.execute("DELETE FROM outs WHERE challenge_id = ? AND person_id = ?", (cid, pid))
        bump(db, code)
        return state(db, code)


# ---------- frontend ----------

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/manifest.webmanifest")
def manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker() -> FileResponse:
    # Served from the root so its scope covers the whole app.
    return FileResponse(STATIC_DIR / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/")
@app.get("/g/{code}")
def index(code: str | None = None) -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
