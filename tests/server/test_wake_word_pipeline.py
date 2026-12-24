"""Tests for DELTA's always-on wake-word state machine, scoring, echo guard, and telemetry."""

from __future__ import annotations

import logging
import sys
import time
from types import SimpleNamespace

import numpy as np
import pytest

from ultron import ultron_desktop as ud
from ultron.server import sentinel_mode


def _loud_chunk(amp: int = 2600) -> np.ndarray:
    t = np.arange(ud.CHUNK, dtype=np.float32) / ud.SR
    return (np.sin(2.0 * np.pi * 220.0 * t) * amp).astype(np.int16)


def _quiet_chunk(amp: int = 40) -> np.ndarray:
    return np.full(ud.CHUNK, amp, dtype=np.int16)


def test_score_wake_match_confidence_and_filtering():
    hit, conf, _ = ud.score_wake_match(
        "Hey Delta, open Chrome",
        "Delta",
        avg_logprob=-0.25,
        no_speech_prob=0.05,
        threshold=0.5,
    )
    assert hit is True
    assert conf >= 0.85

    # Whisper phonetic variant ("Dada") passes with strong acoustic speech,
    # but noisy/low-confidence background mumble is rejected.
    hit_clear, conf_clear, _ = ud.score_wake_match(
        "Dada",
        "Delta",
        avg_logprob=-0.25,
        no_speech_prob=0.05,
        threshold=0.5,
    )
    assert hit_clear is True
    assert 0.55 <= conf_clear <= 0.75

    hit_mumble, conf_mumble, _ = ud.score_wake_match(
        "Dada",
        "Delta",
        avg_logprob=-1.6,
        no_speech_prob=0.75,
        threshold=0.5,
    )
    assert hit_mumble is False
    assert conf_mumble < 0.5

    # Normal conversation must never trigger wake word.
    hit_chat, conf_chat, _ = ud.score_wake_match(
        "Open the Python homework on my screen",
        "Delta",
        avg_logprob=-0.2,
        no_speech_prob=0.05,
        threshold=0.5,
    )
    assert hit_chat is False
    assert conf_chat == 0.0

    # Custom configured wake word works dynamically.
    hit_custom, conf_custom, _ = ud.score_wake_match(
        "Hey Nova, what time is it?",
        "Nova",
        avg_logprob=-0.2,
        no_speech_prob=0.05,
        threshold=0.5,
    )
    assert hit_custom is True
    assert conf_custom >= 0.8
    assert (
        ud.strip_wake_prefix("Hey Nova, what time is it?", "Nova") == "what time is it?"
    )


