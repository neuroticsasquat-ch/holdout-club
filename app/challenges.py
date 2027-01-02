"""Challenges, who plays them, results, and which groups show them.

The model:
- A challenge is yearly (dates come from rules, see dates.py) or one-off (fixed dates).
- A person plays a challenge or doesn't. Playing a yearly one carries on every year until they
  leave.
- Each player has one result per challenge per season. Groups never keep their own copy, so
  being out of Whamageddon shows on every board that has Whamageddon.
- A group picks which challenges its board shows. Members who don't play one see a Join button.
  Members who play one can hide themselves from one group's board and still play elsewhere.
- Kids (players without accounts) belong to one group and play every challenge it shows.

A "subject" is a player: "u:<user id>" or "k:<kid id>".
"""

from __future__ import annotations

import secrets
import sqlite3
import time
from datetime import date, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator

from . import auth, dates, push
from .db import connect

BUILTINS = [
    ("ldb", "Little Drummer Boy Challenge", "Any version of “The Little Drummer Boy”"),
    ("wham", "Whamageddon", "Wham!, “Last Christmas” (original only)"),
    ("mariah", "Mariah Challenge", "Mariah Carey, “All I Want for Christmas Is You”"),
    ("darlene", "Darlene Challenge", "Darlene Love, “Christmas (Baby Please Come Home)”"),
]
BUILTIN_FIRST_YEAR = 2026


def today() -> date:
    return datetime.now(push.app_tz()).date()


def seed_builtins(db: sqlite3.Connection) -> None:
    for key, name, thing in BUILTINS:
        db.execute(
            "INSERT OR IGNORE INTO challenges (id, builtin_key, name, thing, recurring, "
            "start_anchor, start_offset, "
            "end_anchor, end_offset, first_year, created_at) VALUES (?, ?, ?, ?, 1, "
            "'black_friday', 0, 'date:12-24', 0, ?, ?)",
            (key, key, name, thing, BUILTIN_FIRST_YEAR, time.time()),
        )


def play_builtins(db: sqlite3.Connection, uid: str) -> None:
    """New accounts start in the built-in challenges."""
    for key, _, _ in BUILTINS:
        db.execute(
            "INSERT OR IGNORE INTO plays (user_id, challenge_id, joined_at) VALUES (?, ?, ?)",
            (uid, key, time.time()),
        )


# ---------- dates and seasons ----------


def window(c: sqlite3.Row | dict, year: int) -> tuple[date, date]:
    if c["recurring"]:
        return dates.window(
            c["start_anchor"], c["start_offset"], c["end_anchor"], c["end_offset"], year
        )
    return date.fromisoformat(c["start_date"]), date.fromisoformat(c["end_date"])


def seasons(c: sqlite3.Row | dict, since: int | None = None) -> list[int]:
    """The seasons of a challenge worth showing: every one so far, plus the next one once the
    latest has finished. A season is named for the year it starts in."""
    if not c["recurring"]:
        return [date.fromisoformat(c["start_date"]).year]
    t = today()
    last = t.year
    if (
        window(c, last)[0] > t
    ):  # this year's hasn't started; last year's may still be running or be the latest
        last -= 1
    if window(c, last)[1] < t:  # latest one is over, so show the next one coming up
        last += 1
    first = max(c["first_year"], since or 0)
    return list(range(first, last + 1))


def season_on(c: sqlite3.Row | dict, day: date) -> int:
    """The season a day belongs to: last year's if it hasn't ended by then (like Dec 20 to Jan 6
    on January 2), otherwise this year's, whether or not that one is over."""
    return day.year - 1 if window(c, day.year - 1)[1] >= day else day.year


def first_year_for(recurring: bool, start_anchor, start_offset, end_anchor, end_offset) -> int:
    """A new yearly challenge starts with the season running now, or else the next one."""
    if not recurring:
        return 0
    rule = {
        "recurring": True,
        "start_anchor": start_anchor,
        "start_offset": start_offset,
        "end_anchor": end_anchor,
        "end_offset": end_offset,
    }
    t = today()
    year = season_on(rule, t)
    return year if window(rule, year)[1] >= t else year + 1


