"""Survive the Season: a group scorekeeper for avoid-the-thing challenges."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import auth, mail, push
from .db import connect, init_db

STATIC_DIR = Path(__file__).parent / "static"

XMAS_TEMPLATE = [
    ("Little Drummer Boy Challenge", "Any version of “The Little Drummer Boy”"),
    ("Whamageddon", "Wham!, “Last Christmas” (original only)"),
    ("Mariah Challenge", "Mariah Carey, “All I Want for Christmas Is You”"),
    ("Darlene Challenge", "Darlene Love, “Christmas (Baby Please Come Home)”"),
]


def black_friday(year: int) -> date:
    """The day after the fourth Thursday in November."""
    nov1 = date(year, 11, 1)
    first_thursday = 1 + (3 - nov1.weekday()) % 7
    return date(year, 11, first_thursday + 21 + 1)


def notified_flags(start: str, end: str) -> tuple[int, int]:
    """Challenges whose start or end is already past when saved don't get announced late."""
    today = push.datetime.now(push.app_tz()).date().isoformat()
    return int(start < today), int(end < today)


def insert_challenge(db: sqlite3.Connection, gid: str, name: str, thing: str, start: str, end: str, season: str) -> None:
    sn, en = notified_flags(start, end)
    db.execute(
        'INSERT INTO challenges (id, group_id, name, thing, start, "end", season, start_notified, end_notified) '
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (new_id(), gid, name, thing, start, end, season, sn, en),
    )


def new_id() -> str:
    return secrets.token_urlsafe(9)


def new_invite() -> str:
    return secrets.token_urlsafe(12)


# ---------- models ----------

def _iso(v: str) -> str:
    date.fromisoformat(v)
    return v


EMAIL_RE = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class SignupIn(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=EMAIL_RE)
    name: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=8, max_length=200)
    next: str | None = Field(default=None, max_length=100)


class EmailIn(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=EMAIL_RE)
    next: str | None = Field(default=None, max_length=100)


class TokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=100)


