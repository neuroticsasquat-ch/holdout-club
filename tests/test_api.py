import importlib
import re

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
    monkeypatch.setenv("APP_URL", "https://survive.test")
    import app.auth as auth
    import app.mail as mail
    import app.main as main
    import app.push as push
    importlib.reload(auth)
    importlib.reload(mail)
    importlib.reload(push)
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
    m = re.search(rf"https://survive\.test/{kind}\?token=([A-Za-z0-9_-]+)", msg["text"])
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

    # Signing up again with a confirmed email doesn't reveal the account; it emails a reset link instead.
    r = c.post("/api/auth/signup", json={"email": "tom@example.com", "name": "X", "password": "whatever1"})
    assert r.status_code == 202
    assert "/reset?token=" in outbox()[-1]["text"]
    c.post("/api/auth/logout", json={})
    assert c.get("/api/me").status_code == 401

    assert c.post("/api/auth/login", json={"email": "tom@example.com", "password": "nope"}).status_code == 401
    assert c.post("/api/auth/login", json={"email": "TOM@example.com", "password": "correct horse"}).status_code == 200
    assert c.get("/api/me").status_code == 200


def test_short_password_rejected(make_client):
    c = make_client()
    r = c.post("/api/auth/signup", json={"email": "a@b.co", "name": "A", "password": "short"})
    assert r.status_code == 422


def test_password_change_signs_out_other_devices(make_client):
    phone, laptop = make_client(), make_client()
    signup(phone, "t@example.com")
    laptop.post("/api/auth/login", json={"email": "t@example.com", "password": "correct horse"})
    assert phone.post("/api/me/password", json={"current": "wrong", "new": "new password"}).status_code == 403
    assert phone.post("/api/me/password", json={"current": "correct horse", "new": "new password"}).status_code == 200
    assert phone.get("/api/me").status_code == 200
    assert laptop.get("/api/me").status_code == 401


def test_group_invite_and_roles(make_client):
    tom, jeanne, stranger = make_client(), make_client(), make_client()
    signup(tom, "tom@example.com", "Tom")
    signup(jeanne, "j@example.com", "Jeanne")
    signup(stranger, "s@example.com", "Stranger")

    g = tom.post("/api/groups", json={"name": "Boones"}).json()
    gid, code = g["id"], g["invite_code"]
    assert g["role"] == "owner"
    tom.post(f"/api/groups/{gid}/challenges", json={"name": "Custom", "start": "2026-12-01", "end": "2026-12-24", "season": "2026"})
    assert [p["name"] for p in g["people"]] == ["Tom"]

    # Outsiders can't see the group.
    assert stranger.get(f"/api/groups/{gid}").status_code == 404

    assert jeanne.get(f"/api/invites/{code}").json() == {"name": "Boones"}
    s = jeanne.post(f"/api/invites/{code}/join", json={}).json()
    assert s["role"] == "member"
    assert {p["name"] for p in s["people"]} == {"Tom", "Jeanne"}
    # Joining twice is harmless.
    assert len(jeanne.post(f"/api/invites/{code}/join", json={}).json()["members"]) == 2

    # Members can't do owner things.
    assert jeanne.patch(f"/api/groups/{gid}", json={"name": "Mine"}).status_code == 403
    assert jeanne.post(f"/api/groups/{gid}/invite", json={}).status_code == 403
    cid = jeanne.get(f"/api/groups/{gid}").json()["challenges"][0]["id"]
    assert jeanne.delete(f"/api/groups/{gid}/challenges/{cid}").status_code == 403

    # Resetting the invite kills the old link.
    new = tom.post(f"/api/groups/{gid}/invite", json={}).json()["invite_code"]
    assert new != code
    assert stranger.post(f"/api/invites/{code}/join", json={}).status_code == 404

    # The last owner can't step down or leave.
    tom_id = tom.get("/api/me").json()["id"]
    assert tom.patch(f"/api/groups/{gid}/members/{tom_id}", json={"role": "member"}).status_code == 409
    assert tom.delete(f"/api/groups/{gid}/members/{tom_id}").status_code == 409

    # Promote Jeanne, then Tom can leave.
    jid = jeanne.get("/api/me").json()["id"]
    assert tom.patch(f"/api/groups/{gid}/members/{jid}", json={"role": "owner"}).json()["members"][1]["role"] == "owner"
    assert tom.delete(f"/api/groups/{gid}/members/{tom_id}").json() == {"left": True}
    assert tom.get(f"/api/groups/{gid}").status_code == 404
    # Tom's player and scores stay.
    assert any(p["name"] == "Tom" for p in jeanne.get(f"/api/groups/{gid}").json()["people"])