def describe(c: sqlite3.Row | dict) -> str:
    if c["recurring"]:
        start = dates.describe(c["start_anchor"], c["start_offset"])
        end = dates.describe(c["end_anchor"], c["end_offset"])
        return f"Every year, {start} through {end}"
    return "One time"


def challenge_info(c: sqlite3.Row, me: str | None = None) -> dict:
    return {
        "id": c["id"],
        "name": c["name"],
        "thing": c["thing"],
        "recurring": bool(c["recurring"]),
        "builtin": c["builtin_key"] is not None,
        "owner_id": c["owner_id"],
        "mine": me is not None and c["owner_id"] == me,
        "rule": describe(c),
        "start_anchor": c["start_anchor"],
        "start_offset": c["start_offset"],
        "end_anchor": c["end_anchor"],
        "end_offset": c["end_offset"],
        "start_date": c["start_date"],
        "end_date": c["end_date"],
    }


def instance(c: sqlite3.Row, year: int) -> dict:
    start, end = window(c, year)
    return {
        "challenge_id": c["id"],
        "name": c["name"],
        "thing": c["thing"],
        "year": year,
        "season": str(year),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "recurring": bool(c["recurring"]),
    }


# ---------- lookups ----------


def get_challenge(db: sqlite3.Connection, cid: str) -> sqlite3.Row:
    c = db.execute("SELECT * FROM challenges WHERE id = ?", (cid,)).fetchone()
    if not c:
        raise HTTPException(404, "Challenge not found.")
    return c


def can_see(db: sqlite3.Connection, uid: str, c: sqlite3.Row) -> bool:
    if c["builtin_key"] or c["owner_id"] == uid:
        return True
    if db.execute(
        "SELECT 1 FROM plays WHERE user_id = ? AND challenge_id = ?", (uid, c["id"])
    ).fetchone():
        return True
    return bool(
        db.execute(
            "SELECT 1 FROM group_challenges gc JOIN memberships m ON m.group_id = gc.group_id "
            "WHERE gc.challenge_id = ? AND m.user_id = ?",
            (c["id"], uid),
        ).fetchone()
    )


def visible_challenge(db: sqlite3.Connection, uid: str, cid: str) -> sqlite3.Row:
    c = get_challenge(db, cid)
    if not can_see(db, uid, c):
        raise HTTPException(404, "Challenge not found.")
    return c


def plays(db: sqlite3.Connection, uid: str) -> set[str]:
    return {
        r["challenge_id"]
        for r in db.execute("SELECT challenge_id FROM plays WHERE user_id = ?", (uid,))
    }


def results_for(
    db: sqlite3.Connection, cid: str, subjects: list[str] | None = None
) -> dict[tuple[int, str], dict]:
    sql, args = "SELECT year, subject, date, note FROM results WHERE challenge_id = ?", [cid]
    if subjects is not None:
        if not subjects:
            return {}
        sql += f" AND subject IN ({','.join('?' * len(subjects))})"
        args += subjects
    return {
        (r["year"], r["subject"]): {"date": r["date"], "note": r["note"]}
        for r in db.execute(sql, args)
    }


def bump_groups_showing(
    db: sqlite3.Connection, cid: str, only_with_user: str | None = None
) -> None:
    sql = (
        "UPDATE groups SET version = version + 1 WHERE id IN "
        "(SELECT group_id FROM group_challenges WHERE challenge_id = ?)"
    )
    args: list = [cid]
    if only_with_user:
        sql += " AND id IN (SELECT group_id FROM memberships WHERE user_id = ?)"
        args.append(only_with_user)
    db.execute(sql, args)


# ---------- views ----------


def my_view(db: sqlite3.Connection, uid: str) -> dict:
    """The person's own page: what they play with this season's result, plus built-ins they left."""
    playing = plays(db, uid)
    rows = db.execute(
        "SELECT * FROM challenges WHERE id IN (SELECT challenge_id FROM plays WHERE user_id = ?) "
        "OR owner_id = ? "
        "ORDER BY builtin_key IS NULL, created_at",
        (uid, uid),
    ).fetchall()
    mine = []
    for c in rows:
        info = challenge_info(c, uid)
        info["playing"] = c["id"] in playing
        ss = seasons(c)
        if ss:
            res = results_for(db, c["id"], [f"u:{uid}"])
            info["current"] = {**instance(c, ss[-1]), "out": res.get((ss[-1], f"u:{uid}"))}
        mine.append(info)
    left = [
        challenge_info(c)
        for c in db.execute(
            "SELECT * FROM challenges WHERE builtin_key IS NOT NULL ORDER BY created_at"
        )
        if c["id"] not in playing
    ]
    return {"subject": f"u:{uid}", "challenges": mine, "builtins_left": left}


