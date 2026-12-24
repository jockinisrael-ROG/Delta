import numpy as np

from ultron import voice_id


def test_features_and_pass_through_when_off(tmp_path, monkeypatch):
    one_second = np.random.default_rng(0).normal(0, 0.1, 16000).astype(np.float32)
    assert voice_id.fbank(one_second).shape == (98, 80)
    monkeypatch.setattr(voice_id, "PRINT", tmp_path / "none.npy")
    voice_id._owner.cache_clear()
    assert voice_id.is_owner(one_second)  # nobody enrolled: everyone gets through
    voice_id._owner.cache_clear()


def test_model_download_rejects_wrong_file(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_id, "DIR", tmp_path)
    monkeypatch.setattr(voice_id, "MODEL", tmp_path / "m.onnx")
    junk = type("R", (), {"content": b"junk", "raise_for_status": lambda self: None})
    monkeypatch.setattr("httpx.get", lambda *a, **k: junk())
    assert not voice_id.ensure_model()
    assert not voice_id.MODEL.exists() and not list(tmp_path.iterdir())


def test_voice_routes_and_forget_command(tmp_path, monkeypatch):
    import pytest

    pytest.importorskip("faster_whisper")  # the voice extra; CI's base install lacks it
    import io
    import wave

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from ultron.server import ultron_brain

    monkeypatch.setattr(voice_id, "PRINT", tmp_path / "owner.npy")
    monkeypatch.setattr(voice_id, "ensure_model", lambda: True)
    monkeypatch.setattr(
        voice_id, "enroll", lambda clips: np.save(voice_id.PRINT, [1.0])
    )
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    c = TestClient(app, base_url="http://127.0.0.1")
    assert c.get("/v1/ultron/voice").json() == {
        "enrolled": False,
        "lines": voice_id.LINES,
    }

    def wav(secs):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
            w.writeframes(b"\0\0" * int(16000 * secs))
        return buf.getvalue()

    short = {f"clip{i}": (f"{i}.wav", wav(0.5)) for i in range(3)}
    assert c.post("/v1/ultron/voice", files=short).status_code == 400
    good = {f"clip{i}": (f"{i}.wav", wav(2)) for i in range(3)}
    assert c.post("/v1/ultron/voice", files=good).json() == {"enrolled": True}
    assert (
        c.post(
            "/v1/ultron/voice", files=good, headers={"Origin": "http://evil.com"}
        ).status_code
        == 403
    )
    assert "answer any voice" in ultron_brain._instant("t", "Ultron, forget my voice.")
    assert not voice_id.PRINT.exists()
    assert "nothing to forget" in ultron_brain._instant("t", "forget my voice")
    assert "voice setup" in ultron_brain._instant("t", "Ultron, learn my voice.")