def test_scoring_flow(make_client):
    c = make_client()
    signup(c, "t@example.com", "Tom")
    g = c.post("/api/groups", json={"name": "Fam"}).json()
    gid = g["id"]
    s = c.post(f"/api/groups/{gid}/people", json={"name": "Kiddo"}).json()
    kid = next(p for p in s["people"] if p["name"] == "Kiddo")
    assert kid["user_id"] is None
    s = c.post(f"/api/groups/{gid}/challenges", json={
        "name": "Whamageddon", "thing": "Last Christmas", "start": "2026-12-01", "end": "2026-12-24", "season": "2026"}).json()
    cid = s["challenges"][0]["id"]
    v = s["version"]

    s = c.put(f"/api/groups/{gid}/challenges/{cid}/outs/{kid['id']}", json={"date": "2026-12-05", "note": "Target"}).json()
    assert s["outs"] == [{"challenge_id": cid, "person_id": kid["id"], "date": "2026-12-05", "note": "Target"}]
    assert s["version"] > v
    assert c.get(f"/api/groups/{gid}/version").json()["version"] == s["version"]
    assert c.put(f"/api/groups/{gid}/challenges/{cid}/outs/{kid['id']}", json={"date": "2026-12-30"}).status_code == 422
    assert c.delete(f"/api/groups/{gid}/challenges/{cid}/outs/{kid['id']}").json()["outs"] == []

    s = c.post(f"/api/groups/{gid}/seasons/2026/copy", json={"name": "2027"}).json()
    new = [x for x in s["challenges"] if x["season"] == "2027"]
    assert new[0]["start"] == "2027-12-01" and new[0]["end"] == "2027-12-24"

    bad = c.post(f"/api/groups/{gid}/challenges", json={"name": "x", "start": "2026-12-10", "end": "2026-12-01", "season": "2026"})
    assert bad.status_code == 422


def test_groups_are_isolated(make_client):
    a, b = make_client(), make_client()
    signup(a, "a@example.com")
    signup(b, "b@example.com")
    ga = a.post("/api/groups", json={"name": "A"}).json()
    gb = b.post("/api/groups", json={"name": "B"}).json()
    pid = ga["people"][0]["id"]
    # B can't touch A's player through B's own group.
    assert b.delete(f"/api/groups/{gb['id']}/people/{pid}").status_code == 404


def test_writes_must_be_json(make_client):
    c = make_client()
    r = c.post("/api/auth/signup", data={"email": "a@b.co", "name": "A", "password": "longenough"})
    assert r.status_code == 415


def test_frontend_routes(make_client):
    c = make_client()
    assert "Survive the Season" in c.get("/").text
    assert c.get("/g/anything").status_code == 200
    assert c.get("/join/anything").status_code == 200
    assert c.get("/verify?token=abc").status_code == 200
    assert c.get("/reset?token=abc").status_code == 200
    assert c.get("/manifest.webmanifest").headers["content-type"].startswith("application/manifest+json")
    assert c.get("/sw.js").status_code == 200


