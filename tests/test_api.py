import importlib
import re
import time
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def make_client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("COOKIE_SECURE", "0")
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.delenv("VAPID_PRIVATE_KEY", raising=False)
    monkeypatch.delenv("VAPID_PUBLIC_KEY", raising=False)
    monkeypatch.setenv("DISABLE_SCHEDULER", "1")
    monkeypatch.setenv("APP_URL", "https://holdoutclub.test")
    import app.auth as auth
    import app.challenges as challenges
    import app.mail as mail
    import app.main as main
    import app.push as push

    importlib.reload(auth)
    importlib.reload(mail)
    importlib.reload(push)
    importlib.reload(challenges)
    importlib.reload(main)
    mail.OUTBOX.clear()
    push.SENT.clear()
    clients = []

    def make():
        c = TestClient(main.app)
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


def outbox():
    import app.mail as mail

    return mail.OUTBOX


def link_token(msg, kind):
    m = re.search(rf"https://holdoutclub\.test/{kind}\?token=([A-Za-z0-9_-]+)", msg["text"])
    assert m, msg["text"]
    return m.group(1)


def signup(c, email, name="Someone", password="correct horse"):
    """Sign up and confirm the email, leaving the client signed in."""
    r = c.post("/api/auth/signup", json={"email": email, "name": name, "password": password})
    assert r.status_code == 202, r.text
    token = link_token(outbox()[-1], "verify")
    r = c.post("/api/auth/verify", json={"token": token})
    assert r.status_code == 200, r.text
    return r.json()


def test_signup_login_logout(make_client):
    c = make_client()
    assert c.get("/api/me").status_code == 401
    me = signup(c, "Tom@Example.com", "Tom")
    assert me["email"] == "tom@example.com"
    assert c.get("/api/me").json()["name"] == "Tom"

    # Signing up again with a confirmed email doesn't reveal the account; it emails a reset link
    # instead.
    r = c.post(
        "/api/auth/signup", json={"email": "tom@example.com", "name": "X", "password": "whatever1"}
    )
    assert r.status_code == 202
    assert "/reset?token=" in outbox()[-1]["text"]
    c.post("/api/auth/logout", json={})
    assert c.get("/api/me").status_code == 401

    assert (
        c.post("/api/auth/login", json={"email": "tom@example.com", "password": "nope"}).status_code
        == 401
    )
    assert (
        c.post(
            "/api/auth/login", json={"email": "TOM@example.com", "password": "correct horse"}
        ).status_code
        == 200
    )
    assert c.get("/api/me").status_code == 200


def test_short_password_rejected(make_client):
    c = make_client()
    r = c.post("/api/auth/signup", json={"email": "a@b.co", "name": "A", "password": "short"})
    assert r.status_code == 422


def test_password_change_signs_out_other_devices(make_client):
    phone, laptop = make_client(), make_client()
    signup(phone, "t@example.com")
    laptop.post("/api/auth/login", json={"email": "t@example.com", "password": "correct horse"})
    assert (
        phone.post("/api/me/password", json={"current": "wrong", "new": "new password"}).status_code
        == 403
    )
    assert (
        phone.post(
            "/api/me/password", json={"current": "correct horse", "new": "new password"}
        ).status_code
        == 200
    )
    assert phone.get("/api/me").status_code == 200
    assert laptop.get("/api/me").status_code == 401


def test_writes_must_be_json(make_client):
    c = make_client()
    r = c.post("/api/auth/signup", data={"email": "a@b.co", "name": "A", "password": "longenough"})
    assert r.status_code == 415


def test_frontend_routes(make_client):
    c = make_client()
    assert "Holdout Club" in c.get("/").text
    assert c.get("/g/anything").status_code == 200
    assert c.get("/join/anything").status_code == 200
    assert c.get("/verify?token=abc").status_code == 200
    assert c.get("/reset?token=abc").status_code == 200
    assert (
        c.get("/manifest.webmanifest")
        .headers["content-type"]
        .startswith("application/manifest+json")
    )
    assert c.get("/sw.js").status_code == 200


