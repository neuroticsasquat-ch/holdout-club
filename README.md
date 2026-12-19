# Holdout Club

A small PWA for keeping score on "avoid the thing" challenges with a group of people:
Whamageddon, the Little Drummer Boy Challenge, or anything else you can avoid for a set
stretch of days. Whoever runs into the thing is out; whoever lasts to the end survives.

- **Accounts:** email and password sign-up. New accounts must confirm their email before they can sign in. Forgot-password sends a one-hour reset link. Passwords are hashed with scrypt; sessions are HttpOnly cookies that last 90 days.
- **Email:** sent through [Resend](https://resend.com). Sign-up, resend and forgot-password give the same answer whether or not an account exists, so they can't be used to find out who has signed up.
- **Groups:** anyone signed in can start a group and becomes its owner. The owner shares a join link (`/join/<code>`); anyone who opens it makes an account (or signs in) and joins as a member. Owners can make a new link, which kills the old one.
- **Roles:** members keep score, add players and add or edit challenges. Owners can also rename or delete the group, remove players, members and challenges, and make other members owners. A group always keeps at least one owner.
- **Players:** everyone who joins is a player. You can also add players without accounts, like kids.
- **Challenges:** anyone can make one and play it alone. A challenge is either **yearly**, with start and end rules like "Black Friday" or "46 days before Easter" that the app works out for each year, or **one time**, with fixed dates. Presets: MLK Day, Super Bowl Sunday, Presidents' Day, Mardi Gras, Ash Wednesday, Good Friday, Easter, Mother's Day, Memorial Day, Father's Day, Labor Day, Thanksgiving and Black Friday, plus any calendar date, each with an offset in days. The form previews the next three years. Rules live in `app/dates.py`.
- **Built-in Christmas challenges:** every account starts in Little Drummer Boy, Whamageddon, Mariah and Darlene, from 12:01am on Black Friday through 11:59pm on Dec 24, every year. Leaving one stops it for future years; a quiet "Add back" link brings it back.
- **One result per person:** each player has one result per challenge per season. Being out of Whamageddon shows on every board that has Whamageddon.
- **Group boards:** a group picks which challenges its board shows (chosen at creation, more added later). Members who don't play one see a Join button, which puts them in it everywhere. Members can also hide themselves on one group's board ("Don't show me here") and keep playing elsewhere. Players without accounts (kids) belong to one group and play every challenge on its board.
- **Scoring:** mark someone out with a date and an optional note. The all-time tab ranks people by challenges survived, with total days lasted as the tiebreaker.
- **Notifications:** web push to every device someone turned notifications on for: when a player is out (to everyone who shares a board with them, and to them if someone else marked it), when a challenge starts (to its players), and when it ends (each board's results to its members; players on no board hear how they did). Start and end are checked every 5 minutes in `APP_TZ`, so a challenge starts at 12:01am on its first day and its results go out just after midnight following its last day. On iPhone and iPad, notifications only work after adding the app to the Home Screen (iOS 16.4 or later).
- **Live-ish updates:** the page polls a cheap version endpoint every 15 seconds and when it comes back to the foreground.

## Stack

- FastAPI + SQLite (stdlib `sqlite3`, WAL mode), one file: `app/main.py`
- Plain HTML/CSS/JS frontend in `app/static/`, no build step
- Service worker caches the app shell; API calls always hit the network

## Run locally

Local dev runs in Docker on the shared
[tbc-localdev-infra](https://github.com/tomboone/tbc-localdev-infra) stack, which must be
cloned at `~/projects/tbc-localdev-infra`. Traefik serves the app at https://holdoutclub.localhost.
Everything runs through [Task](https://taskfile.dev), inside the container:

```bash
task up          # start the shared infra and the app
task logs        # follow the logs; sign-up and reset links show up here
task test        # pytest (task test -- tests/test_api.py -k reset)
task lint        # ruff check
task format      # ruff format
task typecheck   # pyright
task build       # after a dependency or Dockerfile change
task down
```

Dependencies are managed with uv: `task deps:add -- <package>` (or `deps:add-dev`), then
`task build`. Run `pre-commit install` once; the hooks run lint, format, typecheck and tests in
the container, the same checks as CI.

Without `RESEND_API_KEY`, emails go to the log. For web push, put a key pair from `task keys` in
a `.env` file (see `.env.example`) and run `task up` again.

The database lives in `$DATA_DIR/holdout-club.db` (`/data`, the `data` volume, in the container).

## Configuration

| Variable | Default | |
| --- | --- | --- |
| `APP_URL` | `http://localhost:8000` | Public base URL, used in email links. Set it to your real domain. |
| `RESEND_API_KEY` | unset | Resend API key. Without it, emails are printed to the log instead of sent. |
| `MAIL_FROM` | `Holdout Club <onboarding@resend.dev>` | Sender. Use an address on a domain you've verified in Resend. |
| `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` | unset | Web push keys. Make a pair with `task keys`. Without them, notifications are only logged. |
| `VAPID_SUBJECT` | `mailto:admin@example.com` | A contact address push services can reach you at, as `mailto:you@yourdomain`. |
| `APP_TZ` | `America/New_York` | Time zone challenge days are counted in. |
| `DATA_DIR` | `./data` | Where `holdout-club.db` lives. `/data` in the container. |
| `COOKIE_SECURE` | `1` | Set to `0` only for local HTTP development. |

## Deploy on Coolify

1. In Coolify, add a new resource from this GitHub repo.
2. Pick **Docker Compose** as the build pack and set the Docker Compose location to `/docker-compose.prod.yml` (`docker-compose.yml` is the local dev one), or **Dockerfile** if you'd rather manage the volume yourself.
3. Set the domain on the `app` service, port `8000`.
4. If you use the Dockerfile build pack, add a persistent storage volume mounted at `/data`. The compose file already declares `holdout-club-data:/data`.
5. Add the environment variables `APP_URL`, `RESEND_API_KEY`, `MAIL_FROM`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT`. In Resend, verify the domain you send from first. Keep the VAPID keys the same between deploys, because changing them cuts off every device that turned notifications on.
6. Deploy. Health check: `GET /healthz`.

HTTPS matters: browsers only install a PWA and run the service worker over HTTPS, which Coolify's proxy handles.

## CI

`ci` runs the shared `neuroticsasquat-ch/workflows` callers: `python` (uv, ruff, pyright,
pytest) and `image` (builds the production image, checks it isn't root, runs
`.github/ci/smoke.sh`). Dependabot opens updates against `updates/dependencies`, and the
`dependencies` workflow merges them there and promotes the branch to `main` on Saturdays.

## Regenerating the icons

```bash
task icons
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
| POST | `/api/groups` | `{name, challenge_ids}` |
| GET / PATCH / DELETE | `/api/groups/{id}` | board, rename (owner), delete (owner) |
| GET | `/api/groups/{id}/version` | change counter for polling |
| POST | `/api/groups/{id}/invite` | new join link (owner) |
| GET | `/api/invites/{code}` | public: group name for the join page |
| POST | `/api/invites/{code}/join` | |
| PATCH / DELETE | `/api/groups/{id}/members/{uid}` | change role, remove, or leave |
| POST / PATCH / DELETE | `/api/groups/{id}/kids[/{kid}]` | players without accounts |
| POST / DELETE | `/api/groups/{id}/challenges[/{cid}]` | put a challenge on the board, or take it off (owner) |
| PUT | `/api/groups/{id}/challenges/{cid}/hidden` | `{hidden}`: don't show me on this board |
| GET | `/api/dates` | preset dates for rules |
| POST | `/api/dates/preview` | `{start, end}` rules; the next three seasons |
| POST / PUT / DELETE | `/api/challenges[/{cid}]` | make (optionally `group_id`), edit or delete your own |
| PUT | `/api/challenges/{cid}/play` | `{playing}`: join, or stop playing everywhere |
| PUT / DELETE | `/api/challenges/{cid}/{year}/results/{subject}` | `{date, note}`; subject is `u:<user id>` or `k:<kid id>` |
| GET | `/api/push/key` | VAPID public key |
| POST | `/api/push/subscriptions` | a `PushSubscription.toJSON()` |
| POST | `/api/push/unsubscribe` | `{endpoint}` |

## Known limits

- Log-in, sign-up and email sends are rate limited in memory (10 tries per IP per 5 minutes, 3 emails per address per hour), so the limits reset when the container restarts.
- Changing the email on an account isn't supported yet.
- The notification scheduler runs inside the web process, so run a single container (the default). Two copies would each send the start and end notifications.
- Set `COOKIE_SECURE=0` only for local HTTP development; leave it on in production.

- Lunar and religious holidays without a fixed rule (Lunar New Year, Passover, Hanukkah, Diwali) aren't presets yet. They'd need a holiday data library.