class ResetIn(BaseModel):
    token: str = Field(min_length=10, max_length=100)
    password: str = Field(min_length=8, max_length=200)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class PasswordIn(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(min_length=8, max_length=200)


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    template: str | None = Field(default=None, description="'xmas' seeds the four Christmas songs")


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class PersonIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class RoleIn(BaseModel):
    role: str = Field(pattern="^(owner|member)$")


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


# ---------- group helpers ----------

def membership(db: sqlite3.Connection, gid: str, uid: str) -> sqlite3.Row:
    row = db.execute(
        "SELECT g.*, m.role FROM groups g JOIN memberships m ON m.group_id = g.id WHERE g.id = ? AND m.user_id = ?",
        (gid, uid),
    ).fetchone()
    if row is None:
        # Same answer for "doesn't exist" and "not yours", so group ids can't be probed.
        raise HTTPException(404, "Group not found.")
    return row


def require_owner(m: sqlite3.Row) -> None:
    if m["role"] != "owner":
        raise HTTPException(403, "Only a group owner can do that.")


def bump(db: sqlite3.Connection, gid: str) -> None:
    db.execute("UPDATE groups SET version = version + 1 WHERE id = ?", (gid,))


def owned(db: sqlite3.Connection, table: str, gid: str, item_id: str) -> sqlite3.Row:
    row = db.execute(f"SELECT * FROM {table} WHERE id = ? AND group_id = ?", (item_id, gid)).fetchone()
    if row is None:
        raise HTTPException(404, "Not found.")
    return row


def owner_count(db: sqlite3.Connection, gid: str) -> int:
    return db.execute("SELECT COUNT(*) FROM memberships WHERE group_id = ? AND role = 'owner'", (gid,)).fetchone()[0]


def state(db: sqlite3.Connection, gid: str, uid: str) -> dict:
    g = membership(db, gid, uid)
    members = db.execute(
        "SELECT u.id, u.name, m.role FROM memberships m JOIN users u ON u.id = m.user_id "
        "WHERE m.group_id = ? ORDER BY m.joined_at",
        (gid,),
    ).fetchall()
    people = db.execute(
        "SELECT id, name, user_id FROM people WHERE group_id = ? ORDER BY created_at", (gid,)
    ).fetchall()
    challenges = db.execute(
        'SELECT id, name, thing, start, "end", season FROM challenges WHERE group_id = ?', (gid,)
    ).fetchall()
    outs = db.execute(
        "SELECT o.challenge_id, o.person_id, o.date, o.note FROM outs o "
        "JOIN challenges c ON c.id = o.challenge_id WHERE c.group_id = ?",
        (gid,),
    ).fetchall()
    return {
        "id": g["id"],
        "name": g["name"],
        "version": g["version"],
        "role": g["role"],
        "invite_code": g["invite_code"],
        "me": uid,
        "members": [dict(m) for m in members],
        "people": [dict(p) for p in people],
        "challenges": [dict(c) for c in challenges],
        "outs": [dict(o) for o in outs],
    }


def add_member(db: sqlite3.Connection, gid: str, user: sqlite3.Row, role: str) -> None:
    db.execute(
        "INSERT INTO memberships (group_id, user_id, role, joined_at) VALUES (?, ?, ?, ?)",
        (gid, user["id"], role, time.time()),
    )
    # Every account in a group is also a player, unless already linked.
    if not db.execute("SELECT 1 FROM people WHERE group_id = ? AND user_id = ?", (gid, user["id"])).fetchone():
        db.execute(
            "INSERT INTO people (id, group_id, user_id, name, created_at) VALUES (?, ?, ?, ?, ?)",
            (new_id(), gid, user["id"], user["name"], time.time()),
        )


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


# ---------- app ----------

log = logging.getLogger("survive")


async def schedule_loop() -> None:
    """Checks for challenges that started or ended, every few minutes."""
    while True:
        try:
            await run_in_threadpool(push.run_schedule)
        except Exception:
            log.exception("Scheduled notifications failed")
        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    task = None
    if os.environ.get("DISABLE_SCHEDULER") not in ("1", "true"):
        task = asyncio.create_task(schedule_loop())
    yield
    if task:
        task.cancel()


app = FastAPI(title="Survive the Season", lifespan=lifespan, dependencies=[Depends(auth.require_json)])
User = Depends(auth.current_user)


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


# --- accounts ---

CHECK_EMAIL = {"status": "check_email", "detail": "Check your email for a link to finish."}


def me_payload(db: sqlite3.Connection, user: sqlite3.Row) -> dict:
    groups = db.execute(
        "SELECT g.id, g.name, m.role FROM memberships m JOIN groups g ON g.id = m.group_id "
        "WHERE m.user_id = ? ORDER BY g.name COLLATE NOCASE",
        (user["id"],),
    ).fetchall()
    return {"id": user["id"], "email": user["email"], "name": user["name"], "groups": [dict(g) for g in groups]}


def safe_next(path: str | None) -> str | None:
    """Only same-site paths into the app, so an email link can't bounce people elsewhere."""
    if path and re.fullmatch(r"/(join|g)/[A-Za-z0-9_-]{1,64}", path):
        return path
    return None


def send_or_502(to: str, subject: str, text: str, button: tuple[str, str]) -> None:
    try:
        mail.send(to, subject, text, button)
    except mail.MailError:
        raise HTTPException(502, "We couldn't send the email just now. Try again in a few minutes.")


def send_verification(db: sqlite3.Connection, user: sqlite3.Row, next_path: str | None) -> None:
    token = auth.issue_email_token(db, user["id"], "verify", next_path)
    send_or_502(
        user["email"],
        "Confirm your email for Survive the Season",
        f"Hi {user['name']},\n\nConfirm your email to finish setting up your Survive the Season account. "
        "The link works for 48 hours.\n\nIf you didn't sign up, you can ignore this email.",
        ("Confirm my email", f"{mail.app_url()}/verify?token={token}"),
    )


def send_reset(db: sqlite3.Connection, user: sqlite3.Row) -> None:
    token = auth.issue_email_token(db, user["id"], "reset")
    send_or_502(
        user["email"],
        "Reset your Survive the Season password",
        f"Hi {user['name']},\n\nSomeone asked to reset the password for this account. "
        "The link works for one hour and can be used once.\n\nIf it wasn't you, you can ignore this email "
        "and your password stays the same.",
        ("Choose a new password", f"{mail.app_url()}/reset?token={token}"),
    )


@app.post("/api/auth/signup", status_code=202)
def signup(body: SignupIn, request: Request) -> dict:
    """Creates an unconfirmed account and emails a confirmation link. The answer is the same whether
    or not the email already has an account, so the form can't be used to find out who's signed up."""
    auth.auth_limiter.check(client_ip(request))
    email = body.email.strip().lower()
    auth.email_limiter.check(email)
    next_path = safe_next(body.next)
    with connect() as db:
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if user is None:
            uid = new_id()
            db.execute(
                "INSERT INTO users (id, email, name, pw_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                (uid, email, body.name.strip(), auth.hash_password(body.password), time.time()),
            )
            user = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            send_verification(db, user, next_path)
        elif user["email_verified_at"] is None:
            # Not confirmed yet: take the newest details and send a fresh link.
            db.execute(
                "UPDATE users SET name = ?, pw_hash = ? WHERE id = ?",
                (body.name.strip(), auth.hash_password(body.password), user["id"]),
            )
            send_verification(db, user, next_path)
        else:
            # Already has an account: tell them, with a reset link in case they forgot the password.
            send_reset(db, user)
    return CHECK_EMAIL


@app.post("/api/auth/verify")
def verify(body: TokenIn, response: Response) -> dict:
    with connect() as db:
        tok = auth.use_email_token(db, body.token, "verify")
        db.execute(
            "UPDATE users SET email_verified_at = COALESCE(email_verified_at, ?) WHERE id = ?", (time.time(), tok["user_id"])
        )
        auth.start_session(db, response, tok["user_id"])
        user = db.execute("SELECT id, email, name FROM users WHERE id = ?", (tok["user_id"],)).fetchone()
        return {**me_payload(db, user), "next": safe_next(tok["next_path"])}


@app.post("/api/auth/resend", status_code=202)
def resend_verification(body: EmailIn, request: Request) -> dict:
    auth.auth_limiter.check(client_ip(request))
    email = body.email.strip().lower()
    auth.email_limiter.check(email)
    with connect() as db:
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if user and user["email_verified_at"] is None:
            send_verification(db, user, safe_next(body.next))
    return CHECK_EMAIL


@app.post("/api/auth/forgot", status_code=202)
def forgot_password(body: EmailIn, request: Request) -> dict:
    auth.auth_limiter.check(client_ip(request))
    email = body.email.strip().lower()
    auth.email_limiter.check(email)
    with connect() as db:
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if user:
            send_reset(db, user)
    return CHECK_EMAIL


@app.post("/api/auth/reset")
def reset_password(body: ResetIn, request: Request, response: Response) -> dict:
    auth.auth_limiter.check(client_ip(request))
    with connect() as db:
        tok = auth.use_email_token(db, body.token, "reset")
        uid = tok["user_id"]
        # Opening the emailed link also proves they own the address.
        db.execute(
            "UPDATE users SET pw_hash = ?, email_verified_at = COALESCE(email_verified_at, ?) WHERE id = ?",
            (auth.hash_password(body.password), time.time(), uid),
        )
        db.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))  # sign out every device
        auth.start_session(db, response, uid)
        user = db.execute("SELECT id, email, name FROM users WHERE id = ?", (uid,)).fetchone()
        return me_payload(db, user)


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, response: Response) -> dict:
    auth.auth_limiter.check(client_ip(request))
    with connect() as db:
        row = db.execute("SELECT * FROM users WHERE email = ?", (body.email.strip().lower(),)).fetchone()
        ok = auth.verify_password(body.password, row["pw_hash"] if row else auth._DUMMY_HASH)
        if not (row and ok):
            raise HTTPException(401, "That email and password don't match.")
        if row["email_verified_at"] is None:
            raise HTTPException(403, "unconfirmed")
        auth.start_session(db, response, row["id"])
        return me_payload(db, row)


