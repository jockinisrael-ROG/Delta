"""DELTA's voice: a deep Edge neural voice plus a metallic, layered effect.

Used by the desktop app, the HUD (/v1/ultron/speak) and Telegram voice notes.
ponytail: plain numpy/scipy filters (comb + doubling + ring mod), no DSP library.
Tune with DELTA_VOICE / DELTA_PITCH / DELTA_FX (or legacy ULTRON_VOICE / ULTRON_PITCH / ULTRON_FX; 0 = clean, 1 = default, 2 = heavy).
"""

from __future__ import annotations

import asyncio
import io
import os
import re
import sys
import threading

import numpy as np

VOICE = os.environ.get("ULTRON_VOICE", "en-US-ChristopherNeural")
PITCH = os.environ.get("ULTRON_PITCH", "-12Hz")
RATE = os.environ.get("ULTRON_RATE", "-6%")
# Hindi (Devanagari) read by an English voice comes out mangled: it gets a Hindi voice.
HINDI_VOICE = os.environ.get("ULTRON_HINDI_VOICE", "hi-IN-MadhurNeural")


def fx(audio: np.ndarray, sr: int, amount: float | None = None) -> np.ndarray:
    """Metallic resonance + a second, slightly late voice + a faint digital buzz."""
    from scipy.signal import butter, lfilter

    k = float(os.environ.get("ULTRON_FX", "1")) if amount is None else amount
    x = audio.mean(axis=1) if audio.ndim > 1 else audio
    x = x.astype(np.float32)
    if k <= 0:
        return x
    d = int(sr * 0.0085)  # ~118 Hz comb = hollow metal-mask ring
    a = np.zeros(d + 1)
    a[0], a[d] = 1.0, -0.5
    comb = lfilter([1.0], a, x)
    late = np.concatenate([np.zeros(int(sr * 0.021), np.float32), x])[
        : len(x)
    ]  # layered "many voices"
    b, a2 = butter(2, 260 / (sr / 2))
    low = lfilter(b, a2, x)
    t = np.arange(len(x)) / sr
    ring = x * np.sin(2 * np.pi * 46 * t)
    y = x + k * (0.32 * comb + 0.28 * late + 0.55 * low + 0.12 * ring)
    peak = float(np.max(np.abs(y))) or 1.0
    return (y / peak * 0.9).astype(np.float32)


_SAPI_TLS = threading.local()


def _read_cloud_env_flag(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    try:
        from ultron.core.paths import get_config_dir

        env_path = get_config_dir() / "cloud-keys.env"
        if env_path.exists():
            for raw in env_path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    if k.strip() == name:
                        return v.strip().strip("\"'")
    except OSError:
        pass
    return ""


def _voice_mode(voice: str | None = None) -> str:
    """Resolve active Ultron TTS backend ('local' for ~10ms COM SAPI+FX or 'edge')."""
    if voice:
        v = voice.strip().lower()
        if v in {"edge", "online"}:
            return "edge"
        if v in {"local", "fast", "sapi"}:
            return "local"
        if "neural" in v:
            return "edge"
    mode = _read_cloud_env_flag("ULTRON_VOICE_BACKEND").lower()
    if mode in {"local", "fast", "sapi"}:
        return "local"
    if mode == "edge":
        return "edge"
    if (
        sys.platform == "win32"
        and _read_cloud_env_flag("ULTRON_LOCAL_ONLY").lower()
        in {"1", "true", "yes", "on"}
    ):
        return "local"
    return "edge"


def synth_local(text: str) -> tuple[np.ndarray, int]:
    """Synthesize spoken DELTA audio locally via in-process Windows SAPI + metallic FX."""
    import comtypes
    import comtypes.client

    voice_obj = getattr(_SAPI_TLS, "voice", None)
    if voice_obj is None:
        try:
            comtypes.CoInitialize()
        except OSError:
            pass
        voice_obj = comtypes.client.CreateObject("SAPI.SpVoice")
        voices = voice_obj.GetVoices()
        for i in range(voices.Count):
            item = voices.Item(i)
            if "david" in item.GetDescription().lower():
                voice_obj.Voice = item
                break
        try:
            voice_obj.Rate = int(os.environ.get("ULTRON_SAPI_RATE", "1"))
        except ValueError:
            voice_obj.Rate = 1
        _SAPI_TLS.voice = voice_obj

    stream = comtypes.client.CreateObject("SAPI.SpMemoryStream")
    fmt = stream.Format
    fmt.Type = 22  # SAFT22kHz16BitMono
    stream.Format = fmt
    voice_obj.AudioOutputStream = stream
    voice_obj.Speak(text)
    raw = bytes(stream.GetData())
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if not len(pcm):
        return np.zeros(0, dtype=np.float32), 22050
    return fx(pcm, 22050), 22050


def synth_edge(text: str, voice: str | None = None) -> tuple[np.ndarray, int]:
    """Edge neural voice + metallic Ultron effect (requires internet)."""
    import edge_tts
    import soundfile as sf

    async def grab() -> bytes:
        buf = bytearray()
        async for chunk in edge_tts.Communicate(
            text,
            HINDI_VOICE if re.search("[\u0900-\u097f]", text) else voice or VOICE,
            rate=RATE,
            pitch=PITCH,
        ).stream():
            if chunk["type"] == "audio":
                buf.extend(chunk["data"])
        return bytes(buf)

    data, sr = sf.read(io.BytesIO(asyncio.run(grab())), dtype="float32")
    return fx(data, sr), sr


def warm() -> None:
    """Import/warm the active voice libraries in the background so the first reply isn't late."""

    def load() -> None:
        import scipy.signal  # noqa: F401
        import soundfile  # noqa: F401

        if _voice_mode() == "local" and sys.platform == "win32":
            try:
                synth_local("Delta.")
                return
            except Exception:
                pass
        import edge_tts  # noqa: F401

    threading.Thread(target=load, name="ultron-voice-warm", daemon=True).start()


def synth(text: str, voice: str | None = None) -> tuple[np.ndarray, int]:
    """Text -> (mono float32 audio with the DELTA vocal effect, sample rate)."""
    has_hindi = bool(re.search("[\u0900-\u097f]", text))
    if not has_hindi and _voice_mode(voice) == "local" and sys.platform == "win32":
        try:
            return synth_local(text)
        except Exception:
            pass
    try:
        return synth_edge(text, voice=None if _voice_mode(voice) == "local" else voice)
    except Exception:
        if sys.platform == "win32":
            return synth_local(text)
        raise


def wav_bytes(
    audio: np.ndarray, sr: int, fmt: str = "WAV", subtype: str | None = None
) -> bytes:
    import soundfile as sf

    out = io.BytesIO()
    sf.write(out, audio, sr, format=fmt, subtype=subtype)
    return out.getvalue()


if __name__ == "__main__":
    import sys

    sr = 24000
    tone = np.sin(2 * np.pi * 220 * np.arange(sr) / sr).astype(np.float32) * 0.5
    y = fx(tone, sr)
    assert (
        y.shape == tone.shape and np.max(np.abs(y)) <= 0.91 and not np.allclose(y, tone)
    )
    assert np.allclose(fx(tone, sr, 0), tone)
    print("ultron fx ok")
    if len(sys.argv) > 1:  # python -m ultron.ultron_voice out.wav "text"
        a, r = synth(
            sys.argv[2] if len(sys.argv) > 2 else "I am DELTA. How can I help, sir?"
        )
        open(sys.argv[1], "wb").write(wav_bytes(a, r))
        print("wrote", sys.argv[1])
