"""Web push notifications.

Needs VAPID keys: run `python scripts/make_vapid_keys.py` once and set VAPID_PUBLIC_KEY,
VAPID_PRIVATE_KEY and VAPID_SUBJECT (a mailto: address). Without keys, notifications are logged
and kept in SENT, which is what the tests use.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .db import connect

log = logging.getLogger("survive.push")
SENT: list[dict] = []


def public_key() -> str | None:
    return os.environ.get("VAPID_PUBLIC_KEY") or None


def app_tz() -> ZoneInfo:
    """The time zone challenge days are counted in. Challenges start at 12:01am and end at 11:59pm here."""
    return ZoneInfo(os.environ.get("APP_TZ", "America/New_York"))


def _deliver(sub: sqlite3.Row, payload: dict) -> bool:
    """Send to one device. Returns False if the subscription is gone and should be deleted."""
    private, public = os.environ.get("VAPID_PRIVATE_KEY"), public_key()
    if not (private and public):
        SENT.append({"user_id": sub["user_id"], **payload})
        log.info("Push not configured; would notify %s: %s", sub["user_id"], payload["title"])
        return True
    from pywebpush import WebPushException, webpush

    try:
        webpush(
            subscription_info={"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
            data=json.dumps(payload),
            vapid_private_key=private,
            vapid_claims={"sub": os.environ.get("VAPID_SUBJECT", "mailto:admin@example.com")},
            ttl=12 * 3600,
            timeout=10,
        )
        return True
    except WebPushException as e:
        status = getattr(e.response, "status_code", None)
        if status in (404, 410):
            return False
        log.warning("Push to %s failed: %s", sub["user_id"], e)
        return True
    except Exception as e:  # network trouble shouldn't break the request that triggered it
        log.warning("Push to %s failed: %s", sub["user_id"], e)
        return True


def notify_group(gid: str, title: str, body: str, url: str, exclude_user: str | None = None, tag: str | None = None) -> None:
    """Notify every member of a group on every device they turned notifications on for."""
    with connect() as db:
        users = [r["user_id"] for r in db.execute("SELECT user_id FROM memberships WHERE group_id = ?", (gid,))]
    notify_users([u for u in users if u != exclude_user], title, body, url, tag=tag)


def notify_users(user_ids: list[str], title: str, body: str, url: str, tag: str | None = None) -> None:
    """Notify these people on every device they turned notifications on for."""
    if not user_ids:
        return
    with connect() as db:
        subs = []
        for i in range(0, len(user_ids), 500):
            chunk = user_ids[i:i + 500]
            subs += db.execute(
                f"SELECT * FROM push_subscriptions WHERE user_id IN ({','.join('?' * len(chunk))})", chunk
            ).fetchall()
    payload = {"title": title, "body": body, "url": url, "tag": tag or url}
    dead = [s["endpoint"] for s in subs if not _deliver(s, payload)]
    if dead:
        with connect() as db:
            db.executemany("DELETE FROM push_subscriptions WHERE endpoint = ?", [(e,) for e in dead])


# ---------- challenge start and end ----------

def _names(items: list[str]) -> str:
    if len(items) <= 2:
        return " and ".join(items)
    return ", ".join(items[:-1]) + ", and " + items[-1]


def results_text(db: sqlite3.Connection, cid: str, gid: str) -> str:
    people = db.execute("SELECT id, name FROM people WHERE group_id = ? ORDER BY created_at", (gid,)).fetchall()
    out = {r["person_id"]: r["date"] for r in db.execute("SELECT person_id, date FROM outs WHERE challenge_id = ?", (cid,))}
    return results_from([(p["name"], out.get(p["id"])) for p in people])


def results_from(players: list[tuple[str, str | None]]) -> str:
    """players: (name, date they went out, or None if they survived)."""
    survivors = [n for n, d in players if d is None]
    if not players:
        return "It's over."
    if not survivors:
        last = max(d for _, d in players)
        lasted = [n for n, d in players if d == last]
        return f"Nobody made it. {_names(lasted)} lasted longest."
    if len(survivors) == 1:
        return f"{survivors[0]} is the only survivor!"
    return f"Survivors: {_names(survivors)}."


def run_schedule(now: datetime | None = None) -> None:
    """Send start and end notifications that are due. Safe to run as often as you like."""
    now = (now or datetime.now(app_tz())).astimezone(app_tz())
    today = now.date()
    with connect() as db:
        starting = db.execute(
            "SELECT * FROM challenges WHERE start <= ? AND \"end\" >= ? AND start_notified = 0", (today.isoformat(), today.isoformat())
        ).fetchall()
        # A challenge's last day ends at 11:59pm, so its results go out the next morning's first check.
        ending = db.execute(
            "SELECT * FROM challenges WHERE \"end\" < ? AND end_notified = 0", (today.isoformat(),)
        ).fetchall()
        # Don't announce challenges that were already long over or long started when they were created.
        for c in starting:
            db.execute("UPDATE challenges SET start_notified = 1 WHERE id = ?", (c["id"],))
        for c in ending:
            db.execute("UPDATE challenges SET start_notified = 1, end_notified = 1 WHERE id = ?", (c["id"],))
        results = {c["id"]: results_text(db, c["id"], c["group_id"]) for c in ending}

    for c in starting:
        if date.fromisoformat(c["start"]) >= today - timedelta(days=1):
            thing = f" Avoid {c['thing']}." if c["thing"] else ""
            notify_group(c["group_id"], f"{c['name']} has started", f"Good luck!{thing} It runs through {_fmt(c['end'])}.",
                         f"/g/{c['group_id']}", tag=f"start-{c['id']}")
    for c in ending:
        if date.fromisoformat(c["end"]) >= today - timedelta(days=2):
            notify_group(c["group_id"], f"{c['name']} is over", results[c["id"]], f"/g/{c['group_id']}", tag=f"end-{c['id']}")


def _fmt(d: str) -> str:
    x = date.fromisoformat(d)
    return f"{x:%b} {x.day}"
