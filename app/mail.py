"""Outgoing email through Resend (https://resend.com).

Set RESEND_API_KEY and MAIL_FROM in production. Without a key, emails are printed to the log
and kept in OUTBOX, which is what local development and the tests use.
"""

from __future__ import annotations

import html
import json
import logging
import os
import urllib.error
import urllib.request

log = logging.getLogger("survive.mail")
OUTBOX: list[dict] = []
RESEND_URL = "https://api.resend.com/emails"


class MailError(Exception):
    pass


def app_url() -> str:
    """Public base URL used in email links, e.g. https://survive.example.com."""
    return os.environ.get("APP_URL", "http://localhost:8000").rstrip("/")


def send(to: str, subject: str, text: str, button: tuple[str, str] | None = None) -> None:
    """Send a plain email with an optional call-to-action button (label, url)."""
    body_html = "".join(f"<p>{html.escape(p)}</p>" for p in text.split("\n\n"))
    if button:
        label, url = button
        body_html += (
            f'<p><a href="{html.escape(url)}" style="display:inline-block;padding:10px 16px;'
            f'background:#1f5130;color:#fff;border-radius:8px;text-decoration:none">{html.escape(label)}</a></p>'
            '<p style="color:#6b675e;font-size:13px">'
            f"Or paste this link into your browser: {html.escape(url)}</p>"
        )
        text = f"{text}\n\n{label}: {url}"
    message = {
        "from": os.environ.get("MAIL_FROM", "Survive the Season <onboarding@resend.dev>"),
        "to": [to],
        "subject": subject,
        "text": text,
        "html": (
            '<div style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;font-size:16px;'
            f'line-height:1.5;color:#1d1d1b">{body_html}</div>'
        ),
    }

    key = os.environ.get("RESEND_API_KEY")
    if not key:
        OUTBOX.append(message)
        log.warning(
            "RESEND_API_KEY not set; email to %s not sent.\nSubject: %s\n%s", to, subject, text
        )
        return

    req = urllib.request.Request(
        RESEND_URL,
        data=json.dumps(message).encode(),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "survive-the-season",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            res.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        log.error("Resend rejected email to %s: %s %s", to, e.code, detail)
        raise MailError(detail) from e
    except (urllib.error.URLError, TimeoutError) as e:
        log.error("Could not reach Resend: %s", e)
        raise MailError(str(e)) from e
