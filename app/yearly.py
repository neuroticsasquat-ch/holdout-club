"""Yearly challenges: the four Christmas songs every account is in by default.

They restart on their own each year. A person is in all of them unless they remove one (an opt-out
row), and they can add it back any time. Someone's result is theirs, not a group's, so being out of
Whamageddon shows in every group they're in. Players without accounts (kids) take part through their
group.

A "subject" is whoever is playing: "u:<user id>" for an account, "p:<person id>" for a player
without one.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from . import auth, push
from .db import connect

CATALOG = [
    {"key": "ldb", "name": "Little Drummer Boy Challenge", "thing": "Any version of “The Little Drummer Boy”"},
    {"key": "wham", "name": "Whamageddon", "thing": "Wham!, “Last Christmas” (original only)"},
    {"key": "mariah", "name": "Mariah Challenge", "thing": "Mariah Carey, “All I Want for Christmas Is You”"},
    {"key": "darlene", "name": "Darlene Challenge", "thing": "Darlene Love, “Christmas (Baby Please Come Home)”"},
]
BY_KEY = {c["key"]: c for c in CATALOG}


def black_friday(year: int) -> date:
    """The day after the fourth Thursday in November."""
    nov1 = date(year, 11, 1)
    first_thursday = 1 + (3 - nov1.weekday()) % 7
    return date(year, 11, first_thursday + 22)


def window(year: int) -> tuple[str, str]:
    """From 12:01am on Black Friday through 11:59pm on Dec 24."""
    return black_friday(year).isoformat(), f"{year}-12-24"


def today() -> date:
    return datetime.now(push.app_tz()).date()


def instance(key: str, year: int) -> dict:
    start, end = window(year)
    return {**BY_KEY[key], "year": year, "season": str(year), "start": start, "end": end}


def opted_out(db: sqlite3.Connection, uid: str) -> set[str]:
    return {r["key"] for r in db.execute("SELECT key FROM yearly_optouts WHERE user_id = ?", (uid,))}


def outs_for(db: sqlite3.Connection, subjects: list[str], year: int | None = None) -> dict[tuple[str, str, int], dict]:
    if not subjects:
        return {}
    marks = ",".join("?" * len(subjects))
    sql = f"SELECT subject, key, year, date, note FROM yearly_outs WHERE subject IN ({marks})"
    args: list = list(subjects)
    if year is not None:
        sql += " AND year = ?"
        args.append(year)
    return {(r["subject"], r["key"], r["year"]): {"date": r["date"], "note": r["note"]} for r in db.execute(sql, args)}


def first_year(created_at: float) -> int:
    """A group's yearly challenges count from the first season that hadn't ended when it was made."""
    made = datetime.fromtimestamp(created_at, push.app_tz()).date()
    return made.year if made.isoformat() <= f"{made.year}-12-24" else made.year + 1


def group_yearly(db: sqlite3.Connection, gid: str, me: str) -> list[dict]:
    """Every yearly challenge instance for a group, from its first season through this year."""
    g = db.execute("SELECT created_at FROM groups WHERE id = ?", (gid,)).fetchone()
    members = db.execute(
        "SELECT u.id, u.name FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.group_id = ? ORDER BY m.joined_at",
        (gid,),
    ).fetchall()
    kids = db.execute(
        "SELECT id, name FROM people WHERE group_id = ? AND user_id IS NULL ORDER BY created_at", (gid,)
    ).fetchall()
    optouts: dict[str, set[str]] = {}
    for r in db.execute(
        "SELECT o.user_id, o.key FROM yearly_optouts o JOIN memberships m ON m.user_id = o.user_id WHERE m.group_id = ?",
        (gid,),
    ):
        optouts.setdefault(r["user_id"], set()).add(r["key"])
    subjects = [f"u:{m['id']}" for m in members] + [f"p:{k['id']}" for k in kids]
    outs = outs_for(db, subjects)

    result = []
    for year in range(first_year(g["created_at"]), today().year + 1):
        for c in CATALOG:
            players = []
            for m in members:
                s = f"u:{m['id']}"
                out = outs.get((s, c["key"], year))
                # Someone who removed a challenge still shows if they have a result that year.
                if c["key"] in optouts.get(m["id"], set()) and not out:
                    continue
                players.append({"subject": s, "name": m["name"], "mine": m["id"] == me, "out": out})
            for k in kids:
                s = f"p:{k['id']}"
                players.append({"subject": s, "name": k["name"], "mine": False, "out": outs.get((s, c["key"], year))})
            if players:
                result.append({**instance(c["key"], year), "players": players})
    return result


def my_yearly(db: sqlite3.Connection, uid: str) -> list[dict]:
    """This year's four challenges for one person, with whether they're in each and their result."""
    year = today().year
    out_keys = opted_out(db, uid)
    outs = outs_for(db, [f"u:{uid}"], year)
    return [
        {**instance(c["key"], year), "subject": f"u:{uid}", "enrolled": c["key"] not in out_keys,
         "out": outs.get((f"u:{uid}", c["key"], year))}
        for c in CATALOG
    ]


# ---------- who may mark whom ----------

def can_mark(db: sqlite3.Connection, me: str, subject: str) -> list[str]:
    """Returns the groups to tell about this subject, or raises 404 if `me` can't mark them."""
    kind, _, sid = subject.partition(":")
    if kind == "u":
        groups = [r["group_id"] for r in db.execute("SELECT group_id FROM memberships WHERE user_id = ?", (sid,))]
        if sid == me:
            return groups
        mine = {r["group_id"] for r in db.execute("SELECT group_id FROM memberships WHERE user_id = ?", (me,))}
        if mine & set(groups):
            return groups
    elif kind == "p":
        p = db.execute(
            "SELECT p.group_id FROM people p JOIN memberships m ON m.group_id = p.group_id "
            "WHERE p.id = ? AND p.user_id IS NULL AND m.user_id = ?",
            (sid, me),
        ).fetchone()
        if p:
            return [p["group_id"]]
    raise HTTPException(404, "Not found.")