def test_unconfirmed_account_cannot_sign_in(make_client):
    c = make_client()
    r = c.post(
        "/api/auth/signup",
        json={"email": "new@example.com", "name": "New", "password": "longenough"},
    )
    assert r.status_code == 202 and c.get("/api/me").status_code == 401
    assert outbox()[-1]["to"] == ["new@example.com"]
    r = c.post("/api/auth/login", json={"email": "new@example.com", "password": "longenough"})
    assert r.status_code == 403 and r.json()["detail"] == "unconfirmed"

    # Resend issues a fresh link and the old one stops working.
    old = link_token(outbox()[-1], "verify")
    assert c.post("/api/auth/resend", json={"email": "new@example.com"}).status_code == 202
    new = link_token(outbox()[-1], "verify")
    assert c.post("/api/auth/verify", json={"token": old}).status_code == 400
    assert c.post("/api/auth/verify", json={"token": new}).status_code == 200
    # Links are single use.
    assert c.post("/api/auth/verify", json={"token": new}).status_code == 400
    assert (
        c.post(
            "/api/auth/login", json={"email": "new@example.com", "password": "longenough"}
        ).status_code
        == 200
    )


def test_confirm_link_returns_to_invite(make_client):
    owner, guest = make_client(), make_client()
    signup(owner, "o@example.com", "Owner")
    code = owner.post("/api/groups", json={"name": "Fam"}).json()["invite_code"]
    guest.post(
        "/api/auth/signup",
        json={
            "email": "g@example.com",
            "name": "Guest",
            "password": "longenough",
            "next": f"/join/{code}",
        },
    )
    r = guest.post("/api/auth/verify", json={"token": link_token(outbox()[-1], "verify")}).json()
    assert r["next"] == f"/join/{code}"
    # Anything that isn't an app path is dropped.
    guest.post(
        "/api/auth/signup",
        json={
            "email": "h@example.com",
            "name": "H",
            "password": "longenough",
            "next": "https://evil.example",
        },
    )
    assert (
        guest.post("/api/auth/verify", json={"token": link_token(outbox()[-1], "verify")}).json()[
            "next"
        ]
        is None
    )


def test_password_reset(make_client):
    phone, laptop = make_client(), make_client()
    signup(phone, "t@example.com")
    laptop.post("/api/auth/login", json={"email": "t@example.com", "password": "correct horse"})

    n = len(outbox())
    assert laptop.post("/api/auth/forgot", json={"email": "nobody@example.com"}).status_code == 202
    assert len(outbox()) == n  # no email for unknown addresses, same answer
    assert laptop.post("/api/auth/forgot", json={"email": "t@example.com"}).status_code == 202
    token = link_token(outbox()[-1], "reset")

    assert (
        laptop.post("/api/auth/reset", json={"token": token, "password": "short"}).status_code
        == 422
    )
    assert (
        laptop.post(
            "/api/auth/reset", json={"token": token, "password": "brand new pass"}
        ).status_code
        == 200
    )
    assert (
        laptop.post(
            "/api/auth/reset", json={"token": token, "password": "another one!"}
        ).status_code
        == 400
    )
    assert phone.get("/api/me").status_code == 401  # other devices signed out
    assert laptop.get("/api/me").status_code == 200
    assert (
        phone.post(
            "/api/auth/login", json={"email": "t@example.com", "password": "brand new pass"}
        ).status_code
        == 200
    )


def test_email_rate_limit(make_client):
    c = make_client()
    for _ in range(3):
        assert c.post("/api/auth/forgot", json={"email": "x@example.com"}).status_code == 202
    assert c.post("/api/auth/forgot", json={"email": "x@example.com"}).status_code == 429


def test_resend_failure_rolls_back_signup(make_client, monkeypatch):
    import app.mail as mail

    def boom(*a, **k):
        raise mail.MailError("down")

    real_send = mail.send
    monkeypatch.setattr(mail, "send", boom)
    c = make_client()
    r = c.post(
        "/api/auth/signup", json={"email": "z@example.com", "name": "Z", "password": "longenough"}
    )
    assert r.status_code == 502
    monkeypatch.setattr(mail, "send", real_send)
    # The account wasn't half-created, so signing up again works normally.
    assert (
        c.post(
            "/api/auth/signup",
            json={"email": "z@example.com", "name": "Z", "password": "longenough"},
        ).status_code
        == 202
    )


