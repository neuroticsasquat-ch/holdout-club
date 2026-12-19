"""Accounts: password hashing, sessions and the current-user dependency."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, Response

from .db import connect

SESSION_COOKIE = "survive_session"
SESSION_DAYS = 90
# Scrypt parameters (about 16 MB of memory per hash).
_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return (
        f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, dk = stored.split("$")
        expected = base64.b64decode(dk)
        got = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
        return hmac.compare_digest(got, expected)
    except (ValueError, TypeError):
        return False


# A dummy hash so a login for an unknown email takes as long as one for a real account.
_DUMMY_HASH = hash_password(secrets.token_hex(8))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def cookie_secure() -> bool:
    return os.environ.get("COOKIE_SECURE", "1") not in ("0", "false", "False")


def start_session(db: sqlite3.Connection, response: Response, user_id: str) -> None:
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
        (_token_hash(token), user_id, time.time() + SESSION_DAYS * 86400),
    )
    db.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        secure=cookie_secure(),
        samesite="lax",
        path="/",
    )


def end_session(request: Request, response: Response) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        with connect() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
    response.delete_cookie(SESSION_COOKIE, path="/")


def current_user(request: Request) -> sqlite3.Row:
    """FastAPI dependency: the signed-in user, or 401."""
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        with connect() as db:
            row = db.execute(
                "SELECT u.id, u.email, u.name FROM sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.token_hash = ? AND s.expires_at > ?",
                (_token_hash(token), time.time()),
            ).fetchone()
        if row:
            return row
    raise HTTPException(401, "Please sign in.")


def require_json(request: Request) -> None:
    """Writes must be JSON. Together with SameSite=Lax cookies this blocks cross-site form posts."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        ctype = request.headers.get("content-type", "")
        if request.method != "DELETE" and not ctype.startswith("application/json"):
            raise HTTPException(415, "Expected JSON.")


class RateLimiter:
    """Small in-memory limiter for log-in and sign-up attempts, per client IP."""

    def __init__(self, limit: int, window_s: float) -> None:
        self.limit, self.window = limit, window_s
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.time()
        q = self.hits[key]
        while q and q[0] < now - self.window:
            q.popleft()
        if len(q) >= self.limit:
            raise HTTPException(429, "Too many tries. Wait a few minutes and try again.")
        q.append(now)


auth_limiter = RateLimiter(limit=10, window_s=300)
# Caps how many emails one address can be sent, so the forms can't be used to spam someone.
email_limiter = RateLimiter(limit=3, window_s=3600)


TOKEN_LIFETIME = {"verify": 48 * 3600, "reset": 3600}


def issue_email_token(
    db: sqlite3.Connection, user_id: str, purpose: str, next_path: str | None = None
) -> str:
    """Make a one-time token for an email link.

    Earlier unused tokens for the same purpose stop working.
    """
    db.execute("DELETE FROM email_tokens WHERE user_id = ? AND purpose = ?", (user_id, purpose))
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO email_tokens (token_hash, user_id, purpose, next_path, expires_at) VALUES "
        "(?, ?, ?, ?, ?)",
        (_token_hash(token), user_id, purpose, next_path, time.time() + TOKEN_LIFETIME[purpose]),
    )
    return token


def use_email_token(db: sqlite3.Connection, token: str, purpose: str) -> sqlite3.Row:
    row = db.execute(
        "SELECT * FROM email_tokens WHERE token_hash = ? AND purpose = ?",
        (_token_hash(token), purpose),
    ).fetchone()
    if not row or row["used_at"] or row["expires_at"] < time.time():
        what = "confirmation" if purpose == "verify" else "reset"
        raise HTTPException(
            400, f"That {what} link has expired or was already used. Ask for a new one."
        )
    db.execute(
        "UPDATE email_tokens SET used_at = ? WHERE token_hash = ?", (time.time(), row["token_hash"])
    )
    return row