def subject_name(db: sqlite3.Connection, subject: str) -> str:
    kind, _, sid = subject.partition(":")
    table = "users" if kind == "u" else "people"
    row = db.execute(f"SELECT name FROM {table} WHERE id = ?", (sid,)).fetchone()
    return row["name"] if row else "Someone"


def bump_groups(db: sqlite3.Connection, gids: list[str]) -> None:
    db.executemany("UPDATE groups SET version = version + 1 WHERE id = ?", [(g,) for g in gids])


def group_member_ids(db: sqlite3.Connection, gids: list[str]) -> set[str]:
    if not gids:
        return set()
    marks = ",".join("?" * len(gids))
    return {r["user_id"] for r in db.execute(f"SELECT user_id FROM memberships WHERE group_id IN ({marks})", gids)}


# ---------- API ----------

router = APIRouter(prefix="/api/yearly")
User = Depends(auth.current_user)


class OutIn(BaseModel):
    date: str
    note: str = Field(default="", max_length=200)

    @field_validator("date")
    @classmethod
    def _iso(cls, v: str) -> str:
        date.fromisoformat(v)
        return v


class EnrollIn(BaseModel):
    enrolled: bool


def check_key_year(key: str, year: int) -> dict:
    if key not in BY_KEY or not (2000 <= year <= today().year):
        raise HTTPException(404, "Not found.")
    return instance(key, year)


@router.put("/{key}")
def set_enrolled(key: str, body: EnrollIn, user=User) -> dict:
    """Remove a yearly challenge, or add it back."""
    if key not in BY_KEY:
        raise HTTPException(404, "Not found.")
    with connect() as db:
        if body.enrolled:
            db.execute("DELETE FROM yearly_optouts WHERE user_id = ? AND key = ?", (user["id"], key))
        else:
            db.execute("INSERT OR IGNORE INTO yearly_optouts (user_id, key) VALUES (?, ?)", (user["id"], key))
        bump_groups(db, [r["group_id"] for r in db.execute("SELECT group_id FROM memberships WHERE user_id = ?", (user["id"],))])
        return {"yearly": my_yearly(db, user["id"])}


