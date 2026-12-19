#!/usr/bin/env bash
# Smoke test for the image. image-check passes the image tag as $1.
# Starts the container with no configuration (every setting has a default), waits for
# `GET /healthz` to answer 200 with {"ok": true}, then checks that the app shell is served and
# the SQLite database was created in the /data volume.
set -euo pipefail
image=$1

cid=$(docker run -d "$image")
trap 'docker rm -f "$cid" >/dev/null' EXIT

probe='import json, urllib.request
with urllib.request.urlopen("http://127.0.0.1:8000/healthz", timeout=2) as response:
    assert response.status == 200, response.status
    body = json.load(response)
    assert body == {"ok": True}, body'

shell='import urllib.request
with urllib.request.urlopen("http://127.0.0.1:8000/", timeout=2) as response:
    assert response.status == 200, response.status
    assert b"<html" in response.read().lower()'

for _ in $(seq 30); do
  if docker exec "$cid" python -c "$probe" 2>/dev/null; then
    if ! docker exec "$cid" python -c "$shell"; then
      docker logs "$cid"
      echo "::error title=smoke::GET / did not serve the app shell"
      exit 1
    fi
    if ! docker exec "$cid" test -s /data/holdout-club.db; then
      docker logs "$cid"
      echo "::error title=smoke::the database was not created at /data/holdout-club.db"
      exit 1
    fi
    echo "smoke ok"
    exit 0
  fi
  if [[ $(docker inspect -f '{{.State.Running}}' "$cid") != true ]]; then
    docker logs "$cid"
    echo "::error title=smoke::the container exited before /healthz answered"
    exit 1
  fi
  sleep 1
done

docker logs "$cid"
echo "::error title=smoke::GET /healthz did not return 200 {\"ok\": true} within 30 s"
exit 1