@app.post("/api/auth/logout")
def logout(request: Request, response: Response) -> dict:
    auth.end_session(request, response)
    return {"ok": True}


@app.get("/api/me")
def me(user=User) -> dict:
    with connect() as db:
        return me_payload(db, user)


@app.patch("/api/me")
def update_me(body: ProfileIn, user=User) -> dict:
    with connect() as db:
        db.execute("UPDATE users SET name = ? WHERE id = ?", (body.name.strip(), user["id"]))
        return me_payload(db, db.execute("SELECT id, email, name FROM users WHERE id = ?", (user["id"],)).fetchone())


@app.post("/api/me/password")
def change_password(body: PasswordIn, request: Request, response: Response, user=User) -> dict:
    auth.auth_limiter.check(client_ip(request))
    with connect() as db:
        row = db.execute("SELECT pw_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
        if not auth.verify_password(body.current, row["pw_hash"]):
            raise HTTPException(403, "Your current password isn't right.")
        db.execute("UPDATE users SET pw_hash = ? WHERE id = ?", (auth.hash_password(body.new), user["id"]))
        db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))  # sign out other devices
        auth.start_session(db, response, user["id"])
    return {"ok": True}


# --- groups ---

@app.post("/api/groups", status_code=201)
def create_group(body: GroupIn, user=User) -> dict:
    gid = new_id()
    with connect() as db:
        db.execute(
            "INSERT INTO groups (id, name, invite_code, created_at) VALUES (?, ?, ?, ?)",
            (gid, body.name.strip(), new_invite(), time.time()),
        )
        add_member(db, gid, user, "owner")
        if body.template == "xmas":
            y = date.today().year
            for name, thing in XMAS_TEMPLATE:
                insert_challenge(db, gid, name, thing, black_friday(y).isoformat(), f"{y}-12-24", str(y))
        return state(db, gid, user["id"])


