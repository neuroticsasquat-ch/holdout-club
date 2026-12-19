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
from datetime import date
from zoneinfo import ZoneInfo

from .db import connect

log = logging.getLogger("survive.push")
SENT: list[dict] = []


def public_key() -> str | None:
    return os.environ.get("VAPID_PUBLIC_KEY") or None


def app_tz() -> ZoneInfo:
    """The time zone challenge days are counted in.

    Challenges start at 12:01am and end at 11:59pm here.
    """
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
            subscription_info={
                "endpoint": sub["endpoint"],
                "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]},
            },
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


def notify_group(
    gid: str,
    title: str,
    body: str,
    url: str,
    exclude_user: str | None = None,
    tag: str | None = None,
) -> None:
    """Notify every member of a group on every device they turned notifications on for."""
    with connect() as db:
        users = [
            r["user_id"]
            for r in db.execute("SELECT user_id FROM memberships WHERE group_id = ?", (gid,))
        ]
    notify_users([u for u in users if u != exclude_user], title, body, url, tag=tag)


def notify_users(
    user_ids: list[str], title: str, body: str, url: str, tag: str | None = None
) -> None:
    """Notify these people on every device they turned notifications on for."""
    if not user_ids:
        return
    with connect() as db:
        subs = []
        for i in range(0, len(user_ids), 500):
            chunk = user_ids[i : i + 500]
            subs += db.execute(
                f"SELECT * FROM push_subscriptions WHERE user_id IN ({','.join('?' * len(chunk))})",
                chunk,
            ).fetchall()
    payload = {"title": title, "body": body, "url": url, "tag": tag or url}
    dead = [s["endpoint"] for s in subs if not _deliver(s, payload)]
    if dead:
        with connect() as db:
            db.executemany(
                "DELETE FROM push_subscriptions WHERE endpoint = ?", [(e,) for e in dead]
            )


# ---------- wording ----------


def _names(items: list[str]) -> str:
    if len(items) <= 2:
        return " and ".join(items)
    return ", ".join(items[:-1]) + ", and " + items[-1]


def results_from(players: list[tuple[str, str | None]]) -> str:
    """players: (name, date they went out, or None if they survived)."""
    survivors = [n for n, d in players if d is None]
    if not players:
        return "It's over."
    if not survivors:
        # Nobody survived, so every player has a date.
        last = max(d for _, d in players if d is not None)
        lasted = [n for n, d in players if d == last]
        return f"Nobody made it. {_names(lasted)} lasted longest."
    if len(survivors) == 1:
        return f"{survivors[0]} is the only survivor!"
    return f"Survivors: {_names(survivors)}."


def _fmt(d: str) -> str:
    x = date.fromisoformat(d)
    return f"{x:%b} {x.day}"