@router.put("/{key}/{year}/outs/{subject}")
def mark_out(key: str, year: int, subject: str, body: OutIn, tasks: BackgroundTasks, user=User) -> dict:
    c = check_key_year(key, year)
    if not (c["start"] <= body.date <= c["end"]):
        raise HTTPException(422, "That date is outside the challenge.")
    with connect() as db:
        gids = can_mark(db, user["id"], subject)
        if subject == f"u:{user['id']}" and key in opted_out(db, user["id"]):
            raise HTTPException(409, "You removed this challenge. Add it back first.")
        was_out = db.execute(
            "SELECT 1 FROM yearly_outs WHERE subject = ? AND key = ? AND year = ?", (subject, key, year)
        ).fetchone()
        db.execute(
            "INSERT INTO yearly_outs (subject, key, year, date, note, marked_by) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(subject, key, year) DO UPDATE SET date = excluded.date, note = excluded.note, marked_by = excluded.marked_by",
            (subject, key, year, body.date, body.note.strip(), user["id"]),
        )
        bump_groups(db, gids)
        name = subject_name(db, subject)
        notify = group_member_ids(db, gids)
        if subject.startswith("u:"):
            notify.add(subject[2:])
        notify.discard(user["id"])
    if not was_out and notify:
        where = f" ({body.note.strip()})" if body.note.strip() else ""
        tasks.add_task(
            push.notify_users, sorted(notify), f"{name} is out of {c['name']}",
            f"Got them on {push._fmt(body.date)}{where}.", f"/g/{gids[0]}" if gids else "/",
            tag=f"yout-{key}-{year}-{subject}",
        )
    return {"ok": True}


@router.delete("/{key}/{year}/outs/{subject}")
def undo_out(key: str, year: int, subject: str, user=User) -> dict:
    check_key_year(key, year)
    with connect() as db:
        gids = can_mark(db, user["id"], subject)
        db.execute("DELETE FROM yearly_outs WHERE subject = ? AND key = ? AND year = ?", (subject, key, year))
        bump_groups(db, gids)
    return {"ok": True}


# ---------- start and end notifications ----------

def _claim(db: sqlite3.Connection, key: str, year: int, kind: str) -> bool:
    cur = db.execute("INSERT OR IGNORE INTO yearly_notified (key, year, kind) VALUES (?, ?, ?)", (key, year, kind))
    return cur.rowcount == 1


def run_schedule(now: datetime | None = None) -> None:
    now = (now or datetime.now(push.app_tz())).astimezone(push.app_tz())
    d, year = now.date(), now.date().year
    start, end = window(year)
    start_d, end_d = date.fromisoformat(start), date.fromisoformat(end)
    sends: list[tuple[list[str], str, str, str, str]] = []
    with connect() as db:
        for c in CATALOG:
            key = c["key"]
            if start_d <= d <= end_d and _claim(db, key, year, "start"):
                if (d - start_d).days <= 1:  # don't announce a start days late (e.g. right after a first deploy)
                    users = [r["id"] for r in db.execute(
                        "SELECT id FROM users WHERE email_verified_at IS NOT NULL AND id NOT IN "
                        "(SELECT user_id FROM yearly_optouts WHERE key = ?)", (key,))]
                    sends.append((users, f"{c['name']} has started", f"Good luck! Avoid {c['thing']} through Dec 24.", "/", f"ystart-{key}-{year}"))
            if d > end_d and _claim(db, key, year, "end") and (d - end_d).days <= 3:
                sends.extend(_end_messages(db, key, year))
    for users, title, body, url, tag in sends:
        push.notify_users(users, title, body, url, tag=tag)


def _end_messages(db: sqlite3.Connection, key: str, year: int) -> list[tuple[list[str], str, str, str, str]]:
    c = BY_KEY[key]
    title = f"{c['name']} is over"
    msgs = []
    told: set[str] = set()
    for g in db.execute("SELECT id FROM groups"):
        inst = next((i for i in group_yearly(db, g["id"], "") if i["key"] == key and i["year"] == year), None)
        if not inst:
            continue
        members = [r["user_id"] for r in db.execute("SELECT user_id FROM memberships WHERE group_id = ?", (g["id"],))]
        players = [(p["name"], p["out"]["date"] if p["out"] else None) for p in inst["players"]]
        msgs.append((members, title, push.results_from(players), f"/g/{g['id']}", f"yend-{key}-{year}-{g['id']}"))
        told.update(members)
    # People who aren't in a group hear how they did.
    for u in db.execute(
        "SELECT id FROM users WHERE email_verified_at IS NOT NULL AND id NOT IN (SELECT user_id FROM yearly_optouts WHERE key = ?)",
        (key,),
    ):
        if u["id"] in told:
            continue
        out = outs_for(db, [f"u:{u['id']}"], year).get((f"u:{u['id']}", key, year))
        body = f"You were out on {push._fmt(out['date'])}. There's always next year." if out else "You made it! 🏆"
        msgs.append(([u["id"]], title, body, "/", f"yend-{key}-{year}"))
    return msgs