def group_board(db: sqlite3.Connection, gid: str, me: str, group_created_at: float) -> dict:
    members = db.execute(
        "SELECT u.id, u.name FROM memberships m JOIN users u ON u.id = m.user_id WHERE "
        "m.group_id = ? ORDER BY m.joined_at",
        (gid,),
    ).fetchall()
    kids = db.execute(
        "SELECT id, name FROM kids WHERE group_id = ? ORDER BY created_at", (gid,)
    ).fetchall()
    rows = db.execute(
        "SELECT c.* FROM group_challenges gc JOIN challenges c ON c.id = gc.challenge_id WHERE "
        "gc.group_id = ? ORDER BY gc.added_at",
        (gid,),
    ).fetchall()
    hidden = {
        (r["user_id"], r["challenge_id"])
        for r in db.execute(
            "SELECT user_id, challenge_id FROM group_hidden WHERE group_id = ?", (gid,)
        )
    }
    player_rows = (
        db.execute(
            "SELECT user_id, challenge_id FROM plays WHERE user_id IN "
            f"({','.join('?' * len(members))})",
            [m["id"] for m in members],
        ).fetchall()
        if members
        else []
    )
    playing = {(r["user_id"], r["challenge_id"]) for r in player_rows}
    created_on = datetime.fromtimestamp(group_created_at, push.app_tz()).date()
    my_plays = plays(db, me)

    challenges, instances = [], []
    for c in rows:
        info = challenge_info(c, me)
        info["playing"] = c["id"] in my_plays
        info["hidden"] = (me, c["id"]) in hidden
        challenges.append(info)
        subjects = [f"u:{m['id']}" for m in members] + [f"k:{k['id']}" for k in kids]
        res = results_for(db, c["id"], subjects)
        for year in seasons(c, season_on(c, created_on)):
            players = []
            for m in members:
                s, out = f"u:{m['id']}", res.get((year, f"u:{m['id']}"))
                if (m["id"], c["id"]) in hidden:
                    continue
                # Someone who left still shows in seasons they have a result in.
                if (m["id"], c["id"]) not in playing and not out:
                    continue
                players.append({"subject": s, "name": m["name"], "mine": m["id"] == me, "out": out})
            for k in kids:
                players.append(
                    {
                        "subject": f"k:{k['id']}",
                        "name": k["name"],
                        "mine": False,
                        "out": res.get((year, f"k:{k['id']}")),
                    }
                )
            instances.append({**instance(c, year), "players": players})

    shown = {c["id"] for c in rows}
    addable = [
        challenge_info(c, me)
        for c in db.execute(
            "SELECT * FROM challenges WHERE id IN (SELECT challenge_id FROM plays WHERE user_id "
            "= ?) OR owner_id = ? ORDER BY created_at",
            (me, me),
        )
        if c["id"] not in shown
    ]
    return {
        "kids": [dict(k) for k in kids],
        "challenges": challenges,
        "instances": instances,
        "addable": addable,
    }


# ---------- who may mark whom ----------


def groups_for_subject(db: sqlite3.Connection, cid: str, subject: str) -> list[str]:
    """Groups that show this challenge and include this player."""
    kind, _, sid = subject.partition(":")
    if kind == "u":
        sql = (
            "SELECT gc.group_id FROM group_challenges gc "
            "JOIN memberships m ON m.group_id = gc.group_id "
            "WHERE gc.challenge_id = ? AND m.user_id = ?"
        )
    elif kind == "k":
        sql = (
            "SELECT gc.group_id FROM group_challenges gc "
            "JOIN kids k ON k.group_id = gc.group_id "
            "WHERE gc.challenge_id = ? AND k.id = ?"
        )
    else:
        return []
    return [r["group_id"] for r in db.execute(sql, (cid, sid))]


