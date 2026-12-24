from __future__ import annotations

import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron.server import sentinel_mode, ultron_brain


def test_presence_tracks_live_transcript_and_resets_cleanly(monkeypatch):
    sentinel_mode.set_presence("idle", {"stage": "idle", "text": ""})
    assert sentinel_mode.presence()["transcript"] is None

    sentinel_mode.set_presence(
        "hearing", {"role": "user", "stage": "listening", "text": "Open Chrome and"}
    )
    p1 = sentinel_mode.presence()
    assert p1["state"] == "hearing"
    assert p1["transcript"]["role"] == "user"
    assert p1["transcript"]["stage"] == "listening"
    assert p1["transcript"]["text"] == "Open Chrome and"
    seq1 = p1["transcript"]["seq"]

    sentinel_mode.set_presence(
        "speaking",
        {
            "role": "ultron",
            "stage": "speaking",
            "text": "Opened Chrome.",
            "user_text": "Open Chrome and search Python",
        },
    )
    p2 = sentinel_mode.presence()
    assert p2["state"] == "speaking"
    assert p2["transcript"]["role"] == "ultron"
    assert p2["transcript"]["text"] == "Opened Chrome."
    assert p2["transcript"]["user_text"] == "Open Chrome and search Python"
    assert p2["transcript"]["seq"] > seq1

    # Idle reset clears stale transcript
    sentinel_mode.set_presence("idle", {"stage": "idle"})
    assert sentinel_mode.presence()["transcript"] is None


def test_presence_route_roundtrips_transcript(monkeypatch):
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    client = TestClient(app, base_url="http://127.0.0.1")

    r = client.post(
        "/v1/ultron/presence",
        json={
            "state": "hearing",
            "transcript": {
                "role": "user",
                "stage": "listening",
                "text": "What time is it",
            },
        },
    )
    assert r.status_code == 200
    got = client.get("/v1/ultron/presence").json()
    assert got["state"] == "hearing"
    assert got["transcript"]["text"] == "What time is it"

    # Stale transcript (> 12s old) expires automatically
    sentinel_mode._presence["transcript"]["at"] = time.time() - 15.0
    expired = client.get("/v1/ultron/presence").json()
    assert expired["transcript"] is None
    sentinel_mode.set_presence("idle", {"stage": "idle"})