def test_unconfirmed_account_cannot_sign_in(make_client):
    c = make_client()
    r = c.post("/api/auth/signup", json={"email": "new@example.com", "name": "New", "password": "longenough"})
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
    assert c.post("/api/auth/login", json={"email": "new@example.com", "password": "longenough"}).status_code == 200


def test_confirm_link_returns_to_invite(make_client):
    owner, guest = make_client(), make_client()
    signup(owner, "o@example.com", "Owner")
    code = owner.post("/api/groups", json={"name": "Fam"}).json()["invite_code"]
    guest.post("/api/auth/signup", json={"email": "g@example.com", "name": "Guest", "password": "longenough", "next": f"/join/{code}"})
    r = guest.post("/api/auth/verify", json={"token": link_token(outbox()[-1], "verify")}).json()
    assert r["next"] == f"/join/{code}"
    # Anything that isn't an app path is dropped.
    guest.post("/api/auth/signup", json={"email": "h@example.com", "name": "H", "password": "longenough", "next": "https://evil.example"})
    assert guest.post("/api/auth/verify", json={"token": link_token(outbox()[-1], "verify")}).json()["next"] is None


def test_password_reset(make_client):
    phone, laptop = make_client(), make_client()
    signup(phone, "t@example.com")
    laptop.post("/api/auth/login", json={"email": "t@example.com", "password": "correct horse"})

    n = len(outbox())
    assert laptop.post("/api/auth/forgot", json={"email": "nobody@example.com"}).status_code == 202
    assert len(outbox()) == n  # no email for unknown addresses, same answer
    assert laptop.post("/api/auth/forgot", json={"email": "t@example.com"}).status_code == 202
    token = link_token(outbox()[-1], "reset")

    assert laptop.post("/api/auth/reset", json={"token": token, "password": "short"}).status_code == 422
    assert laptop.post("/api/auth/reset", json={"token": token, "password": "brand new pass"}).status_code == 200
    assert laptop.post("/api/auth/reset", json={"token": token, "password": "another one!"}).status_code == 400
    assert phone.get("/api/me").status_code == 401  # other devices signed out
    assert laptop.get("/api/me").status_code == 200
    assert phone.post("/api/auth/login", json={"email": "t@example.com", "password": "brand new pass"}).status_code == 200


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
    r = c.post("/api/auth/signup", json={"email": "z@example.com", "name": "Z", "password": "longenough"})
    assert r.status_code == 502
    monkeypatch.setattr(mail, "send", real_send)
    # The account wasn't half-created, so signing up again works normally.
    assert c.post("/api/auth/signup", json={"email": "z@example.com", "name": "Z", "password": "longenough"}).status_code == 202


def test_black_friday():
    from datetime import date

    from app.yearly import black_friday, window

    assert black_friday(2025) == date(2025, 11, 28)
    assert black_friday(2026) == date(2026, 11, 27)
    assert black_friday(2028) == date(2028, 11, 24)
    assert window(2026) == ("2026-11-27", "2026-12-24")


def test_copy_season_keeps_black_friday(make_client):
    c = make_client()
    signup(c, "t@example.com")
    g = c.post("/api/groups", json={"name": "Fam"}).json()
    c.post(f"/api/groups/{g['id']}/challenges", json={"name": "X", "start": "2026-11-27", "end": "2026-12-24", "season": "2026"})
    s = c.post(f"/api/groups/{g['id']}/seasons/2026/copy", json={"name": "2027"}).json()
    assert [x["start"] for x in s["challenges"] if x["season"] == "2027"] == ["2027-11-26"]


@pytest.fixture()
def in_season(monkeypatch):
    """Pretend today is Dec 10, 2026, in the middle of the Christmas challenges."""
    from datetime import date

    import app.yearly as yearly

    monkeypatch.setattr(yearly, "today", lambda: date(2026, 12, 10))
    return yearly