def check_can_mark(db: sqlite3.Connection, me: str, cid: str, subject: str) -> list[str]:
    """Returns the groups to update, or raises 404.

    You can mark yourself, or anyone on a board you share.
    """
    gids = groups_for_subject(db, cid, subject)
    if subject == f"u:{me}":
        return gids
    mine = {
        r["group_id"]
        for r in db.execute("SELECT group_id FROM memberships WHERE user_id = ?", (me,))
    }
    if mine & set(gids):
        return gids
    raise HTTPException(404, "Not found.")


def subject_name(db: sqlite3.Connection, subject: str) -> str:
    kind, _, sid = subject.partition(":")
    row = db.execute(
        f"SELECT name FROM {'users' if kind == 'u' else 'kids'} WHERE id = ?", (sid,)
    ).fetchone()
    return row["name"] if row else "Someone"


def members_of(db: sqlite3.Connection, gids: list[str]) -> set[str]:
    if not gids:
        return set()
    return {
        r["user_id"]
        for r in db.execute(
            f"SELECT user_id FROM memberships WHERE group_id IN ({','.join('?' * len(gids))})", gids
        )
    }


# ---------- API ----------

router = APIRouter(prefix="/api")
User = Depends(auth.current_user)


class Rule(BaseModel):
    anchor: str = Field(max_length=40)
    offset: int = Field(default=0, ge=-180, le=180)

    @field_validator("anchor")
    @classmethod
    def _anchor(cls, v: str) -> str:
        if not dates.valid_anchor(v):
            raise ValueError("Unknown date.")
        return v


class ChallengeIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    thing: str = Field(default="", max_length=200)
    recurring: bool
    start: Rule | None = None
    end: Rule | None = None
    start_date: str | None = None
    end_date: str | None = None
    group_id: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def _check(self) -> ChallengeIn:
        if self.recurring:
            if not (self.start and self.end):
                raise ValueError("A yearly challenge needs a start and an end.")
            s, e = dates.window(
                self.start.anchor, self.start.offset, self.end.anchor, self.end.offset, 2027
            )
            if (e - s).days > 366:
                raise ValueError("A yearly challenge can last a year at most.")
        else:
            if not (self.start_date and self.end_date):
                raise ValueError("A one-time challenge needs a start and an end date.")
            if date.fromisoformat(self.end_date) < date.fromisoformat(self.start_date):
                raise ValueError("The end date is before the start date.")
        return self


class PreviewIn(BaseModel):
    start: Rule
    end: Rule


class PlayIn(BaseModel):
    playing: bool


class HiddenIn(BaseModel):
    hidden: bool


class AddToGroupIn(BaseModel):
    challenge_id: str = Field(max_length=40)


class OutIn(BaseModel):
    date: str
    note: str = Field(default="", max_length=200)

    @field_validator("date")
    @classmethod
    def _iso(cls, v: str) -> str:
        date.fromisoformat(v)
        return v


def _fields(body: ChallengeIn) -> tuple:
    if body.recurring:
        # ChallengeIn's validator already refused a yearly challenge without both rules.
        assert body.start is not None and body.end is not None
        return (
            1,
            body.start.anchor,
            body.start.offset,
            body.end.anchor,
            body.end.offset,
            None,
            None,
        )
    return (0, None, 0, None, 0, body.start_date, body.end_date)


@router.get("/dates")
def anchor_options() -> dict:
    return {"anchors": dates.anchor_list()}


@router.post("/dates/preview")
def preview(body: PreviewIn) -> dict:
    y = today().year
    out = []
    for year in range(y, y + 3):
        s, e = dates.window(
            body.start.anchor, body.start.offset, body.end.anchor, body.end.offset, year
        )
        out.append({"year": year, "start": s.isoformat(), "end": e.isoformat()})
    return {"seasons": out}


@router.get("/me/challenges")
def my_challenges(user=User) -> dict:
    with connect() as db:
        return my_view(db, user["id"])