@app.get("/api/groups/{gid}")
def get_group(gid: str, user=User) -> dict:
    with connect() as db:
        return state(db, gid, user["id"])


@app.get("/api/groups/{gid}/version")
def get_version(gid: str, user=User) -> dict:
    with connect() as db:
        return {"version": membership(db, gid, user["id"])["version"]}


@app.patch("/api/groups/{gid}")
def rename_group(gid: str, body: NameIn, user=User) -> dict:
    with connect() as db:
        require_owner(membership(db, gid, user["id"]))
        db.execute("UPDATE groups SET name = ? WHERE id = ?", (body.name.strip(), gid))
        bump(db, gid)
        return state(db, gid, user["id"])


@app.delete("/api/groups/{gid}")
def delete_group(gid: str, user=User) -> dict:
    with connect() as db:
        require_owner(membership(db, gid, user["id"]))
        db.execute("DELETE FROM groups WHERE id = ?", (gid,))
    return {"ok": True}


@app.post("/api/groups/{gid}/invite")
def reset_invite(gid: str, user=User) -> dict:
    """Make a new join link; the old one stops working."""
    with connect() as db:
        require_owner(membership(db, gid, user["id"]))
        db.execute("UPDATE groups SET invite_code = ? WHERE id = ?", (new_invite(), gid))
        bump(db, gid)
        return state(db, gid, user["id"])


@app.get("/api/invites/{code}")
def invite_info(code: str) -> dict:
    """Public: the group name behind a join link, so the join page can show it before sign-in."""
    with connect() as db:
        g = db.execute("SELECT id, name FROM groups WHERE invite_code = ?", (code,)).fetchone()
        if not g:
            raise HTTPException(404, "That invite link doesn't work anymore. Ask for a new one.")
        return {"name": g["name"]}


@app.post("/api/invites/{code}/join")
def join(code: str, user=User) -> dict:
    with connect() as db:
        g = db.execute("SELECT id FROM groups WHERE invite_code = ?", (code,)).fetchone()
        if not g:
            raise HTTPException(404, "That invite link doesn't work anymore. Ask for a new one.")
        if not db.execute(
            "SELECT 1 FROM memberships WHERE group_id = ? AND user_id = ?", (g["id"], user["id"])
        ).fetchone():
            add_member(db, g["id"], user, "member")
            bump(db, g["id"])
        return state(db, g["id"], user["id"])


@app.patch("/api/groups/{gid}/members/{uid}")
def set_role(gid: str, uid: str, body: RoleIn, user=User) -> dict:
    with connect() as db:
        require_owner(membership(db, gid, user["id"]))
        target = membership(db, gid, uid)
        if target["role"] == "owner" and body.role == "member" and owner_count(db, gid) == 1:
            raise HTTPException(409, "A group needs at least one owner.")
        db.execute("UPDATE memberships SET role = ? WHERE group_id = ? AND user_id = ?", (body.role, gid, uid))
        bump(db, gid)
        return state(db, gid, user["id"])