def test_voice_check_takes_raw_pcm(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from ultron.server import ultron_brain

    monkeypatch.setattr(voice_id, "PRINT", tmp_path / "owner.npy")
    voice_id._owner.cache_clear()
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    c = TestClient(app, base_url="http://127.0.0.1")
    pcm = np.zeros(48000 * 2, np.int16).tobytes()  # 2 s at 48 kHz
    url = "/v1/ultron/voice/check?rate=48000"
    assert c.post(url, content=pcm).json() == {"owner": True, "score": None}
    monkeypatch.setattr(voice_id, "active", lambda: True)
    got = []
    monkeypatch.setattr(voice_id, "score", lambda clip: got.append(len(clip)) or 0.1)
    assert c.post(url, content=pcm).json()["owner"] is False
    assert got == [32000]  # resampled to 16 kHz
    voice_id._owner.cache_clear()


def test_phase12_assess_clip_verify_states_and_no_raw_audio(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_id, "DIR", tmp_path)
    monkeypatch.setattr(voice_id, "MODEL", tmp_path / "m.onnx")
    monkeypatch.setattr(voice_id, "PRINT", tmp_path / "owner.npy")
    monkeypatch.setattr(voice_id, "PROFILE", tmp_path / "profile.json")
    voice_id.MODEL.write_bytes(b"fake-onnx")
    voice_id._owner.cache_clear()
    voice_id._profile_meta.cache_clear()

    rng = np.random.default_rng(1)
    # 2.5s synthetic speech-like burst surrounded by silence
    quiet_pad = rng.normal(0.0, 0.0005, 8000).astype(np.float32)
    tone_t = np.arange(32000, dtype=np.float32) / 16000.0
    speech_like = (
        0.12 * np.sin(2 * np.pi * 180.0 * tone_t)
        + 0.05 * np.sin(2 * np.pi * 420.0 * tone_t)
    ).astype(np.float32)
    good_clip = np.concatenate([quiet_pad, speech_like, quiet_pad])

    rep_good = voice_id.assess_clip(good_clip)
    assert rep_good["speech_s"] >= 1.5
    assert rep_good["snr_db"] > 10.0

    pure_noise = rng.normal(0.0, 0.003, 32000).astype(np.float32)
    rep_noise = voice_id.assess_clip(pure_noise)
    assert rep_noise["speech_s"] < 0.7

    # Mock deterministic embeddings: owner ~ [1,0,0,0], impostor ~ [0,1,0,0], borderline ~ [0.40, 0.91, 0, 0]
    owner_vec = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    impostor_vec = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
    borderline_vec = np.array([0.39, 0.9208, 0.0, 0.0], dtype=np.float32)

    state = {"mode": "owner"}

    def fake_embed(clip):
        if state["mode"] == "owner":
            return owner_vec
        if state["mode"] == "impostor":
            return impostor_vec
        return borderline_vec

    monkeypatch.setattr(voice_id, "embed", fake_embed)
    res = voice_id.enroll_with_report(
        [good_clip, good_clip, good_clip], creator="Jockin"
    )
    assert res["enrolled"] is True
    assert res["kept_clips"] == 3
    # No raw WAV files stored on disk
    assert not list(tmp_path.glob("*.wav"))
    assert voice_id.PROFILE.exists() and voice_id.PRINT.exists()

    assert voice_id.verify(good_clip)["status"] == "KNOWN_SPEAKER"
    state["mode"] = "impostor"
    assert voice_id.verify(good_clip)["status"] == "UNKNOWN_SPEAKER"
    state["mode"] = "borderline"
    assert voice_id.verify(good_clip)["status"] == "UNCERTAIN"
    # Pure noise and very short clips must return UNCERTAIN, never false-accept
    state["mode"] = "owner"
    assert voice_id.verify(pure_noise)["status"] == "UNCERTAIN"
    assert voice_id.verify(good_clip[:8000])["status"] == "UNCERTAIN"

    assert voice_id.forget() is True
    assert not voice_id.PRINT.exists() and not voice_id.PROFILE.exists()


def test_phase12_brain_speaker_policy_and_status_routes(tmp_path, monkeypatch):
    import pytest

    pytest.importorskip("faster_whisper")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from ultron.server import ultron_brain

    monkeypatch.setattr(voice_id, "DIR", tmp_path)
    monkeypatch.setattr(voice_id, "PRINT", tmp_path / "owner.npy")
    monkeypatch.setattr(voice_id, "PROFILE", tmp_path / "profile.json")
    voice_id._owner.cache_clear()
    voice_id._profile_meta.cache_clear()

    # Known creator greeting
    greet_events = list(
        ultron_brain.reply_events(
            "p12-greet",
            [{"role": "user", "content": "Hello Ultron"}],
            local_only=True,
            speaker={
                "status": "KNOWN_SPEAKER",
                "creator": "Jockin",
                "score": 0.85,
                "known": True,
            },
        )
    )
    assert "Jockin" in "".join(e for e in greet_events if isinstance(e, str))

    # Unknown speaker: blocked on private/destructive tools without dropping conversation
    unk_block = list(
        ultron_brain.reply_events(
            "p12-unk",
            [{"role": "user", "content": "lock my PC"}],
            local_only=True,
            speaker={"status": "UNKNOWN_SPEAKER", "score": 0.08, "known": False},
        )
    )
    unk_text = "".join(e for e in unk_block if isinstance(e, str))
    assert "UNKNOWN_SPEAKER" in unk_text or "not match" in unk_text.lower()

    # Uncertain speaker: asks clearly on sensitive tool (mock LLM so test never hits live Ollama)
    def _fake_local(messages, tools=False, max_tokens=700):
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "tc-unc-email",
                    "function": {"name": "check_email", "arguments": {"limit": 5}},
                }
            ],
        }

    def _fake_local_stream(messages, tools=False):
        if False:
            yield ""
        return _fake_local(messages, tools=tools)

    monkeypatch.setattr(ultron_brain, "_local", _fake_local)
    monkeypatch.setattr(ultron_brain, "_local_stream", _fake_local_stream)
    unc_block = list(
        ultron_brain.reply_events(
            "p12-unc",
            [{"role": "user", "content": "check my email"}],
            local_only=True,
            speaker={"status": "UNCERTAIN", "score": 0.37, "known": False},
        )
    )
    assert "UNCERTAIN" in "".join(e for e in unc_block if isinstance(e, str))

    # Sensitive confirmation still enforced even for KNOWN_SPEAKER
    gate = ultron_brain._speaker_gate_message("p12-none", "delete_file")
    assert (
        gate is None
    )  # not blocked by unknown check when speaker not set; _DRAFTS handles interactive confirm

    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    c = TestClient(app, base_url="http://127.0.0.1")
    st = c.get("/v1/ultron/voice/status").json()
    assert (
        "known_threshold" in st
        and "unknown_threshold" in st
        and len(st["lines"]) == len(voice_id.LINES)
    )

    pcm = np.zeros(32000, np.int16).tobytes()
    vr = c.post("/v1/ultron/voice/verify?rate=16000", content=pcm).json()
    assert vr["status"] == "UNCERTAIN" and vr["reason"] == "not_enrolled"