@router.post("/challenges", status_code=201)
def create_challenge(body: ChallengeIn, user=User) -> dict:
    """Make a challenge and start playing it.

    With group_id, it's added to that group's board too.
    """
    rec, sa, so, ea, eo, sd, ed = _fields(body)
    cid = secrets.token_urlsafe(9)
    with connect() as db:
        if (
            body.group_id
            and not db.execute(
                "SELECT 1 FROM memberships WHERE group_id = ? AND user_id = ?",
                (body.group_id, user["id"]),
            ).fetchone()
        ):
            raise HTTPException(404, "Group not found.")
        db.execute(
            "INSERT INTO challenges (id, owner_id, name, thing, recurring, start_anchor, "
            "start_offset, end_anchor, end_offset, "
            "start_date, end_date, first_year, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                cid,
                user["id"],
                body.name.strip(),
                body.thing.strip(),
                rec,
                sa,
                so,
                ea,
                eo,
                sd,
                ed,
                first_year_for(bool(rec), sa, so, ea, eo),
                time.time(),
            ),
        )
        db.execute(
            "INSERT INTO plays (user_id, challenge_id, joined_at) VALUES (?, ?, ?)",
            (user["id"], cid, time.time()),
        )
        if body.group_id:
            db.execute(
                "INSERT INTO group_challenges (group_id, challenge_id, added_at) VALUES (?, ?, ?)",
                (body.group_id, cid, time.time()),
            )
            db.execute("UPDATE groups SET version = version + 1 WHERE id = ?", (body.group_id,))
        return {"id": cid, **my_view(db, user["id"])}


@router.put("/challenges/{cid}")
def update_challenge(cid: str, body: ChallengeIn, user=User) -> dict:
    with connect() as db:
        c = get_challenge(db, cid)
        if c["owner_id"] != user["id"]:
            raise HTTPException(403, "Only the person who made this challenge can change it.")
        rec, sa, so, ea, eo, sd, ed = _fields(body)
        db.execute(
            "UPDATE challenges SET name=?, thing=?, recurring=?, start_anchor=?, start_offset=?, "
            "end_anchor=?, end_offset=?, "
            "start_date=?, end_date=? WHERE id=?",
            (body.name.strip(), body.thing.strip(), rec, sa, so, ea, eo, sd, ed, cid),
        )
        if rec and not c["recurring"]:
            db.execute(
                "UPDATE challenges SET first_year = ? WHERE id = ?",
                (first_year_for(True, sa, so, ea, eo), cid),
            )
        bump_groups_showing(db, cid)
        return my_view(db, user["id"])


@router.delete("/challenges/{cid}")
def delete_challenge(cid: str, user=User) -> dict:
    """Deletes a challenge and every result in it, for everyone."""
    with connect() as db:
        c = get_challenge(db, cid)
        if c["owner_id"] != user["id"]:
            raise HTTPException(403, "Only the person who made this challenge can delete it.")
        bump_groups_showing(db, cid)
        db.execute("DELETE FROM challenges WHERE id = ?", (cid,))
        return my_view(db, user["id"])


@router.put("/challenges/{cid}/play")
def set_playing(cid: str, body: PlayIn, user=User) -> dict:
    """Join a challenge, or leave it everywhere. Past results stay."""
    with connect() as db:
        visible_challenge(db, user["id"], cid)
        if body.playing:
            db.execute(
                "INSERT OR IGNORE INTO plays (user_id, challenge_id, joined_at) VALUES (?, ?, ?)",
                (user["id"], cid, time.time()),
            )
        else:
            db.execute(
                "DELETE FROM plays WHERE user_id = ? AND challenge_id = ?", (user["id"], cid)
            )
        bump_groups_showing(db, cid, only_with_user=user["id"])
        return my_view(db, user["id"])