def test_new_accounts_get_the_four_yearly_challenges(make_client, in_season):
    c = make_client()
    me = signup(c, "t@example.com", "Tom")
    assert [y["key"] for y in me["yearly"]] == ["ldb", "wham", "mariah", "darlene"]
    assert all(y["enrolled"] and y["out"] is None for y in me["yearly"])
    assert {(y["start"], y["end"], y["year"]) for y in me["yearly"]} == {("2026-11-27", "2026-12-24", 2026)}


def test_yearly_out_without_a_group(make_client, in_season):
    c = make_client()
    me = signup(c, "t@example.com", "Tom")
    subj = f"u:{me['id']}"
    assert c.put(f"/api/yearly/wham/2026/outs/{subj}", json={"date": "2026-12-03", "note": "Target"}).status_code == 200
    wham = next(y for y in c.get("/api/me").json()["yearly"] if y["key"] == "wham")
    assert wham["out"] == {"date": "2026-12-03", "note": "Target"}
    assert c.put(f"/api/yearly/wham/2026/outs/{subj}", json={"date": "2026-11-20"}).status_code == 422
    assert c.delete(f"/api/yearly/wham/2026/outs/{subj}").status_code == 200
    assert next(y for y in c.get("/api/me").json()["yearly"] if y["key"] == "wham")["out"] is None
    assert c.put("/api/yearly/nope/2026/outs/x", json={"date": "2026-12-03"}).status_code == 404


def test_opt_out_and_back_in(make_client, in_season):
    c = make_client()
    me = signup(c, "t@example.com", "Tom")
    r = c.put("/api/yearly/ldb", json={"enrolled": False}).json()
    assert next(y for y in r["yearly"] if y["key"] == "ldb")["enrolled"] is False
    g = c.post("/api/groups", json={"name": "Fam"}).json()
    assert "ldb" not in {y["key"] for y in g["yearly"]}
    assert c.put(f"/api/yearly/ldb/2026/outs/u:{me['id']}", json={"date": "2026-12-03"}).status_code == 409
    # The opt-out lasts into future years until they add it back.
    in_season.today = lambda: __import__("datetime").date(2027, 12, 1)
    assert next(y for y in c.get("/api/me").json()["yearly"] if y["key"] == "ldb")["enrolled"] is False
    c.put("/api/yearly/ldb", json={"enrolled": True})
    assert next(y for y in c.get("/api/me").json()["yearly"] if y["key"] == "ldb")["enrolled"] is True


def test_yearly_results_are_shared_across_groups(make_client, in_season):
    import app.push as push

    tom, jeanne, kid_owner = make_client(), make_client(), make_client()
    tid = signup(tom, "t@example.com", "Tom")["id"]
    jid = signup(jeanne, "j@example.com", "Jeanne")["id"]
    signup(kid_owner, "k@example.com", "Stranger")
    fam = tom.post("/api/groups", json={"name": "Fam"}).json()
    work = tom.post("/api/groups", json={"name": "Work"}).json()
    jeanne.post(f"/api/invites/{fam['invite_code']}/join", json={})
    fam = tom.post(f"/api/groups/{fam['id']}/people", json={"name": "Kiddo"}).json()
    kid = next(p for p in fam["people"] if p["name"] == "Kiddo")
    subscribe(jeanne, 1)

    # Jeanne marks Tom out; it shows in both of Tom's groups.
    assert jeanne.put(f"/api/yearly/mariah/2026/outs/u:{tid}", json={"date": "2026-12-05"}).status_code == 200
    for gid in (fam["id"], work["id"]):
        inst = next(y for y in tom.get(f"/api/groups/{gid}").json()["yearly"] if y["key"] == "mariah" and y["year"] == 2026)
        assert next(p for p in inst["players"] if p["subject"] == f"u:{tid}")["out"]["date"] == "2026-12-05"
    # Kids without accounts play the yearly challenges through their group.
    inst = next(y for y in fam["yearly"] if y["key"] == "mariah")
    assert any(p["subject"] == f"p:{kid['id']}" for p in inst["players"])
    assert tom.put(f"/api/yearly/mariah/2026/outs/p:{kid['id']}", json={"date": "2026-12-06"}).status_code == 200
    # Jeanne made the first mark, so she only hears about the second one.
    assert {n["title"] for n in push.SENT} == {"Kiddo is out of Mariah Challenge"}
    # People who share no group can't mark each other.
    assert kid_owner.put(f"/api/yearly/mariah/2026/outs/u:{tid}", json={"date": "2026-12-05"}).status_code == 404
    assert kid_owner.put(f"/api/yearly/mariah/2026/outs/p:{kid['id']}", json={"date": "2026-12-05"}).status_code == 404


