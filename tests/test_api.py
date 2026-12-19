import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import app.main as main
    importlib.reload(main)
    with TestClient(main.app) as c:
        yield c


def test_create_group_with_xmas_template(client):
    r = client.post("/api/groups", json={"name": "Boones", "template": "xmas"})
    assert r.status_code == 201
    s = r.json()
    assert s["name"] == "Boones"
    assert len(s["challenges"]) == 4
    assert {c["end"][-5:] for c in s["challenges"]} == {"12-24"}


def test_full_flow(client):
    code = client.post("/api/groups", json={"name": "Fam"}).json()["code"]
    s = client.post(f"/api/groups/{code}/people", json={"name": "Tom"}).json()
    pid = s["people"][0]["id"]
    s = client.post(f"/api/groups/{code}/challenges", json={
        "name": "Whamageddon", "thing": "Last Christmas", "start": "2026-12-01", "end": "2026-12-24", "season": "2026"}).json()
    cid = s["challenges"][0]["id"]
    v = s["version"]

    s = client.put(f"/api/groups/{code}/challenges/{cid}/outs/{pid}", json={"date": "2026-12-05", "note": "Target"}).json()
    assert s["outs"] == [{"challenge_id": cid, "person_id": pid, "date": "2026-12-05", "note": "Target"}]
    assert s["version"] > v
    assert client.get(f"/api/groups/{code}/version").json()["version"] == s["version"]

    r = client.put(f"/api/groups/{code}/challenges/{cid}/outs/{pid}", json={"date": "2026-12-30"})
    assert r.status_code == 422

    s = client.delete(f"/api/groups/{code}/challenges/{cid}/outs/{pid}").json()
    assert s["outs"] == []

    s = client.post(f"/api/groups/{code}/seasons/2026/copy", json={"name": "2027"}).json()
    new = [c for c in s["challenges"] if c["season"] == "2027"]
    assert new[0]["start"] == "2027-12-01" and new[0]["end"] == "2027-12-24"

    s = client.delete(f"/api/groups/{code}/people/{pid}").json()
    assert s["people"] == []


def test_groups_are_isolated(client):
    a = client.post("/api/groups", json={"name": "A"}).json()["code"]
    b = client.post("/api/groups", json={"name": "B"}).json()["code"]
    pid = client.post(f"/api/groups/{a}/people", json={"name": "X"}).json()["people"][0]["id"]
    assert client.delete(f"/api/groups/{b}/people/{pid}").status_code == 404
    assert client.get("/api/groups/nope").status_code == 404


def test_bad_dates_rejected(client):
    code = client.post("/api/groups", json={"name": "Fam"}).json()["code"]
    r = client.post(f"/api/groups/{code}/challenges", json={"name": "x", "start": "2026-12-10", "end": "2026-12-01", "season": "2026"})
    assert r.status_code == 422


def test_frontend_routes(client):
    assert "Survive the Season" in client.get("/").text
    assert client.get("/g/anything").status_code == 200
    assert client.get("/manifest.webmanifest").headers["content-type"].startswith("application/manifest+json")
    assert client.get("/sw.js").status_code == 200