@router.put("/challenges/{cid}/{year}/results/{subject}")
def mark_out(
    cid: str, year: int, subject: str, body: OutIn, tasks: BackgroundTasks, user=User
) -> dict:
    with connect() as db:
        c = visible_challenge(db, user["id"], cid)
        if year not in seasons(c):
            raise HTTPException(404, "Not found.")
        start, end = window(c, year)
        if not (start.isoformat() <= body.date <= end.isoformat()):
            raise HTTPException(422, "That date is outside the challenge.")
        gids = check_can_mark(db, user["id"], cid, subject)
        if (
            subject.startswith("u:")
            and not db.execute(
                "SELECT 1 FROM plays WHERE user_id = ? AND challenge_id = ?", (subject[2:], cid)
            ).fetchone()
        ):
            raise HTTPException(409, "They aren't playing this challenge.")
        was_out = db.execute(
            "SELECT 1 FROM results WHERE challenge_id = ? AND year = ? AND subject = ?",
            (cid, year, subject),
        ).fetchone()
        db.execute(
            "INSERT INTO results (challenge_id, year, subject, date, note, marked_by) VALUES "
            "(?,?,?,?,?,?) "
            "ON CONFLICT(challenge_id, year, subject) DO UPDATE SET date = excluded.date, note = "
            "excluded.note, marked_by = excluded.marked_by",
            (cid, year, subject, body.date, body.note.strip(), user["id"]),
        )
        db.executemany("UPDATE groups SET version = version + 1 WHERE id = ?", [(g,) for g in gids])
        name = subject_name(db, subject)
        notify = members_of(db, gids)
        if subject.startswith("u:"):
            notify.add(subject[2:])
        notify.discard(user["id"])
    if not was_out and notify:
        where = f" ({body.note.strip()})" if body.note.strip() else ""
        tasks.add_task(
            push.notify_users,
            sorted(notify),
            f"{name} is out of {c['name']}",
            f"Got them on {push._fmt(body.date)}{where}.",
            f"/g/{gids[0]}" if gids else "/",
            tag=f"out-{cid}-{year}-{subject}",
        )
    return {"ok": True}


@router.delete("/challenges/{cid}/{year}/results/{subject}")
def undo_out(cid: str, year: int, subject: str, user=User) -> dict:
    with connect() as db:
        visible_challenge(db, user["id"], cid)
        gids = check_can_mark(db, user["id"], cid, subject)
        db.execute(
            "DELETE FROM results WHERE challenge_id = ? AND year = ? AND subject = ?",
            (cid, year, subject),
        )
        db.executemany("UPDATE groups SET version = version + 1 WHERE id = ?", [(g,) for g in gids])
    return {"ok": True}


# --- group boards ---