@app.delete("/api/groups/{gid}/members/{uid}")
def remove_member(gid: str, uid: str, user=User) -> dict:
    """Owners can remove anyone; anyone can remove themselves (leave). Their player and scores stay."""
    with connect() as db:
        me_m = membership(db, gid, user["id"])
        if uid != user["id"]:
            require_owner(me_m)
        target = membership(db, gid, uid)
        if target["role"] == "owner" and owner_count(db, gid) == 1:
            raise HTTPException(409, "Make someone else an owner first.")
        db.execute("DELETE FROM memberships WHERE group_id = ? AND user_id = ?", (gid, uid))
        bump(db, gid)
        if uid == user["id"]:
            return {"left": True}
        return state(db, gid, user["id"])


# --- notifications ---

class PushKeys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class PushSubIn(BaseModel):
    endpoint: str = Field(max_length=1000, pattern=r"^https://")
    keys: PushKeys


class EndpointIn(BaseModel):
    endpoint: str = Field(max_length=1000)


@app.get("/api/push/key")
def push_key() -> dict:
    return {"key": push.public_key()}


@app.post("/api/push/subscriptions", status_code=201)
def subscribe(body: PushSubIn, user=User) -> dict:
    with connect() as db:
        db.execute(
            "INSERT INTO push_subscriptions (endpoint, user_id, p256dh, auth, created_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(endpoint) DO UPDATE SET user_id = excluded.user_id, p256dh = excluded.p256dh, auth = excluded.auth",
            (body.endpoint, user["id"], body.keys.p256dh, body.keys.auth, time.time()),
        )
    return {"ok": True}


@app.post("/api/push/unsubscribe")
def unsubscribe(body: EndpointIn, user=User) -> dict:
    with connect() as db:
        db.execute("DELETE FROM push_subscriptions WHERE endpoint = ? AND user_id = ?", (body.endpoint, user["id"]))
    return {"ok": True}


# --- players ---

@app.post("/api/groups/{gid}/people", status_code=201)
def add_person(gid: str, body: PersonIn, user=User) -> dict:
    """A player without an account, such as a kid."""
    with connect() as db:
        membership(db, gid, user["id"])
        db.execute(
            "INSERT INTO people (id, group_id, name, created_at) VALUES (?,?,?,?)",
            (new_id(), gid, body.name.strip(), time.time()),
        )
        bump(db, gid)
        return state(db, gid, user["id"])


@app.patch("/api/groups/{gid}/people/{pid}")
def rename_person(gid: str, pid: str, body: PersonIn, user=User) -> dict:
    with connect() as db:
        membership(db, gid, user["id"])
        owned(db, "people", gid, pid)
        db.execute("UPDATE people SET name = ? WHERE id = ?", (body.name.strip(), pid))
        bump(db, gid)
        return state(db, gid, user["id"])


@app.delete("/api/groups/{gid}/people/{pid}")
def delete_person(gid: str, pid: str, user=User) -> dict:
    with connect() as db:
        require_owner(membership(db, gid, user["id"]))
        owned(db, "people", gid, pid)
        db.execute("DELETE FROM people WHERE id = ?", (pid,))
        bump(db, gid)
        return state(db, gid, user["id"])


# --- challenges ---

@app.post("/api/groups/{gid}/challenges", status_code=201)
def add_challenge(gid: str, body: ChallengeIn, user=User) -> dict:
    body.check()
    with connect() as db:
        membership(db, gid, user["id"])
        insert_challenge(db, gid, body.name.strip(), body.thing.strip(), body.start, body.end, body.season.strip())
        bump(db, gid)
        return state(db, gid, user["id"])