def test_yearly_start_and_end_notifications(make_client, monkeypatch):
    from datetime import date, datetime

    import app.push as push
    import app.yearly as yearly

    monkeypatch.setattr(yearly, "today", lambda: date(2026, 11, 1))
    tom, jeanne, solo = make_client(), make_client(), make_client()
    tid = signup(tom, "t@example.com", "Tom")["id"]
    signup(jeanne, "j@example.com", "Jeanne")
    signup(solo, "s@example.com", "Solo")
    g = tom.post("/api/groups", json={"name": "Fam"}).json()
    jeanne.post(f"/api/invites/{g['invite_code']}/join", json={})
    solo.put("/api/yearly/darlene", json={"enrolled": False})
    for i, c in enumerate((tom, jeanne, solo)):
        subscribe(c, i)
    tz = push.app_tz()

    yearly.run_schedule(datetime(2026, 11, 27, 0, 5, tzinfo=tz))
    starts = [n for n in push.SENT if n["title"] == "Darlene Challenge has started"]
    assert len(starts) == 2  # Solo removed it
    assert len([n for n in push.SENT if n["title"].endswith("has started")]) == 3 * 4 - 1
    push.SENT.clear()
    yearly.run_schedule(datetime(2026, 11, 27, 9, 0, tzinfo=tz))
    assert push.SENT == []

    monkeypatch.setattr(yearly, "today", lambda: date(2026, 12, 10))
    tom.put(f"/api/yearly/wham/2026/outs/u:{tid}", json={"date": "2026-12-02"})
    push.SENT.clear()
    yearly.run_schedule(datetime(2026, 12, 25, 0, 3, tzinfo=tz))
    wham = [n for n in push.SENT if n["title"] == "Whamageddon is over"]
    assert sorted(n["body"] for n in wham) == ["Jeanne is the only survivor!", "Jeanne is the only survivor!", "You made it! 🏆"]


def test_late_first_deploy_does_not_announce_old_starts(make_client, monkeypatch):
    from datetime import datetime

    import app.push as push
    import app.yearly as yearly

    c = make_client()
    signup(c, "t@example.com")
    subscribe(c, 0)
    yearly.run_schedule(datetime(2026, 12, 19, 15, 0, tzinfo=push.app_tz()))
    assert push.SENT == []


def subscribe(c, n):
    r = c.post("/api/push/subscriptions", json={"endpoint": f"https://push.example/{n}", "keys": {"p256dh": "k" * 20, "auth": "a" * 10}})
    assert r.status_code == 201, r.text