# ---------- helpers for challenges ----------


def subscribe(c, n):
    r = c.post(
        "/api/push/subscriptions",
        json={
            "endpoint": f"https://push.example/{n}",
            "keys": {"p256dh": "k" * 20, "auth": "a" * 10},
        },
    )
    assert r.status_code == 201, r.text


@pytest.fixture()
def on(monkeypatch):
    """Set "today" for the app: on(date(2026, 12, 10)).

    Groups made from then on are created that day too: a board hides the seasons before the one
    its group was created in, so a real creation time would hide 2026 once that season is over.
    """
    import app.challenges as challenges
    import app.main as main
    import app.push as push

    def set_today(d):
        noon = datetime(d.year, d.month, d.day, 12, tzinfo=push.app_tz())
        # Shifted, not frozen: members and kids are listed in the order they were added.
        shift = noon.timestamp() - time.time()
        monkeypatch.setattr(challenges, "today", lambda: d)
        monkeypatch.setattr(main, "time", SimpleNamespace(time=lambda: time.time() + shift))

    set_today(date(2026, 12, 10))
    return set_today


def yearly(start=("black_friday", 0), end=("date:12-24", 0), name="Custom", **kw):
    return {
        "name": name,
        "recurring": True,
        "start": {"anchor": start[0], "offset": start[1]},
        "end": {"anchor": end[0], "offset": end[1]},
        **kw,
    }


def inst(state, cid, year):
    return next(i for i in state["instances"] if i["challenge_id"] == cid and i["year"] == year)


def player(i, subject):
    return next((p for p in i["players"] if p["subject"] == subject), None)


# ---------- dates ----------


def test_floating_dates():
    from app import dates

    assert dates.easter(2024) == date(2024, 3, 31)
    assert dates.easter(2025) == date(2025, 4, 20)
    assert dates.easter(2026) == date(2026, 4, 5)
    assert dates.easter(2038) == date(2038, 4, 25)
    assert dates.resolve("thanksgiving", 0, 2026) == date(2026, 11, 26)
    assert dates.resolve("black_friday", 0, 2028) == date(2028, 11, 24)
    assert dates.resolve("mothers_day", 0, 2026) == date(2026, 5, 10)
    assert dates.resolve("fathers_day", 0, 2026) == date(2026, 6, 21)
    assert dates.resolve("memorial_day", 0, 2026) == date(2026, 5, 25)
    assert dates.resolve("labor_day", 0, 2026) == date(2026, 9, 7)
    assert dates.resolve("mlk_day", 0, 2027) == date(2027, 1, 18)
    assert dates.resolve("presidents_day", 0, 2027) == date(2027, 2, 15)
    assert dates.resolve("super_bowl", 0, 2027) == date(2027, 2, 14)
    assert dates.resolve("mardi_gras", 0, 2026) == date(2026, 2, 17)
    assert dates.resolve("good_friday", 0, 2026) == date(2026, 4, 3)
    assert dates.resolve("date:02-29", 0, 2027) == date(2027, 2, 28)
    assert dates.resolve("thanksgiving", -3, 2026) == date(2026, 11, 23)
    # An end before the start rolls into the next year.
    assert dates.window("date:12-20", 0, "date:01-06", 0, 2026) == (
        date(2026, 12, 20),
        date(2027, 1, 6),
    )
    assert not dates.valid_anchor("date:13-01") and not dates.valid_anchor("nope")
    assert dates.describe("thanksgiving", 1) == "1 day after Thanksgiving"


def test_date_options_and_preview(make_client, on):
    c = make_client()
    keys = [a["key"] for a in c.get("/api/dates").json()["anchors"]]
    assert {"easter", "thanksgiving", "black_friday", "super_bowl", "mothers_day"} <= set(keys)
    r = c.post(
        "/api/dates/preview",
        json={
            "start": {"anchor": "easter", "offset": -46},
            "end": {"anchor": "easter", "offset": -1},
        },
    ).json()
    assert r["seasons"][0] == {"year": 2026, "start": "2026-02-18", "end": "2026-04-04"}
    assert len(r["seasons"]) == 3
    assert (
        c.post(
            "/api/dates/preview",
            json={"start": {"anchor": "date:13-40"}, "end": {"anchor": "easter"}},
        ).status_code
        == 422
    )


