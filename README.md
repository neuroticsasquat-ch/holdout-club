# Survive the Season

A small PWA for keeping score on "avoid the thing" challenges with a group of people:
Whamageddon, the Little Drummer Boy Challenge, or anything else you can avoid for a set
stretch of days. Whoever runs into the thing is out; whoever lasts to the end survives.

- **Accounts:** email and password sign-up. New accounts must confirm their email before they can sign in. Forgot-password sends a one-hour reset link. Passwords are hashed with scrypt; sessions are HttpOnly cookies that last 90 days.
- **Email:** sent through [Resend](https://resend.com). Sign-up, resend and forgot-password give the same answer whether or not an account exists, so they can't be used to find out who has signed up.
- **Groups:** anyone signed in can start a group and becomes its owner. The owner shares a join link (`/join/<code>`); anyone who opens it makes an account (or signs in) and joins as a member. Owners can make a new link, which kills the old one.
- **Roles:** members keep score, add players and add or edit challenges. Owners can also rename or delete the group, remove players, members and challenges, and make other members owners. A group always keeps at least one owner.
- **Players:** everyone who joins is a player. You can also add players without accounts, like kids.
- **Yearly challenges:** every account starts in the four Christmas song challenges (Little Drummer Boy, Wham!, Mariah Carey, Darlene Love). They run from 12:01am on Black Friday through 11:59pm on Dec 24 and restart on their own every year, no group needed. Anyone can remove one, and add it back later, from small links under "Your challenges". A person's result is theirs, so being out of Whamageddon shows in every group they're in. Players without accounts take part through their group. The catalog lives in `app/yearly.py`.
- **Group challenges:** groups can add their own challenges with any name, thing to avoid, dates and season label. Copying a season forward moves the dates a year, keeping a Black Friday start on next year's Black Friday.
- **Scoring:** mark someone out with a date and an optional note. The all-time tab ranks people by challenges survived, with total days lasted as the tiebreaker.
- **Seasons:** copy last season's challenges forward a year with one button.
- **Notifications:** web push to every device a member turned notifications on for: when someone in the group is out (not sent to whoever marked it), when a challenge starts, and when it ends, with who survived. Start and end are checked every 5 minutes in `APP_TZ`, so a challenge starts at 12:01am on its first day and its results go out just after midnight following its last day. On iPhone and iPad, notifications only work after adding the app to the Home Screen (iOS 16.4 or later).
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

## Configuration

| Variable | Default | |
| --- | --- | --- |
| `APP_URL` | `http://localhost:8000` | Public base URL, used in email links. Set it to your real domain. |
| `RESEND_API_KEY` | unset | Resend API key. Without it, emails are printed to the log instead of sent. |
| `MAIL_FROM` | `Survive the Season <onboarding@resend.dev>` | Sender. Use an address on a domain you've verified in Resend. |
| `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` | unset | Web push keys. Make a pair with `python scripts/make_vapid_keys.py`. Without them, notifications are only logged. |
| `VAPID_SUBJECT` | `mailto:admin@example.com` | A contact address push services can reach you at, as `mailto:you@yourdomain`. |
| `APP_TZ` | `America/New_York` | Time zone challenge days are counted in. |
| `DATA_DIR` | `./data` | Where `survive.db` lives. `/data` in the container. |
| `COOKIE_SECURE` | `1` | Set to `0` only for local HTTP development. |

## Deploy on Coolify

1. In Coolify, add a new resource from this GitHub repo.
2. Pick **Docker Compose** as the build pack (it uses `docker-compose.yml`), or **Dockerfile** if you'd rather manage the volume yourself.
3. Set the domain on the `app` service, port `8000`.
4. If you use the Dockerfile build pack, add a persistent storage volume mounted at `/data`. The compose file already declares `survive-data:/data`.
5. Add the environment variables `APP_URL`, `RESEND_API_KEY`, `MAIL_FROM`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT`. In Resend, verify the domain you send from first. Keep the VAPID keys the same between deploys, because changing them cuts off every device that turned notifications on.
6. Deploy. Health check: `GET /healthz`.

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
| POST | `/api/auth/signup` | `{email, name, password, next?}`; emails a confirmation link |
| POST | `/api/auth/verify` | `{token}` from the link; signs in |
| POST | `/api/auth/resend` | `{email}`; new confirmation link |
| POST | `/api/auth/forgot` | `{email}`; emails a reset link |
| POST | `/api/auth/reset` | `{token, password}`; signs out other devices |
| POST | `/api/auth/login` / `/api/auth/logout` | |
| GET / PATCH | `/api/me` | profile and group list |
| POST | `/api/me/password` | `{current, new}`; signs out other devices |
| POST | `/api/groups` | `{name}` |
| GET / PATCH / DELETE | `/api/groups/{id}` | state, rename (owner), delete (owner) |
| GET | `/api/groups/{id}/version` | change counter for polling |
| POST | `/api/groups/{id}/invite` | new join link (owner) |
| GET | `/api/invites/{code}` | public: group name for the join page |
| POST | `/api/invites/{code}/join` | |
| PATCH / DELETE | `/api/groups/{id}/members/{uid}` | change role, remove, or leave |
| POST / PATCH / DELETE | `/api/groups/{id}/people[/{pid}]` | |
| POST / PUT / DELETE | `/api/groups/{id}/challenges[/{cid}]` | |
| POST | `/api/groups/{id}/seasons/{season}/copy` | `{name}` of the new season |
| PUT / DELETE | `/api/groups/{id}/challenges/{cid}/outs/{pid}` | `{date, note}`; a new out notifies the group |
| PUT | `/api/yearly/{key}` | `{enrolled}`; remove a yearly challenge or add it back |
| PUT / DELETE | `/api/yearly/{key}/{year}/outs/{subject}` | `{date, note}`; subject is `u:<user id>` or `p:<player id>` |
| GET | `/api/push/key` | VAPID public key |
| POST | `/api/push/subscriptions` | a `PushSubscription.toJSON()` |
| POST | `/api/push/unsubscribe` | `{endpoint}` |

## Known limits

- Log-in, sign-up and email sends are rate limited in memory (10 tries per IP per 5 minutes, 3 emails per address per hour), so the limits reset when the container restarts.
- Changing the email on an account isn't supported yet.
- The notification scheduler runs inside the web process, so run a single container (the default). Two copies would each send the start and end notifications.
- Set `COOKIE_SECURE=0` only for local HTTP development; leave it on in production.