def test_out_notifies_the_rest_of_the_group(make_client):
    import app.push as push

    tom, jeanne, outsider = make_client(), make_client(), make_client()
    signup(tom, "t@example.com", "Tom")
    jid = signup(jeanne, "j@example.com", "Jeanne")["id"]
    signup(outsider, "o@example.com", "Outsider")
    g = tom.post("/api/groups", json={"name": "Fam"}).json()
    jeanne.post(f"/api/invites/{g['invite_code']}/join", json={})
    for i, c in enumerate((tom, jeanne, outsider)):
        subscribe(c, i)
    s = tom.post(f"/api/groups/{g['id']}/challenges", json={
        "name": "Whamageddon", "thing": "Last Christmas", "start": "2026-11-27", "end": "2026-12-24", "season": "2026"}).json()
    cid = s["challenges"][0]["id"]
    tom_player = next(p for p in s["people"] if p["name"] == "Tom")

    tom.put(f"/api/groups/{g['id']}/challenges/{cid}/outs/{tom_player['id']}", json={"date": "2026-12-03", "note": "Target"})
    assert [n["user_id"] for n in push.SENT] == [jid]  # not Tom, not the outsider
    assert push.SENT[0]["title"] == "Tom is out of Whamageddon"
    assert "Dec 3 (Target)" in push.SENT[0]["body"] and "1 still in" in push.SENT[0]["body"]

    # Editing an existing out doesn't notify again.
    tom.put(f"/api/groups/{g['id']}/challenges/{cid}/outs/{tom_player['id']}", json={"date": "2026-12-04"})
    assert len(push.SENT) == 1

    # Unsubscribed devices get nothing.
    jeanne.post("/api/push/unsubscribe", json={"endpoint": "https://push.example/1"})
    tom.delete(f"/api/groups/{g['id']}/challenges/{cid}/outs/{tom_player['id']}")
    tom.put(f"/api/groups/{g['id']}/challenges/{cid}/outs/{tom_player['id']}", json={"date": "2026-12-05"})
    assert len(push.SENT) == 1


def test_start_and_end_notifications(make_client):
    from datetime import datetime

    import app.push as push

    tom, jeanne = make_client(), make_client()
    signup(tom, "t@example.com", "Tom")
    signup(jeanne, "j@example.com", "Jeanne")
    g = tom.post("/api/groups", json={"name": "Fam"}).json()
    jeanne.post(f"/api/invites/{g['invite_code']}/join", json={})
    subscribe(tom, 0)
    subscribe(jeanne, 1)
    y = datetime.now().year + 1  # safely in the future
    s = tom.post(f"/api/groups/{g['id']}/challenges", json={
        "name": "Mariah Challenge", "thing": "All I Want for Christmas Is You", "start": f"{y}-11-27", "end": f"{y}-12-24", "season": str(y)}).json()
    cid = s["challenges"][0]["id"]
    people = {p["name"]: p["id"] for p in s["people"]}
    tz = push.app_tz()

    push.run_schedule(datetime(y, 11, 26, 23, 0, tzinfo=tz))
    assert push.SENT == []
    push.run_schedule(datetime(y, 11, 27, 0, 5, tzinfo=tz))
    assert [n["title"] for n in push.SENT] == ["Mariah Challenge has started"] * 2
    push.run_schedule(datetime(y, 11, 27, 9, 0, tzinfo=tz))
    assert len(push.SENT) == 2  # only once

    tom.put(f"/api/groups/{g['id']}/challenges/{cid}/outs/{people['Tom']}", json={"date": f"{y}-12-10"})
    push.SENT.clear()
    push.run_schedule(datetime(y, 12, 24, 23, 58, tzinfo=tz))
    assert push.SENT == []  # last day isn't over yet
    push.run_schedule(datetime(y, 12, 25, 0, 2, tzinfo=tz))
    assert {n["title"] for n in push.SENT} == {"Mariah Challenge is over"}
    assert push.SENT[0]["body"] == "Jeanne is the only survivor!"


def test_past_challenges_are_not_announced(make_client):
    import app.push as push

    c = make_client()
    signup(c, "t@example.com")
    subscribe(c, 0)
    g = c.post("/api/groups", json={"name": "Fam"}).json()
    c.post(f"/api/groups/{g['id']}/challenges", json={"name": "Old", "start": "2020-11-27", "end": "2020-12-24", "season": "2020"})
    push.run_schedule()
    assert push.SENT == []


def test_results_text():

    from app.push import _names

    assert _names(["A"]) == "A"
    assert _names(["A", "B"]) == "A and B"
    assert _names(["A", "B", "C"]) == "A, B, and C"