# ---------- built-ins and playing alone ----------


def test_new_accounts_play_the_four_christmas_challenges(make_client, on):
    c = make_client()
    me = signup(c, "t@example.com", "Tom")
    assert [x["id"] for x in me["challenges"]] == ["ldb", "wham", "mariah", "darlene"]
    assert all(
        x["playing"] and x["builtin"] and x["current"]["out"] is None for x in me["challenges"]
    )
    assert {(x["current"]["start"], x["current"]["end"]) for x in me["challenges"]} == {
        ("2026-11-27", "2026-12-24")
    }
    assert me["builtins_left"] == []


def test_built_ins_restart_every_year(make_client, on):
    c = make_client()
    signup(c, "t@example.com")
    on(date(2027, 1, 5))  # 2026 is over, so the next one shows as upcoming
    cur = next(x for x in c.get("/api/me").json()["challenges"] if x["id"] == "wham")["current"]
    assert (cur["year"], cur["start"]) == (2027, "2027-11-26")


def test_solo_out_and_undo(make_client, on):
    c = make_client()
    me = signup(c, "t@example.com", "Tom")
    subj = me["subject"]
    assert (
        c.put(
            f"/api/challenges/wham/2026/results/{subj}",
            json={"date": "2026-12-03", "note": "Target"},
        ).status_code
        == 200
    )
    wham = next(x for x in c.get("/api/me").json()["challenges"] if x["id"] == "wham")
    assert wham["current"]["out"] == {"date": "2026-12-03", "note": "Target"}
    assert (
        c.put(f"/api/challenges/wham/2026/results/{subj}", json={"date": "2026-11-20"}).status_code
        == 422
    )
    assert (
        c.put(f"/api/challenges/wham/2031/results/{subj}", json={"date": "2031-12-03"}).status_code
        == 404
    )
    c.delete(f"/api/challenges/wham/2026/results/{subj}")
    assert (
        next(x for x in c.get("/api/me").json()["challenges"] if x["id"] == "wham")["current"][
            "out"
        ]
        is None
    )


def test_leave_and_add_back_a_built_in(make_client, on):
    c = make_client()
    me = signup(c, "t@example.com")
    r = c.put("/api/challenges/ldb/play", json={"playing": False}).json()
    assert "ldb" not in [x["id"] for x in r["challenges"]]
    assert [x["id"] for x in r["builtins_left"]] == ["ldb"]
    assert (
        c.put(
            f"/api/challenges/ldb/2026/results/{me['subject']}", json={"date": "2026-12-03"}
        ).status_code
        == 409
    )
    r = c.put("/api/challenges/ldb/play", json={"playing": True}).json()
    assert "ldb" in [x["id"] for x in r["challenges"]] and r["builtins_left"] == []


def test_create_yearly_challenge_with_floating_dates(make_client, on):
    c = make_client()
    signup(c, "t@example.com")
    r = c.post(
        "/api/challenges",
        json=yearly(("easter", -46), ("easter", -1), name="Lent chocolate", thing="Chocolate"),
    )
    assert r.status_code == 201, r.text
    mine = next(x for x in r.json()["challenges"] if x["name"] == "Lent chocolate")
    assert mine["mine"] and mine["playing"] and mine["recurring"]
    assert mine["rule"] == "Every year, 46 days before Easter through 1 day before Easter"
    # Created in December 2026: this year's Lent is over, so it starts with 2027's.
    assert (mine["current"]["year"], mine["current"]["start"], mine["current"]["end"]) == (
        2027,
        "2027-02-10",
        "2027-03-27",
    )