def _member_role(db: sqlite3.Connection, gid: str, uid: str) -> str:
    row = db.execute(
        "SELECT role FROM memberships WHERE group_id = ? AND user_id = ?", (gid, uid)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Group not found.")
    return row["role"]


@router.post("/groups/{gid}/challenges", status_code=201)
def add_to_group(gid: str, body: AddToGroupIn, user=User) -> dict:
    """Any member can put a challenge they play or made on the group's board."""
    with connect() as db:
        _member_role(db, gid, user["id"])
        c = get_challenge(db, body.challenge_id)
        if not (c["owner_id"] == user["id"] or c["id"] in plays(db, user["id"])):
            raise HTTPException(404, "Challenge not found.")
        db.execute(
            "INSERT OR IGNORE INTO group_challenges (group_id, challenge_id, added_at) VALUES "
            "(?, ?, ?)",
            (gid, c["id"], time.time()),
        )
        db.execute("UPDATE groups SET version = version + 1 WHERE id = ?", (gid,))
    return {"ok": True}


@router.delete("/groups/{gid}/challenges/{cid}")
def remove_from_group(gid: str, cid: str, user=User) -> dict:
    """Takes a challenge off the board. Results stay with the players."""
    with connect() as db:
        if _member_role(db, gid, user["id"]) != "owner":
            raise HTTPException(403, "Only a group owner can do that.")
        db.execute(
            "DELETE FROM group_challenges WHERE group_id = ? AND challenge_id = ?", (gid, cid)
        )
        db.execute("DELETE FROM group_hidden WHERE group_id = ? AND challenge_id = ?", (gid, cid))
        db.execute("UPDATE groups SET version = version + 1 WHERE id = ?", (gid,))
    return {"ok": True}


@router.put("/groups/{gid}/challenges/{cid}/hidden")
def set_hidden(gid: str, cid: str, body: HiddenIn, user=User) -> dict:
    """Sit a challenge out on this group's board while still playing it elsewhere."""
    with connect() as db:
        _member_role(db, gid, user["id"])
        if body.hidden:
            db.execute(
                "INSERT OR IGNORE INTO group_hidden (group_id, user_id, challenge_id) VALUES (?, "
                "?, ?)",
                (gid, user["id"], cid),
            )
        else:
            db.execute(
                "DELETE FROM group_hidden WHERE group_id = ? AND user_id = ? AND challenge_id = ?",
                (gid, user["id"], cid),
            )
        db.execute("UPDATE groups SET version = version + 1 WHERE id = ?", (gid,))
    return {"ok": True}


# ---------- start and end notifications ----------


def _claim(db: sqlite3.Connection, cid: str, year: int, kind: str) -> bool:
    return (
        db.execute(
            "INSERT OR IGNORE INTO challenge_notified (challenge_id, year, kind) VALUES (?, ?, ?)",
            (cid, year, kind),
        ).rowcount
        == 1
    )


def run_schedule(now: datetime | None = None) -> None:
    """Send start and end notifications that are due. Safe to run as often as you like."""
    t = (now or datetime.now(push.app_tz())).astimezone(push.app_tz()).date()
    sends: list[tuple[list[str], str, str, str, str]] = []
    with connect() as db:
        for c in db.execute("SELECT * FROM challenges").fetchall():
            years = (
                {t.year - 1, t.year}
                if c["recurring"]
                else {date.fromisoformat(c["start_date"]).year}
            )
            for year in sorted(years):
                if c["recurring"] and year < c["first_year"]:
                    continue
                start, end = window(c, year)
                if (
                    start <= t <= end
                    and (t - start).days <= 1
                    and _claim(db, c["id"], year, "start")
                ):
                    players = [
                        r["user_id"]
                        for r in db.execute(
                            "SELECT p.user_id FROM plays p JOIN users u ON u.id = p.user_id "
                            "WHERE p.challenge_id = ? AND u.email_verified_at IS NOT NULL",
                            (c["id"],),
                        )
                    ]
                    thing = f" Avoid {c['thing']}" if c["thing"] else " Good luck"
                    sends.append(
                        (
                            players,
                            f"{c['name']} has started",
                            f"{thing.strip()} through {push._fmt(end.isoformat())}.",
                            "/",
                            f"start-{c['id']}-{year}",
                        )
                    )
                if t > end and (t - end).days <= 3 and _claim(db, c["id"], year, "end"):
                    sends.extend(_end_messages(db, c, year))
    for users, title, body, url, tag in sends:
        push.notify_users(users, title, body, url, tag=tag)


def _end_messages(db: sqlite3.Connection, c: sqlite3.Row, year: int) -> list:
    title = f"{c['name']} is over"
    msgs, told = [], set()
    for g in db.execute(
        "SELECT g.id, g.created_at FROM group_challenges gc JOIN groups g ON g.id = gc.group_id "
        "WHERE gc.challenge_id = ?",
        (c["id"],),
    ).fetchall():
        board = group_board(db, g["id"], "", g["created_at"])
        inst = next(
            (i for i in board["instances"] if i["challenge_id"] == c["id"] and i["year"] == year),
            None,
        )
        if not inst or not inst["players"]:
            continue
        members = [
            r["user_id"]
            for r in db.execute("SELECT user_id FROM memberships WHERE group_id = ?", (g["id"],))
        ]
        players = [(p["name"], p["out"]["date"] if p["out"] else None) for p in inst["players"]]
        msgs.append(
            (
                members,
                title,
                push.results_from(players),
                f"/g/{g['id']}",
                f"end-{c['id']}-{year}-{g['id']}",
            )
        )
        told.update(members)
    # Players who don't see this challenge on any board hear how they did.
    for r in db.execute("SELECT user_id FROM plays WHERE challenge_id = ?", (c["id"],)).fetchall():
        uid = r["user_id"]
        if uid in told:
            continue
        out = results_for(db, c["id"], [f"u:{uid}"]).get((year, f"u:{uid}"))
        body = (
            f"You were out on {push._fmt(out['date'])}. There's always next time."
            if out
            else "You made it! 🏆"
        )
        msgs.append(([uid], title, body, "/", f"end-{c['id']}-{year}"))
    return msgs