def test_evaluate_wake_uses_configured_hotwords_debounce_and_echo_guard():
    seen_hotwords: list[str | None] = []

    class FakeModel:
        def __init__(self, text: str):
            self.text = text

        def transcribe(self, _audio, **kwargs):
            seen_hotwords.append(kwargs.get("hotwords"))
            return [
                SimpleNamespace(
                    text=self.text,
                    avg_logprob=-0.22,
                    no_speech_prob=0.04,
                )
            ], {}

    app = ud.UltronApp(start_audio=False)
    ears = ud.Ears(app)
    audio = np.zeros(ud.SR // 2, dtype=np.float32)

    # Reject self-echo right after DELTA spoke "DELTA online."
    app.mouth.last_spoke = time.time()
    app.mouth.said.append((time.time(), "DELTA online."))
    hit_echo, _, _ = ears.evaluate_wake(
        FakeModel("Delta"),
        audio,
        wake_word="Delta",
        threshold=0.5,
        peak=900.0,
        noise=300.0,
        mouth=app.mouth,
    )
    assert hit_echo is False
    assert seen_hotwords[-1] == "Delta"

    # Real spoken "Delta" outside echo window triggers, and immediate duplicate within 1.5s debounces.
    app.mouth.last_spoke = time.time() - 5.0
    hit_first, conf_first, _ = ears.evaluate_wake(
        FakeModel("Hey Delta"),
        audio,
        wake_word="Delta",
        threshold=0.5,
        peak=2600.0,
        noise=300.0,
        mouth=app.mouth,
    )
    assert hit_first is True
    assert conf_first >= 0.8

    hit_debounced, _, _ = ears.evaluate_wake(
        FakeModel("Hey Delta"),
        audio,
        wake_word="Delta",
        threshold=0.5,
        peak=2600.0,
        noise=300.0,
        mouth=app.mouth,
    )
    assert hit_debounced is False


class _VirtualClock:
    def __init__(self, start: float = 1_700_000_000.0):
        self.t = start

    def time(self) -> float:
        return self.t

    def monotonic(self) -> float:
        return self.t

    def advance(self, dt: float = ud.CHUNK / ud.SR) -> None:
        self.t += dt


def _install_virtual_clock(monkeypatch) -> _VirtualClock:
    clk = _VirtualClock()
    monkeypatch.setattr(ud.time, "time", clk.time)
    monkeypatch.setattr(ud.time, "monotonic", clk.monotonic)
    return clk


def test_state_machine_standalone_wake_plays_ack_and_captures_full_command(
    monkeypatch, caplog
):
    caplog.set_level(logging.INFO, logger="ultron.desktop")
    clk = _install_virtual_clock(monkeypatch)
    app = ud.UltronApp(start_audio=False)
    app.s["pause_s"] = 0.45  # fast VAD end for test
    ears = ud.Ears(app)
    # Disable real sound playback, speaker model, network state posting, and brain HTTP during unit test.
    ack_calls: list[float] = []
    asks: list[str] = []
    states: list[str] = []

    monkeypatch.setattr(ud.voice_id, "active", lambda: False)
    monkeypatch.setattr(ud, "report_state", lambda *a, **kw: None)
    monkeypatch.setattr(
        app.mouth, "play_ack", lambda: ack_calls.append(clk.monotonic())
    )
    monkeypatch.setattr(app.mouth, "say", lambda _t: None)

    orig_set_machine = app.set_machine_state

    def record_machine(machine_state: str, state: str | None = None):
        states.append(machine_state)
        orig_set_machine(machine_state, state=state)

    monkeypatch.setattr(app, "set_machine_state", record_machine)

    def fake_ask(text: str, _on_text=None, _speaker=None):
        asks.append(text)
        app.set_machine_state("COMMAND_PROCESSING", state="thinking")
        app.set_machine_state("RESPONSE", state="speaking")
        app.set_machine_state("IDLE_LISTENING", state="idle")
        return "Opening Notepad."

    monkeypatch.setattr(
        ears,
        "_dispatch_command",
        lambda text, speaker=None: fake_ask(text, None, speaker),
    )

    class FakeWakeModel:
        def __init__(self):
            self.calls = 0

        def transcribe(self, _audio, **kwargs):
            self.calls += 1
            if "vad_filter" in kwargs:
                # Command transcription after standalone "Hey Delta" + ack + full utterance
                return [
                    SimpleNamespace(
                        text="Open Notepad please",
                        avg_logprob=-0.2,
                        no_speech_prob=0.05,
                    )
                ], {}
            return [
                SimpleNamespace(text="Hey Delta", avg_logprob=-0.2, no_speech_prob=0.05)
            ], {}

    # Audio schedule (each chunk = 80ms):
    # 1. Idle quiet (2 frames) -> IDLE_LISTENING
    # 2. Wake word burst "Hey Delta" (4 loud + 4 quiet -> triggers evaluate_wake) -> WAKE_WORD_DETECTED + play_ack
    # 3. Ack drain (2 quiet frames)
    # 4. Command utterance (5 loud frames + 8 quiet frames = 0.64s > pause_s=0.45s -> VAD ends cleanly)
    # 5. Trailing quiet frame triggers restart -> returns to IDLE_LISTENING
    schedule = (
        [_quiet_chunk() for _ in range(2)]
        + [_loud_chunk() for _ in range(4)]
        + [_quiet_chunk() for _ in range(4)]
        + [_quiet_chunk() for _ in range(2)]
        + [_loud_chunk() for _ in range(5)]
        + [_quiet_chunk() for _ in range(8)]
    )

    class ScriptedStream:
        def __init__(self, frames):
            self.frames = list(frames)
            self.idx = 0

        def read(self, _n: int):
            clk.advance()
            if self.idx >= len(self.frames):
                ears.restart.set()
                return _quiet_chunk()[:, None], False
            c = self.frames[self.idx]
            self.idx += 1
            return c[:, None], False

    model = FakeWakeModel()
    ears._loop(ScriptedStream(schedule), model, model, dev_name="Test Mic")

    assert len(ack_calls) == 1
    assert asks == ["Open Notepad please"]
    assert "IDLE_LISTENING" in states
    assert "WAKE_WORD_DETECTED" in states
    assert "COMMAND_LISTENING" in states
    assert "COMMAND_PROCESSING" in states
    assert "RESPONSE" in states
    assert states[-1] == "IDLE_LISTENING"
    msgs = "\n".join(r.getMessage() for r in caplog.records)
    assert "Wake word detected:" in msgs
    assert "Command recording started:" in msgs
    assert "Speech ended:" in msgs
    assert "Transcription completed:" in msgs


def test_state_machine_inline_wake_preserves_full_command(monkeypatch):
    clk = _install_virtual_clock(monkeypatch)
    app = ud.UltronApp(start_audio=False)
    app.s["pause_s"] = 0.45
    ears = ud.Ears(app)
    ack_calls: list[int] = []
    asks: list[str] = []

    monkeypatch.setattr(ud.voice_id, "active", lambda: False)
    monkeypatch.setattr(ud, "report_state", lambda *a, **kw: None)
    monkeypatch.setattr(app.mouth, "play_ack", lambda: ack_calls.append(1))
    monkeypatch.setattr(app.mouth, "say", lambda _t: None)
    monkeypatch.setattr(
        ears, "_dispatch_command", lambda txt, _speaker=None: asks.append(txt)
    )

    class InlineModel:
        def transcribe(self, _audio, **kwargs):
            return [
                SimpleNamespace(
                    text="Delta, open Google Chrome",
                    avg_logprob=-0.18,
                    no_speech_prob=0.03,
                )
            ], {}

    schedule = (
        [_quiet_chunk() for _ in range(2)]
        + [_loud_chunk() for _ in range(5)]
        + [_quiet_chunk() for _ in range(12)]
    )

    class ScriptedStream:
        def __init__(self, frames):
            self.frames = list(frames)
            self.idx = 0

        def read(self, _n: int):
            clk.advance()
            if self.idx >= len(self.frames):
                ears.restart.set()
                return _quiet_chunk()[:, None], False
            c = self.frames[self.idx]
            self.idx += 1
            return c[:, None], False

    m = InlineModel()
    ears._loop(ScriptedStream(schedule), m, m, dev_name="Test Mic")

    # Inline wake should not play interrupting chime over the rest of the spoken command.
    assert ack_calls == []
    assert asks == ["open Google Chrome"]


def test_microphone_disconnect_and_reconnect_recovery(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="ultron.desktop")
    app = ud.UltronApp(start_audio=False)
    ears = ud.Ears(app)
    attempts = {"n": 0}
    resets = {"n": 0}
    listener_history: list[dict] = []

    monkeypatch.setattr(ud, "report_state", lambda *a, **kw: None)
    monkeypatch.setattr(ears, "_models", lambda: (object(), object()))
    monkeypatch.setattr(ud.voice_id, "ensure_model", lambda: None)
    monkeypatch.setattr(ud, "pick_mic", lambda _w: 0)
    monkeypatch.setattr(ud.time, "sleep", lambda _s: None)

    orig_update = app.update_listener

    def capture_update(push: bool = True, **updates):
        snap = orig_update(push=push, **updates)
        listener_history.append(dict(snap))
        return snap

    monkeypatch.setattr(app, "update_listener", capture_update)

    class FakeInputStream:
        def __init__(self, **_kwargs):
            attempts["n"] += 1
            self.attempt = attempts["n"]

        def __enter__(self):
            if self.attempt == 1:
                raise OSError("Device unavailable")
            return self

        def __exit__(self, *args):
            return False

        def read(self, _n):
            return np.zeros((ud.CHUNK, 1), dtype=np.int16), False

    class StopTest(BaseException):
        pass

    def fake_loop(stream, wake, stt, dev_name="default mic"):
        raise StopTest()

    monkeypatch.setattr(ears, "_loop", fake_loop)

    fake_sd = SimpleNamespace(
        InputStream=FakeInputStream,
        query_devices=lambda _idx: {"name": "Fake USB Mic"},
        _terminate=lambda: resets.__setitem__("n", resets["n"] + 1),
        _initialize=lambda: None,
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)

    with pytest.raises(StopTest):
        ears.run()

    assert attempts["n"] == 2
    assert resets["n"] == 1
    assert any(
        h["machine_state"] == "DISCONNECTED" and not h["active"]
        for h in listener_history
    )
    assert any(
        h["machine_state"] == "IDLE_LISTENING"
        and h["active"]
        and h["device"] == "Fake USB Mic"
        for h in listener_history
    )
    msgs = "\n".join(r.getMessage() for r in caplog.records)
    assert "Microphone disconnected" in msgs
    assert "Microphone reconnected: device='Fake USB Mic'" in msgs


def test_sentinel_presence_tracks_and_expires_listener_status():
    sentinel_mode.set_presence(
        "idle",
        listener={
            "active": True,
            "stream_open": True,
            "state": "idle",
            "machine_state": "IDLE_LISTENING",
            "engine": "faster-whisper/tiny.en",
            "device": "Microphone Array (Realtek(R) Audio)",
            "wake_word": "Delta",
            "last_confidence": 0.912,
            "last_error": "",
        },
    )
    snap = sentinel_mode.presence()
    assert snap["listener"]["active"] is True
    assert snap["listener"]["machine_state"] == "IDLE_LISTENING"
    assert snap["listener"]["last_confidence"] == pytest.approx(0.912)

    # Simulate stale desktop daemon (>120s without heartbeat): listener must never stay falsely active.
    sentinel_mode._presence["at"] = time.time() - 200.0
    stale = sentinel_mode.presence()
    assert stale["listener"]["active"] is False
    assert stale["listener"]["machine_state"] == "OFFLINE"