@app.put("/api/groups/{gid}/challenges/{cid}")
def update_challenge(gid: str, cid: str, body: ChallengeIn, user=User) -> dict:
    body.check()
    with connect() as db:
        membership(db, gid, user["id"])
        owned(db, "challenges", gid, cid)
        sn, en = notified_flags(body.start, body.end)
        db.execute(
            'UPDATE challenges SET name=?, thing=?, start=?, "end"=?, season=?, start_notified=?, end_notified=? WHERE id=?',
            (body.name.strip(), body.thing.strip(), body.start, body.end, body.season.strip(), sn, en, cid),
        )
        bump(db, gid)
        return state(db, gid, user["id"])


@app.delete("/api/groups/{gid}/challenges/{cid}")
def delete_challenge(gid: str, cid: str, user=User) -> dict:
    with connect() as db:
        require_owner(membership(db, gid, user["id"]))
        owned(db, "challenges", gid, cid)
        db.execute("DELETE FROM challenges WHERE id = ?", (cid,))
        bump(db, gid)
        return state(db, gid, user["id"])


@app.post("/api/groups/{gid}/seasons/{season}/copy")
def copy_season(gid: str, season: str, body: NameIn, user=User) -> dict:
    """Copy every challenge in `season` into a new season named body.name, dates moved forward a year."""
    with connect() as db:
        membership(db, gid, user["id"])
        rows = db.execute(
            'SELECT name, thing, start, "end" FROM challenges WHERE group_id = ? AND season = ?', (gid, season)
        ).fetchall()
        if not rows:
            raise HTTPException(404, "No challenges in that season.")

        def shift(d: str) -> str:
            x = date.fromisoformat(d)
            if x == black_friday(x.year):  # keep Black Friday starts on Black Friday
                return black_friday(x.year + 1).isoformat()
            try:
                return x.replace(year=x.year + 1).isoformat()
            except ValueError:  # Feb 29
                return x.replace(year=x.year + 1, day=28).isoformat()

        for r in rows:
            insert_challenge(db, gid, r["name"], r["thing"], shift(r["start"]), shift(r["end"]), body.name.strip())
        bump(db, gid)
        return state(db, gid, user["id"])


# --- outs ---

@app.put("/api/groups/{gid}/challenges/{cid}/outs/{pid}")
def mark_out(gid: str, cid: str, pid: str, body: OutIn, tasks: BackgroundTasks, user=User) -> dict:
    with connect() as db:
        membership(db, gid, user["id"])
        c = owned(db, "challenges", gid, cid)
        p = owned(db, "people", gid, pid)
        was_out = db.execute("SELECT 1 FROM outs WHERE challenge_id = ? AND person_id = ?", (cid, pid)).fetchone()
        if not (c["start"] <= body.date <= c["end"]):
            raise HTTPException(422, "That date is outside the challenge.")
        db.execute(
            "INSERT INTO outs (challenge_id, person_id, date, note, marked_by) VALUES (?,?,?,?,?) "
            "ON CONFLICT(challenge_id, person_id) DO UPDATE SET date = excluded.date, note = excluded.note, "
            "marked_by = excluded.marked_by",
            (cid, pid, body.date, body.note.strip(), user["id"]),
        )
        bump(db, gid)
        result = state(db, gid, user["id"])
    if not was_out:
        left = sum(1 for x in result["people"] if not any(
            o["person_id"] == x["id"] and o["challenge_id"] == cid for o in result["outs"]))
        where = f" ({body.note.strip()})" if body.note.strip() else ""
        tail = "Nobody is left!" if left == 0 else f"{left} still in."
        tasks.add_task(
            push.notify_group, gid, f"{p['name']} is out of {c['name']}", f"Got them on {push._fmt(body.date)}{where}. {tail}",
            f"/g/{gid}", exclude_user=user["id"], tag=f"out-{cid}-{pid}",
        )
    return result


@app.delete("/api/groups/{gid}/challenges/{cid}/outs/{pid}")
def undo_out(gid: str, cid: str, pid: str, user=User) -> dict:
    with connect() as db:
        membership(db, gid, user["id"])
        owned(db, "challenges", gid, cid)
        db.execute("DELETE FROM outs WHERE challenge_id = ? AND person_id = ?", (cid, pid))
        bump(db, gid)
        return state(db, gid, user["id"])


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
@app.get("/g/{gid}")
@app.get("/join/{code}")
@app.get("/verify")
@app.get("/reset")
def index(gid: str | None = None, code: str | None = None) -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
