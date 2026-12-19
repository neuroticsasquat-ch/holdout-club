import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def make_client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("COOKIE_SECURE", "0")
    import app.auth as auth
    import app.main as main
    importlib.reload(auth)
    importlib.reload(main)
    clients = []

    def make():
        c = TestClient(main.app)
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


def signup(c, email, name="Someone", password="correct horse"):
    r = c.post("/api/auth/signup", json={"email": email, "name": name, "password": password})
    assert r.status_code == 201, r.text
    return r.json()


def test_signup_login_logout(make_client):
    c = make_client()
    assert c.get("/api/me").status_code == 401
    me = signup(c, "Tom@Example.com", "Tom")
    assert me["email"] == "tom@example.com"
    assert c.get("/api/me").json()["name"] == "Tom"

    assert c.post("/api/auth/signup", json={"email": "tom@example.com", "name": "X", "password": "whatever1"}).status_code == 409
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

    g = tom.post("/api/groups", json={"name": "Boones", "template": "xmas"}).json()
    gid, code = g["id"], g["invite_code"]
    assert g["role"] == "owner" and len(g["challenges"]) == 4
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
    cid = s["challenges"][0]["id"]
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
    assert c.get("/manifest.webmanifest").headers["content-type"].startswith("application/manifest+json")
    assert c.get("/sw.js").status_code == 200
