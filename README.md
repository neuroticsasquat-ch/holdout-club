# Survive the Season

A small PWA for keeping score on "avoid the thing" challenges with a group of people:
Whamageddon, the Little Drummer Boy Challenge, or anything else you can avoid for a set
stretch of days. Whoever runs into the thing is out; whoever lasts to the end survives.

- **Accounts:** email and password sign-up. Passwords are hashed with scrypt; sessions are HttpOnly cookies that last 90 days.
- **Groups:** anyone signed in can start a group and becomes its owner. The owner shares a join link (`/join/<code>`); anyone who opens it makes an account (or signs in) and joins as a member. Owners can make a new link, which kills the old one.
- **Roles:** members keep score, add players and add or edit challenges. Owners can also rename or delete the group, remove players, members and challenges, and make other members owners. A group always keeps at least one owner.
- **Players:** everyone who joins is a player. You can also add players without accounts, like kids.
- **Challenges:** a name, the thing to avoid, a start and end date, and a season label. A new group can start with the four Christmas song challenges (Little Drummer Boy, Wham!, Mariah Carey, Darlene Love), Dec 1 to Dec 24.
- **Scoring:** mark someone out with a date and an optional note. The all-time tab ranks people by challenges survived, with total days lasted as the tiebreaker.
- **Seasons:** copy last season's challenges forward a year with one button.
- **Live-ish updates:** the page polls a cheap version endpoint every 15 seconds and when it comes back to the foreground.

## Stack

- FastAPI + SQLite (stdlib `sqlite3`, WAL mode), one file: `app/main.py`
- Plain HTML/CSS/JS frontend in `app/static/`, no build step
- Service worker caches the app shell; API calls always hit the network

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
COOKIE_SECURE=0 uvicorn app.main:app --reload
pytest
```

The database lives in `$DATA_DIR/survive.db` (default `./data`).

## Deploy on Coolify

1. In Coolify, add a new resource from this GitHub repo.
2. Pick **Docker Compose** as the build pack (it uses `docker-compose.yml`), or **Dockerfile** if you'd rather manage the volume yourself.
3. Set the domain on the `app` service, port `8000`.
4. If you use the Dockerfile build pack, add a persistent storage volume mounted at `/data`. The compose file already declares `survive-data:/data`.
5. Deploy. Health check: `GET /healthz`.

HTTPS matters: browsers only install a PWA and run the service worker over HTTPS, which Coolify's proxy handles.

## Regenerating the icons

```bash
python scripts/make_icons.py app/static
```

## API

All routes return the group's full state after the change.

Writes must send `Content-Type: application/json`; with `SameSite=Lax` cookies that blocks cross-site form posts.

| Method | Path | |
| --- | --- | --- |
| POST | `/api/auth/signup` | `{email, name, password}` |
| POST | `/api/auth/login` / `/api/auth/logout` | |
| GET / PATCH | `/api/me` | profile and group list |
| POST | `/api/me/password` | `{current, new}`; signs out other devices |
| POST | `/api/groups` | `{name, template?: "xmas"}` |
| GET / PATCH / DELETE | `/api/groups/{id}` | state, rename (owner), delete (owner) |
| GET | `/api/groups/{id}/version` | change counter for polling |
| POST | `/api/groups/{id}/invite` | new join link (owner) |
| GET | `/api/invites/{code}` | public: group name for the join page |
| POST | `/api/invites/{code}/join` | |
| PATCH / DELETE | `/api/groups/{id}/members/{uid}` | change role, remove, or leave |
| POST / PATCH / DELETE | `/api/groups/{id}/people[/{pid}]` | |
| POST / PUT / DELETE | `/api/groups/{id}/challenges[/{cid}]` | |
| POST | `/api/groups/{id}/seasons/{season}/copy` | `{name}` of the new season |
| PUT / DELETE | `/api/groups/{id}/challenges/{cid}/outs/{pid}` | `{date, note}` |

## Known limits

- No password reset or email verification yet, because the app doesn't send email. A forgotten password needs a manual reset in the database for now.
- Log-in and sign-up are rate limited per IP in memory, so the limit resets when the container restarts.
- Set `COOKIE_SECURE=0` only for local HTTP development; leave it on in production.
