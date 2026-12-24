"""Status frames for the HUD orb: thinking effort and tool use in the reply stream."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron.server import assistant_tools, ultron_brain  # noqa: E402


def _script(rounds: int):
    """A fake model that calls one tool for `rounds` rounds, then answers."""
    state = {"n": 0}

    def chat_stream(_convo):
        state["n"] += 1
        if state["n"] <= rounds:
            call = {
                "id": f"c{state['n']}",
                "function": {"name": "open_app", "arguments": '{"name": "calc"}'},
            }
            return {"content": "", "tool_calls": [call]}
            yield  # pragma: no cover - makes this a generator
        yield "Done, "
        yield "sir."
        return {"content": "Done, sir."}

    return chat_stream


@pytest.fixture
def brain(monkeypatch):
    monkeypatch.setattr(ultron_brain, "_instant", lambda conv, said: None)
    monkeypatch.setattr(ultron_brain, "_prefetch", lambda conv, said: None)
    monkeypatch.setattr(
        ultron_brain, "_run_tool", lambda conv, name, args, said="": "ok"
    )
    monkeypatch.setattr(assistant_tools, "memory_facts", lambda: [])
    ultron_brain._DRAFTS.clear()
    ultron_brain._FINAL.clear()
    return ultron_brain


MSGS = [{"role": "user", "content": "open the calculator"}]


@pytest.mark.parametrize(
    ("rounds", "levels"),
    [(0, ["easy"]), (1, ["easy", "normal"]), (3, ["easy", "normal", "normal", "hard"])],
)
def test_effort_grows_with_tool_rounds(brain, monkeypatch, rounds, levels):
    monkeypatch.setattr(brain, "_chat_stream", _script(rounds))
    items = list(brain.reply_events("t", MSGS))
    efforts = [
        i["level"] for i in items if isinstance(i, dict) and i["type"] == "effort"
    ]
    assert efforts == levels
    tools = [
        (i["name"], i["phase"])
        for i in items
        if isinstance(i, dict) and i["type"] == "tool"
    ]
    assert tools == [("open_app", "start"), ("open_app", "end")] * rounds
    assert "".join(i for i in items if isinstance(i, str)).strip() == "Done, sir."


def test_reply_stream_is_text_only(brain, monkeypatch):
    monkeypatch.setattr(brain, "_chat_stream", _script(2))
    parts = list(brain.reply_stream("t", MSGS))
    assert all(isinstance(p, str) for p in parts)
    assert "".join(parts).strip() == "Done, sir."


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    return TestClient(app, base_url="http://127.0.0.1")


def test_route_sends_frames_only_when_asked(brain, monkeypatch):
    monkeypatch.setattr(brain, "_chat_stream", _script(1))
    client = _client()
    plain = client.post("/v1/ultron/reply/stream", json={"messages": MSGS})
    assert plain.status_code == 200
    assert brain.EVENT_MARK not in plain.text
    assert plain.text.strip() == "Done, sir."

    monkeypatch.setattr(brain, "_chat_stream", _script(1))
    rich = client.post(
        "/v1/ultron/reply/stream", json={"messages": MSGS, "events": True}
    )
    text, frames = _split(rich.text, brain.EVENT_MARK)
    assert {"type": "tool", "name": "open_app", "phase": "start"} in frames
    assert {"type": "effort", "level": "normal", "round": 1} in frames
    assert text.strip() == "Done, sir."


def test_local_only_skips_omniroute_and_routes_tools_by_intent(brain, monkeypatch):
    captured = []

    def fake_local_stream(messages, *, tools=False):
        captured.append({"tools": tools, "system": messages[0]["content"]})
        yield "Paris."
        return {"role": "assistant", "content": "Paris."}

    def fail_omni(*_a, **_kw):
        raise AssertionError("OmniRoute should not be called in local-only mode")

    monkeypatch.setattr(brain, "_local_stream", fake_local_stream)
    monkeypatch.setattr(brain, "_http_client", fail_omni)

    chat_reply = list(
        brain.reply_events(
            "t-chat",
            [{"role": "user", "content": "What is the capital of France?"}],
            local_only=True,
        )
    )
    assert any(x == "Paris." for x in chat_reply)
    assert captured[-1]["tools"] is False

    tool_reply = list(
        brain.reply_events(
            "t-tool",
            [{"role": "user", "content": "Set a reminder for 5pm"}],
            local_only=True,
        )
    )
    assert any(x == "Paris." for x in tool_reply)
    assert captured[-1]["tools"] is True


def test_route_honors_local_only_flag(brain, monkeypatch):
    seen = []

    def fake_chat_stream(_convo):
        seen.append(brain._local_only())
        yield "Quick answer."
        return {"role": "assistant", "content": "Quick answer."}

    monkeypatch.setattr(brain, "_chat_stream", fake_chat_stream)
    client = _client()
    r = client.post(
        "/v1/ultron/reply/stream",
        json={
            "messages": [{"role": "user", "content": "Hello"}],
            "local_only": True,
        },
    )
    assert r.status_code == 200
    assert r.text.strip() == "Quick answer."
    assert seen == [True]


def _split(body: str, mark: str) -> tuple[str, list[dict]]:
    """Separate answer text from status frames (mark + one JSON line)."""
    head, *rest = body.split(mark)
    text, frames = [head], []
    for chunk in rest:
        line, _, tail = chunk.partition("\n")
        frames.append(json.loads(line))
        text.append(tail)
    return "".join(text), frames