def test_new_challenge_starts_with_the_season_running_over_new_year(make_client, on):
    c = make_client()
    signup(c, "t@example.com")
    on(date(2027, 1, 2))
    new_year = yearly(("date:12-20", 0), ("date:01-06", 0))
    cid = c.post("/api/challenges", json=new_year).json()["id"]
    mine = next(x for x in c.get("/api/me").json()["challenges"] if x["id"] == cid)
    assert (mine["current"]["year"], mine["current"]["start"], mine["current"]["end"]) == (
        2026,
        "2026-12-20",
        "2027-01-06",
    )


def test_one_time_challenge_and_editing(make_client, on):
    tom, jeanne = make_client(), make_client()
    signup(tom, "t@example.com")
    signup(jeanne, "j@example.com")
    r = tom.post(
        "/api/challenges",
        json={
            "name": "Dry January",
            "recurring": False,
            "start_date": "2027-01-01",
            "end_date": "2027-01-31",
        },
    )
    cid = r.json()["id"]
    one = next(x for x in r.json()["challenges"] if x["id"] == cid)
    assert one["rule"] == "One time" and one["current"]["start"] == "2027-01-01"
    bad = {"name": "x", "recurring": False, "start_date": "2027-02-01", "end_date": "2027-01-01"}
    assert tom.post("/api/challenges", json=bad).status_code == 422
    assert tom.post("/api/challenges", json={"name": "x", "recurring": True}).status_code == 422
    # Only the maker can edit or delete it, and others can't even see it until it's on a shared
    # board.
    assert (
        jeanne.put(f"/api/challenges/{cid}", json={**bad, "end_date": "2027-03-01"}).status_code
        == 403
    )
    assert jeanne.put(f"/api/challenges/{cid}/play", json={"playing": True}).status_code == 404
    assert jeanne.delete(f"/api/challenges/{cid}").status_code == 403
    assert (
        tom.put(
            f"/api/challenges/{cid}",
            json={
                "name": "Dryer January",
                "recurring": False,
                "start_date": "2027-01-01",
                "end_date": "2027-01-31",
            },
        ).status_code
        == 200
    )
    assert (
        tom.put("/api/challenges/wham", json=yearly()).status_code == 403
    )  # built-ins can't be edited
    assert tom.delete(f"/api/challenges/{cid}").status_code == 200


# ---------- groups ----------


def test_group_invite_and_roles(make_client, on):
    tom, jeanne, stranger = make_client(), make_client(), make_client()
    signup(tom, "tom@example.com", "Tom")
    signup(jeanne, "j@example.com", "Jeanne")
    signup(stranger, "s@example.com", "Stranger")
    g = tom.post("/api/groups", json={"name": "Boones", "challenge_ids": ["wham"]}).json()
    gid, code = g["id"], g["invite_code"]
    assert g["role"] == "owner" and [c["id"] for c in g["challenges"]] == ["wham"]
    assert stranger.get(f"/api/groups/{gid}").status_code == 404
    assert jeanne.get(f"/api/invites/{code}").json() == {"name": "Boones"}
    s = jeanne.post(f"/api/invites/{code}/join", json={}).json()
    assert s["role"] == "member" and len(s["members"]) == 2
    assert len(jeanne.post(f"/api/invites/{code}/join", json={}).json()["members"]) == 2

    assert jeanne.patch(f"/api/groups/{gid}", json={"name": "Mine"}).status_code == 403
    assert jeanne.post(f"/api/groups/{gid}/invite", json={}).status_code == 403
    assert jeanne.delete(f"/api/groups/{gid}/challenges/wham").status_code == 403
    new = tom.post(f"/api/groups/{gid}/invite", json={}).json()["invite_code"]
    assert new != code and stranger.post(f"/api/invites/{code}/join", json={}).status_code == 404

    tom_id = tom.get("/api/me").json()["id"]
    assert (
        tom.patch(f"/api/groups/{gid}/members/{tom_id}", json={"role": "member"}).status_code == 409
    )
    assert tom.delete(f"/api/groups/{gid}/members/{tom_id}").status_code == 409
    jid = jeanne.get("/api/me").json()["id"]
    assert (
        tom.patch(f"/api/groups/{gid}/members/{jid}", json={"role": "owner"}).json()["members"][1][
            "role"
        ]
        == "owner"
    )
    assert tom.delete(f"/api/groups/{gid}/members/{tom_id}").json() == {"left": True}
    assert tom.get(f"/api/groups/{gid}").status_code == 404


