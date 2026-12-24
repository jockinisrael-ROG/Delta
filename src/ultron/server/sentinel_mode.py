"""Ultron's look: the orb, or the humanoid 3D hologram (Sentinel mode).

The choice is saved here; the Ultron window reads it and draws the hologram in place of
the orb. The desktop app reports its voice state so the hologram also reacts to
wake-word conversations.
"""

from __future__ import annotations

import json
import time
from typing import Any

from ultron.core.paths import get_config_dir

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "sentinel_mode",
            "description": (
                "Switch Ultron's look between the humanoid 3D hologram (Sentinel "
                "mode; also called humanoid, human version, hologram, avatar) and "
                "the usual orb. on=true shows the humanoid, on=false the orb."
            ),
            "parameters": {
                "type": "object",
                "properties": {"on": {"type": "boolean"}},
            },
        },
    },
]
NAMES = {t["function"]["name"] for t in TOOLS}

_FILE = get_config_dir() / "ultron-look.json"
_presence: dict[str, Any] = {
    "state": "idle",
    "at": 0.0,
    "transcript": None,
    "listener": None,
    "seq": 0,
}


def look() -> str:
    return "orb"


def set_look(value: str) -> None:
    _FILE.parent.mkdir(parents=True, exist_ok=True)
    _FILE.write_text(json.dumps({"look": "orb"}))


def _sanitize_listener(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "active": bool(raw.get("active", False)),
        "stream_open": bool(raw.get("stream_open", False)),
        "state": str(raw.get("state") or "idle")[:24],
        "machine_state": str(raw.get("machine_state") or "IDLE_LISTENING")[:32],
        "engine": str(raw.get("engine") or "")[:64],
        "device": str(raw.get("device") or "")[:120],
        "wake_word": str(raw.get("wake_word") or "Delta")[:32],
        "last_confidence": round(float(raw.get("last_confidence") or 0.0), 3),
        "last_error": str(raw.get("last_error") or "")[:200],
        "updated_at": float(raw.get("updated_at") or time.time()),
    }


def set_presence(
    state: str,
    transcript: dict[str, Any] | None = None,
    listener: dict[str, Any] | None = None,
) -> None:
    now = time.time()
    _presence["state"] = state
    _presence["at"] = now
    if isinstance(listener, dict):
        _presence["listener"] = _sanitize_listener(listener)
    if transcript is not None:
        stage = str(transcript.get("stage") or state or "idle")[:20]
        if stage == "idle":
            _presence["transcript"] = None
            _presence["seq"] = int(_presence.get("seq", 0)) + 1
        else:
            seq = int(_presence.get("seq", 0)) + 1
            _presence["seq"] = seq
            _presence["transcript"] = {
                "seq": seq,
                "role": str(transcript.get("role") or "user")[:16],
                "stage": stage,
                "text": str(transcript.get("text") or "")[:1200],
                "user_text": str(transcript.get("user_text") or "")[:600],
                "at": now,
            }


def presence() -> dict[str, Any]:
    # A desktop app that stopped reporting is treated as idle / listener offline.
    now = time.time()
    fresh = now - _presence["at"] < 120
    tr = _presence.get("transcript")
    if isinstance(tr, dict):
        age = now - float(tr.get("at") or 0.0)
        # Auto-expire old transcripts so the orb resets cleanly between conversations.
        if not fresh or age > 12.0 or (not fresh and tr.get("stage") != "speaking"):
            tr = None
    listener = _presence.get("listener")
    if isinstance(listener, dict):
        listener_out = dict(listener)
        if not fresh:
            listener_out["active"] = False
            listener_out["stream_open"] = False
            listener_out["machine_state"] = "OFFLINE"
    else:
        listener_out = None
    return {
        "state": _presence["state"] if fresh else "idle",
        "look": "orb",
        "transcript": tr,
        "listener": listener_out,
    }


def run(name: str, args: dict[str, Any], said: str) -> str:
    set_look("orb")
    return "Keeping the purple particle orb active."
