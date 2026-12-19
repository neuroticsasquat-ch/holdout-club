# Survive the Season

A small PWA for keeping score on "avoid the thing" challenges with a group of people:
Whamageddon, the Little Drummer Boy Challenge, or anything else you can avoid for a set
stretch of days. Whoever runs into the thing is out; whoever lasts to the end survives.

- **Groups:** anyone can start a group and gets a private link (`/g/<code>`). Anyone with the link can keep score, so share it only with your people.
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
uvicorn app.main:app --reload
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

| Method | Path | |
| --- | --- | --- |
| POST | `/api/groups` | `{name, template?: "xmas"}` |
| GET | `/api/groups/{code}` | full state |
| GET | `/api/groups/{code}/version` | change counter for polling |
| PATCH | `/api/groups/{code}` | rename |
| POST / PATCH / DELETE | `/api/groups/{code}/people[/{id}]` | |
| POST / PUT / DELETE | `/api/groups/{code}/challenges[/{id}]` | |
| POST | `/api/groups/{code}/seasons/{season}/copy` | `{name}` of the new season |
| PUT / DELETE | `/api/groups/{code}/challenges/{cid}/outs/{pid}` | `{date, note}` |

## Known limits

- No accounts: the group link is the key. Anyone who has it can edit.
- No rate limiting on group creation. Put it behind Coolify's basic auth or add a limit if you open it to the public.