def test_group_only_shows_chosen_challenges(make_client, on):
    tom = make_client()
    signup(tom, "t@example.com")
    g = tom.post("/api/groups", json={"name": "Fam", "challenge_ids": ["wham", "mariah"]}).json()
    assert {c["id"] for c in g["challenges"]} == {"wham", "mariah"}
    assert {i["challenge_id"] for i in g["instances"]} == {"wham", "mariah"}
    assert {c["id"] for c in g["addable"]} == {"ldb", "darlene"}
    # You can only put challenges you play or made on a board.
    other = make_client()
    signup(other, "o@example.com")
    cid = other.post("/api/challenges", json=yearly(name="Theirs")).json()["id"]
    assert tom.post("/api/groups", json={"name": "X", "challenge_ids": [cid]}).status_code == 404
    assert (
        tom.post(f"/api/groups/{g['id']}/challenges", json={"challenge_id": cid}).status_code == 404
    )
    tom.post(f"/api/groups/{g['id']}/challenges", json={"challenge_id": "ldb"})
    assert "ldb" in {c["id"] for c in tom.get(f"/api/groups/{g['id']}").json()["challenges"]}


def test_one_result_shows_on_every_board(make_client, on):
    tom, jeanne = make_client(), make_client()
    tid = signup(tom, "t@example.com", "Tom")["id"]
    signup(jeanne, "j@example.com", "Jeanne")
    fam = tom.post("/api/groups", json={"name": "Fam", "challenge_ids": ["mariah"]}).json()
    work = tom.post("/api/groups", json={"name": "Work", "challenge_ids": ["mariah"]}).json()
    jeanne.post(f"/api/invites/{fam['invite_code']}/join", json={})
    assert (
        jeanne.put(
            f"/api/challenges/mariah/2026/results/u:{tid}", json={"date": "2026-12-05"}
        ).status_code
        == 200
    )
    for gid in (fam["id"], work["id"]):
        i = inst(tom.get(f"/api/groups/{gid}").json(), "mariah", 2026)
        p = player(i, f"u:{tid}")
        assert p is not None
        assert p["out"]["date"] == "2026-12-05"
    me = next(x for x in tom.get("/api/me").json()["challenges"] if x["id"] == "mariah")
    assert me["current"]["out"]["date"] == "2026-12-05"


def test_join_from_a_board_and_hide_on_one_board(make_client, on):
    tom, jeanne = make_client(), make_client()
    signup(tom, "t@example.com", "Tom")
    jid = signup(jeanne, "j@example.com", "Jeanne")["id"]
    jeanne.put("/api/challenges/ldb/play", json={"playing": False})
    fam = tom.post("/api/groups", json={"name": "Fam", "challenge_ids": ["ldb", "wham"]}).json()
    work = tom.post("/api/groups", json={"name": "Work", "challenge_ids": ["wham"]}).json()
    jeanne.post(f"/api/invites/{fam['invite_code']}/join", json={})
    jeanne.post(f"/api/invites/{work['invite_code']}/join", json={})

    s = jeanne.get(f"/api/groups/{fam['id']}").json()
    ldb = next(c for c in s["challenges"] if c["id"] == "ldb")
    assert ldb["playing"] is False and player(inst(s, "ldb", 2026), f"u:{jid}") is None
    # Jeanne can't be marked in a challenge she isn't playing.
    assert (
        tom.put(
            f"/api/challenges/ldb/2026/results/u:{jid}", json={"date": "2026-12-03"}
        ).status_code
        == 409
    )
    # Joining from the board puts her in it everywhere.
    jeanne.put("/api/challenges/ldb/play", json={"playing": True})
    assert (
        player(inst(tom.get(f"/api/groups/{fam['id']}").json(), "ldb", 2026), f"u:{jid}")
        is not None
    )
    assert "ldb" in [x["id"] for x in jeanne.get("/api/me").json()["challenges"]]

    # Hiding on Work keeps her on Fam's board and still playing.
    jeanne.put(f"/api/groups/{work['id']}/challenges/wham/hidden", json={"hidden": True})
    assert (
        player(inst(tom.get(f"/api/groups/{work['id']}").json(), "wham", 2026), f"u:{jid}") is None
    )
    assert (
        player(inst(tom.get(f"/api/groups/{fam['id']}").json(), "wham", 2026), f"u:{jid}")
        is not None
    )
    assert (
        next(
            c
            for c in jeanne.get(f"/api/groups/{work['id']}").json()["challenges"]
            if c["id"] == "wham"
        )["hidden"]
        is True
    )


def test_kids_play_their_groups_challenges(make_client, on):
    tom, stranger = make_client(), make_client()
    signup(tom, "t@example.com", "Tom")
    signup(stranger, "s@example.com")
    g = tom.post("/api/groups", json={"name": "Fam", "challenge_ids": ["wham"]}).json()
    g = tom.post(f"/api/groups/{g['id']}/kids", json={"name": "Kiddo"}).json()
    kid = g["kids"][0]["id"]
    assert player(inst(g, "wham", 2026), f"k:{kid}") is not None
    assert (
        tom.put(
            f"/api/challenges/wham/2026/results/k:{kid}", json={"date": "2026-12-06"}
        ).status_code
        == 200
    )
    assert (
        stranger.put(
            f"/api/challenges/wham/2026/results/k:{kid}", json={"date": "2026-12-06"}
        ).status_code
        == 404
    )
    g = tom.delete(f"/api/groups/{g['id']}/kids/{kid}").json()
    assert g["kids"] == []


def test_group_challenge_created_on_the_board(make_client, on):
    tom, jeanne = make_client(), make_client()
    signup(tom, "t@example.com", "Tom")
    jid = signup(jeanne, "j@example.com", "Jeanne")["id"]
    g = tom.post("/api/groups", json={"name": "Fam"}).json()
    jeanne.post(f"/api/invites/{g['invite_code']}/join", json={})
    cid = jeanne.post(
        "/api/challenges",
        json=yearly(
            ("thanksgiving", 0), ("thanksgiving", 0), name="No politics at dinner", group_id=g["id"]
        ),
    ).json()["id"]
    s = tom.get(f"/api/groups/{g['id']}").json()
    ch = next(c for c in s["challenges"] if c["id"] == cid)
    assert ch["playing"] is False and ch["mine"] is False  # Tom sees a Join button
    assert [p["subject"] for p in inst(s, cid, 2027)["players"]] == [f"u:{jid}"]


def board_years(c, challenge_id):
    """The seasons of a challenge on the board of a group created now."""
    r = c.post("/api/groups", json={"name": "Fam", "challenge_ids": [challenge_id]})
    assert r.status_code == 201, r.text
    return [i["year"] for i in r.json()["instances"]]


def test_new_group_starts_with_the_season_running_over_new_year(make_client, on):
    c = make_client()
    signup(c, "t@example.com")
    new_year = yearly(("date:12-20", 0), ("date:01-06", 0))
    cid = c.post("/api/challenges", json=new_year).json()["id"]
    on(date(2027, 1, 2))
    assert board_years(c, cid) == [2026]
    on(date(2027, 1, 6))  # its last day
    assert board_years(c, cid) == [2026]
    on(date(2027, 1, 7))  # over before the group existed
    assert board_years(c, cid) == [2027]


def test_new_group_keeps_a_season_that_ended_earlier_that_year(make_client, on):
    c = make_client()
    signup(c, "t@example.com")
    on(date(2026, 12, 28))
    assert 2026 in board_years(c, "wham")


# ---------- notifications ----------


def test_out_notifies_people_who_share_a_board(make_client, on):
    import app.push as push

    tom, jeanne, outsider = make_client(), make_client(), make_client()
    tid = signup(tom, "t@example.com", "Tom")["id"]
    jid = signup(jeanne, "j@example.com", "Jeanne")["id"]
    signup(outsider, "o@example.com", "Outsider")
    g = tom.post("/api/groups", json={"name": "Fam", "challenge_ids": ["wham"]}).json()
    jeanne.post(f"/api/invites/{g['invite_code']}/join", json={})
    for i, c in enumerate((tom, jeanne, outsider)):
        subscribe(c, i)
    tom.put(
        f"/api/challenges/wham/2026/results/u:{tid}", json={"date": "2026-12-03", "note": "Target"}
    )
    assert [n["user_id"] for n in push.SENT] == [jid]
    assert (
        push.SENT[0]["title"] == "Tom is out of Whamageddon"
        and "Dec 3 (Target)" in push.SENT[0]["body"]
    )
    tom.put(f"/api/challenges/wham/2026/results/u:{tid}", json={"date": "2026-12-04"})
    assert len(push.SENT) == 1  # editing doesn't notify again
    # Someone marked by another player hears about it themselves.
    jeanne.put(f"/api/challenges/wham/2026/results/u:{jid}", json={"date": "2026-12-05"})
    push.SENT.clear()
    jeanne.delete(f"/api/challenges/wham/2026/results/u:{jid}")
    tom.put(f"/api/challenges/wham/2026/results/u:{jid}", json={"date": "2026-12-05"})
    assert [n["user_id"] for n in push.SENT] == [jid]


def test_start_and_end_notifications(make_client, on):
    import app.challenges as challenges
    import app.push as push

    on(date(2026, 11, 1))
    tom, jeanne, solo = make_client(), make_client(), make_client()
    tid = signup(tom, "t@example.com", "Tom")["id"]
    signup(jeanne, "j@example.com", "Jeanne")
    signup(solo, "s@example.com", "Solo")
    g = tom.post("/api/groups", json={"name": "Fam", "challenge_ids": ["wham"]}).json()
    jeanne.post(f"/api/invites/{g['invite_code']}/join", json={})
    solo.put("/api/challenges/darlene/play", json={"playing": False})
    for i, c in enumerate((tom, jeanne, solo)):
        subscribe(c, i)
    tz = push.app_tz()

    challenges.run_schedule(datetime(2026, 11, 26, 23, 0, tzinfo=tz))
    assert push.SENT == []
    challenges.run_schedule(datetime(2026, 11, 27, 0, 5, tzinfo=tz))
    assert len([n for n in push.SENT if n["title"] == "Darlene Challenge has started"]) == 2
    assert len(push.SENT) == 3 * 4 - 1
    push.SENT.clear()
    challenges.run_schedule(datetime(2026, 11, 27, 9, 0, tzinfo=tz))
    assert push.SENT == []

    on(date(2026, 12, 10))
    tom.put(f"/api/challenges/wham/2026/results/u:{tid}", json={"date": "2026-12-02"})
    push.SENT.clear()
    challenges.run_schedule(datetime(2026, 12, 24, 23, 58, tzinfo=tz))
    assert push.SENT == []
    challenges.run_schedule(datetime(2026, 12, 25, 0, 3, tzinfo=tz))
    wham = sorted(n["body"] for n in push.SENT if n["title"] == "Whamageddon is over")
    # Tom and Jeanne see Fam's board results; Solo isn't on a board with Wham and hears how they
    # did.
    assert wham == [
        "Jeanne is the only survivor!",
        "Jeanne is the only survivor!",
        "You made it! 🏆",
    ]


def test_late_first_deploy_does_not_announce_old_starts(make_client, on):
    import app.challenges as challenges
    import app.push as push

    c = make_client()
    signup(c, "t@example.com")
    subscribe(c, 0)
    challenges.run_schedule(datetime(2026, 12, 19, 15, 0, tzinfo=push.app_tz()))
    assert push.SENT == []


def test_results_wording():
    from app.push import _names, results_from

    assert _names(["A", "B", "C"]) == "A, B, and C"
    assert results_from([("A", None), ("B", "2026-12-01")]) == "A is the only survivor!"
    assert results_from([("A", None), ("B", None)]) == "Survivors: A and B."
    assert (
        results_from([("A", "2026-12-01"), ("B", "2026-12-09")])
        == "Nobody made it. B lasted longest."
    )
