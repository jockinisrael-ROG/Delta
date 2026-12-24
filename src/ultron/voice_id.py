"""Local speaker verification and voice enrollment for DELTA.

Model: WeSpeaker ResNet34-LM trained on VoxCeleb (CC BY 4.0), run locally via onnxruntime.
All audio processing, VAD speech gating, embedding extraction, and profile storage
remain 100% on-device with zero external uploads and no retained raw recordings.

Limitations: Text-to-speech, recorded replay, or close voice mimicry are not defended
against by cosine embedding verification alone; voice identity never authorizes sensitive
actions (file deletion, sending email, OS power/admin actions) without explicit
interactive confirmation.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from ultron.core.paths import get_config_dir

log = logging.getLogger("ultron.voice_id")
DIR = get_config_dir() / "voiceid"
MODEL = DIR / "voxceleb_resnet34_LM.onnx"
PRINT = DIR / "owner.npy"
PROFILE = DIR / "profile.json"

# Backwards-compatible default threshold + three-way classification bands:
#   score >= THRESHOLD_KNOWN   -> KNOWN_SPEAKER
#   score <  THRESHOLD_UNKNOWN -> UNKNOWN_SPEAKER
#   in between / low-quality   -> UNCERTAIN
THRESHOLD = float(os.environ.get("ULTRON_VOICE_ID", "0.46"))
THRESHOLD_KNOWN = float(os.environ.get("ULTRON_VOICE_KNOWN_THRESHOLD", str(THRESHOLD)))
THRESHOLD_UNKNOWN = float(os.environ.get("ULTRON_VOICE_UNKNOWN_THRESHOLD", "0.32"))
MIN_SECONDS = 0.70  # shorter clips lack phonetic evidence -> return UNCERTAIN
MIN_VERIFY_SPEECH_S = 0.42
MIN_ENROLL_SPEECH_S = 1.2
MAX_EXEMPLARS = 8
SR = 16000

# Five diverse natural prompts across questions, commands, and varied pacing/style.
LINES = [
    "Delta, what is the weather like outside today?",
    "Delta, open my email and check if anything urgent arrived.",
    "Delta, set a timer for ten minutes and remind me to stretch.",
    "I'm testing my voice profile right now at a normal relaxed pace.",
    "Good evening Delta, please summarize what is currently open on my screen.",
]

URL = (
    "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM"
    "/resolve/main/voxceleb_resnet34_LM.onnx"
)
SHA256 = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"


def _restrict_path(path: Path, is_dir: bool = False) -> None:
    """Apply restrictive local file/directory permissions cleanly across platforms."""
    try:
        os.chmod(path, 0o700 if is_dir else 0o600)
    except OSError:
        pass
    if os.name == "nt":
        # Best-effort Windows ACL restriction to current user only (no external elevation).
        try:
            import subprocess

            user = os.environ.get("USERNAME", "").strip()
            if user:
                subprocess.run(
                    ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(F)"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        except Exception:
            pass


def _to_mono_float(audio: np.ndarray) -> np.ndarray:
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=-1)
    if arr.size == 0:
        return arr
    # Normalize int16-scale inputs cleanly if passed without dividing by 32768
    peak = float(np.max(np.abs(arr)))
    if peak > 2.0:
        arr = arr / 32768.0
    arr = arr - float(np.mean(arr))  # remove DC offset
    return np.clip(arr, -1.0, 1.0).astype(np.float32)


def _frame_energies(x: np.ndarray, frame_len: int = 400, hop: int = 160) -> np.ndarray:
    if len(x) < frame_len:
        return np.array([float(np.mean(x * x))] if len(x) else [0.0], dtype=np.float32)
    n = 1 + (len(x) - frame_len) // hop
    idx = np.arange(frame_len)[None, :] + hop * np.arange(n)[:, None]
    frames = x[idx]
    return np.mean(frames * frames, axis=1).astype(np.float32)


def assess_clip(audio: np.ndarray) -> dict[str, Any]:
    """Inspect duration, active voiced speech ratio, loudness, clipping, and estimated SNR."""
    x = _to_mono_float(audio)
    dur_s = float(len(x) / SR)
    if len(x) == 0:
        return {
            "ok": False,
            "duration_s": 0.0,
            "speech_s": 0.0,
            "rms": 0.0,
            "peak": 0.0,
            "snr_db": 0.0,
            "clipped_ratio": 0.0,
            "issues": ["empty_audio"],
        }

    energies = _frame_energies(x)
    noise_floor = max(float(np.percentile(energies, 20)), 1e-8)
    peak_e = max(float(np.max(energies)), noise_floor)
    # Speech frames stand above both the stationary noise floor and a mild relative peak floor.
    speech_gate = max(noise_floor * 3.2, peak_e * 0.04, 1.2e-5)
    mask = energies > speech_gate
    speech_frames = int(np.sum(mask))
    speech_s = float(speech_frames * 0.01)  # 10 ms hop

    speech_power = float(np.mean(energies[mask])) if speech_frames else noise_floor
    snr_db = float(10.0 * np.log10(max(speech_power, 1e-9) / max(noise_floor, 1e-9)))
    rms = float(np.sqrt(np.mean(x * x)))
    peak = float(np.max(np.abs(x)))
    clipped_ratio = float(np.mean(np.abs(x) >= 0.98))

    issues: list[str] = []
    if speech_s < MIN_ENROLL_SPEECH_S:
        issues.append("too_short_speech")
    if rms < 0.008 or peak < 0.03:
        issues.append("too_quiet")
    if clipped_ratio > 0.03:
        issues.append("clipped")
    if snr_db < 6.0:
        issues.append("noisy")

    return {
        "ok": not issues,
        "duration_s": round(dur_s, 3),
        "speech_s": round(speech_s, 3),
        "rms": round(rms, 4),
        "peak": round(peak, 4),
        "snr_db": round(snr_db, 2),
        "clipped_ratio": round(clipped_ratio, 4),
        "issues": issues,
    }


def extract_speech(audio: np.ndarray) -> tuple[np.ndarray, dict[str, Any]]:
    """Extract active speech samples with hangover padding and normalize amplitude."""
    x = _to_mono_float(audio)
    info = assess_clip(x)
    if len(x) < 400:
        return x, info

    energies = _frame_energies(x)
    noise_floor = max(float(np.percentile(energies, 20)), 1e-8)
    peak_e = max(float(np.max(energies)), noise_floor)
    gate = max(noise_floor * 3.0, peak_e * 0.035, 1.2e-5)
    active = energies > gate

    # Add +/- 80 ms hangover around detected speech frames to preserve word boundaries.
    if np.any(active):
        dilated = (
            np.convolve(
                active.astype(np.int32), np.ones(17, dtype=np.int32), mode="same"
            )
            > 0
        )
        sample_mask = np.zeros(len(x), dtype=bool)
        for idx, on in enumerate(dilated):
            if on:
                s0 = idx * 160
                sample_mask[s0 : min(len(x), s0 + 400)] = True
        voiced = x[sample_mask]
        if len(voiced) >= int(0.65 * SR):
            x = voiced

    # Gain normalization handles soft/distant vs close microphone recordings uniformly.
    rms = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
    if rms > 1e-5:
        gain = min(0.08 / rms, 12.0)
        x = np.clip(x * gain, -0.95, 0.95).astype(np.float32)
    return x, info


@lru_cache(maxsize=1)
def _mel_bank() -> np.ndarray:
    """Kaldi's 80 triangular mel filters over 256 FFT bins (20 Hz to 8 kHz)."""

    def mel(f):
        return 1127.0 * np.log(1.0 + np.asarray(f) / 700.0)

    edges = np.linspace(mel(20.0), mel(SR / 2), 82)
    bins = mel(np.arange(256) * SR / 512)
    lo, mid, hi = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    up = (bins - lo) / (mid - lo)
    down = (hi - bins) / (hi - mid)
    return np.maximum(0.0, np.minimum(up, down))  # (80, 256)


def fbank(audio: np.ndarray) -> np.ndarray:
    """(frames, 80) log-mel features, mean-normalized, like Kaldi/WeSpeaker."""
    x = audio.astype(np.float64) * 32768.0
    n = 1 + (len(x) - 400) // 160
    frames = x[np.arange(400)[None, :] + 160 * np.arange(n)[:, None]]
    frames -= frames.mean(axis=1, keepdims=True)
    frames[:, 1:] -= 0.97 * frames[:, :-1].copy()
    frames[:, 0] *= 0.03
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85
    power = np.abs(np.fft.rfft(frames * window, 512)) ** 2
    feats = np.log(np.maximum(power[:, :256] @ _mel_bank().T, 1.19e-7))
    return (feats - feats.mean(axis=0)).astype(np.float32)


def ensure_model() -> bool:
    """Download the 26 MB model once (fixed URL, hash-checked). True if present."""
    if MODEL.exists():
        return True
    import httpx

    try:
        DIR.mkdir(parents=True, exist_ok=True)
        _restrict_path(DIR, is_dir=True)
        tmp = MODEL.with_suffix(".part")
        r = httpx.get(URL, follow_redirects=True, timeout=120)
        r.raise_for_status()
        tmp.write_bytes(r.content)
        if hashlib.sha256(tmp.read_bytes()).hexdigest() != SHA256:
            tmp.unlink(missing_ok=True)
            log.warning("Voice model download didn't match its checksum")
            return False
        tmp.replace(MODEL)
        _restrict_path(MODEL, is_dir=False)
        return True
    except Exception as exc:
        log.warning("Voice model download failed: %s", exc)
        return False


@lru_cache(maxsize=1)
def _session():
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = min(4, os.cpu_count() or 2)
    return ort.InferenceSession(
        str(MODEL), sess_options=opts, providers=["CPUExecutionProvider"]
    )


def _embed_raw(audio: np.ndarray) -> np.ndarray:
    out = _session().run(None, {"feats": fbank(audio)[None]})[0][0]
    norm = float(np.linalg.norm(out))
    return (out / norm) if norm > 0 else out


def embed(audio: np.ndarray) -> np.ndarray:
    """Unit-length 256-dim speaker embedding with VAD speech extraction and multi-window pooling."""
    speech, _info = extract_speech(audio)
    if len(speech) < 800:
        speech = _to_mono_float(audio)
    vecs = [_embed_raw(speech)]
    # Variable-length robustness: average sliding 2.5s windows for longer speech clips.
    win = int(2.5 * SR)
    step = int(1.25 * SR)
    if len(speech) > int(3.5 * SR):
        for off in range(0, len(speech) - win + 1, step):
            vecs.append(_embed_raw(speech[off : off + win]))
            if len(vecs) >= 6:
                break
    mean = np.mean(vecs, axis=0)
    norm = float(np.linalg.norm(mean))
    return (mean / norm).astype(np.float32) if norm > 0 else mean.astype(np.float32)


def enroll_with_report(
    clips: list[np.ndarray],
    *,
    creator: str = "",
    allow_low_quality: bool = False,
) -> dict[str, Any]:
    """Evaluate clip quality, compute multi-sample speaker profile, and save locally without raw audio."""
    reports: list[dict[str, Any]] = []
    valid_vecs: list[np.ndarray] = []
    good_durations: list[float] = []
    snrs: list[float] = []

    for idx, clip in enumerate(clips):
        rep = assess_clip(clip)
        rep["index"] = idx + 1
        reports.append(rep)
        if rep["speech_s"] < 0.7 and not allow_low_quality:
            continue
        vec = embed(clip)
        valid_vecs.append(vec)
        good_durations.append(rep["speech_s"])
        snrs.append(rep["snr_db"])

    if not valid_vecs:
        return {
            "enrolled": False,
            "reason": "no_usable_speech",
            "clip_reports": reports,
            "kept_clips": 0,
        }

    # Check intra-speaker consistency across enrollment clips to reject mixed/bad sets.
    mat = np.stack(valid_vecs)
    centroid_raw = np.mean(mat, axis=0)
    centroid = centroid_raw / max(float(np.linalg.norm(centroid_raw)), 1e-8)
    sims = [float(v @ centroid) for v in valid_vecs]
    mean_intra = float(np.mean(sims))
    if len(valid_vecs) >= 3 and not allow_low_quality:
        # Keep clips consistent with the dominant speaker (>= 0.40 to preliminary centroid).
        filtered = [v for v, s in zip(valid_vecs, sims) if s >= 0.38]
        if len(filtered) >= 2:
            valid_vecs = filtered
            mat = np.stack(valid_vecs)
            centroid_raw = np.mean(mat, axis=0)
            centroid = centroid_raw / max(float(np.linalg.norm(centroid_raw)), 1e-8)
            mean_intra = float(np.mean([float(v @ centroid) for v in valid_vecs]))

    DIR.mkdir(parents=True, exist_ok=True)
    _restrict_path(DIR, is_dir=True)
    np.save(PRINT, centroid.astype(np.float32))
    _restrict_path(PRINT, is_dir=False)

    creator_clean = (creator or os.environ.get("ULTRON_CREATOR") or "").strip()[:60]
    meta = {
        "model": MODEL.name,
        "creator": creator_clean,
        "num_clips": len(valid_vecs),
        "mean_speech_s": round(float(np.mean(good_durations)), 2)
        if good_durations
        else 0.0,
        "mean_snr_db": round(float(np.mean(snrs)), 2) if snrs else 0.0,
        "intra_similarity": round(mean_intra, 4),
        "known_threshold": THRESHOLD_KNOWN,
        "unknown_threshold": THRESHOLD_UNKNOWN,
        "exemplars": [v.astype(float).tolist() for v in valid_vecs[:MAX_EXEMPLARS]],
    }
    PROFILE.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    _restrict_path(PROFILE, is_dir=False)
    _owner.cache_clear()
    _profile_meta.cache_clear()

    return {
        "enrolled": True,
        "creator": creator_clean,
        "kept_clips": len(valid_vecs),
        "total_clips": len(clips),
        "mean_speech_s": meta["mean_speech_s"],
        "mean_snr_db": meta["mean_snr_db"],
        "intra_similarity": meta["intra_similarity"],
        "clip_reports": reports,
    }


def enroll(clips: list[np.ndarray]) -> None:
    """Save the owner's voiceprint: multi-clip speaker embedding profile."""
    res = enroll_with_report(clips, allow_low_quality=True)
    if not res.get("enrolled"):
        raise ValueError("Could not build speaker profile from provided clips.")


def forget() -> bool:
    """Delete stored voiceprint & profile metadata. True if any profile existed."""
    had = PRINT.exists() or PROFILE.exists()
    PRINT.unlink(missing_ok=True)
    PROFILE.unlink(missing_ok=True)
    _owner.cache_clear()
    _profile_meta.cache_clear()
    return had


@lru_cache(maxsize=1)
def _owner() -> np.ndarray | None:
    return np.load(PRINT) if PRINT.exists() else None


@lru_cache(maxsize=1)
def _profile_meta() -> dict[str, Any]:
    if not PROFILE.exists():
        return {}
    try:
        return json.loads(PROFILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def profile_summary() -> dict[str, Any]:
    """Return safe public metadata about the local voice profile (no raw vectors/audio)."""
    meta = _profile_meta()
    return {
        "enrolled": active(),
        "model": MODEL.name,
        "model_present": MODEL.exists(),
        "creator": meta.get("creator") or os.environ.get("ULTRON_CREATOR", "").strip(),
        "num_clips": meta.get("num_clips", 1 if PRINT.exists() else 0),
        "mean_speech_s": meta.get("mean_speech_s"),
        "mean_snr_db": meta.get("mean_snr_db"),
        "intra_similarity": meta.get("intra_similarity"),
        "known_threshold": THRESHOLD_KNOWN,
        "unknown_threshold": THRESHOLD_UNKNOWN,
        "limitations": (
            "Local cosine speaker embeddings do not defend against recorded replay or high-fidelity "
            "synthetic voice clones; sensitive actions always require interactive confirmation."
        ),
    }


def active() -> bool:
    return MODEL.exists() and _owner() is not None


def score(audio: np.ndarray) -> float | None:
    """Blended cosine similarity (-1..1) vs owner centroid & exemplars, or None if unavailable."""
    if not active() or len(audio) < MIN_SECONDS * SR:
        return None
    owner = _owner()
    if owner is None:
        return None
    vec = embed(audio)
    cos_centroid = float(vec @ owner)
    exemplars_raw = _profile_meta().get("exemplars") or []
    if exemplars_raw:
        try:
            ex_sims = [
                float(vec @ np.asarray(ev, dtype=np.float32)) for ev in exemplars_raw
            ]
            return 0.70 * cos_centroid + 0.30 * max(ex_sims)
        except Exception:
            pass
    return cos_centroid


def verify(audio: np.ndarray) -> dict[str, Any]:
    """Verify live audio and return KNOWN_SPEAKER, UNKNOWN_SPEAKER, or UNCERTAIN."""
    if not active():
        return {
            "status": "UNCERTAIN",
            "score": None,
            "known": True,  # unconfigured voice ID preserves open access
            "reason": "not_enrolled",
            "speech_s": 0.0,
            "snr_db": 0.0,
        }

    info = assess_clip(audio)
    if len(audio) < MIN_SECONDS * SR or info["speech_s"] < MIN_VERIFY_SPEECH_S:
        return {
            "status": "UNCERTAIN",
            "score": None,
            "known": False,
            "reason": "insufficient_speech",
            "speech_s": info["speech_s"],
            "snr_db": info["snr_db"],
        }

    # Pure stationary noise or heavily drowned audio should return UNCERTAIN, not guess.
    if info["snr_db"] < 3.0 and info["rms"] < 0.015:
        return {
            "status": "UNCERTAIN",
            "score": None,
            "known": False,
            "reason": "noise_dominated",
            "speech_s": info["speech_s"],
            "snr_db": info["snr_db"],
        }

    s = score(audio)
    if s is None:
        return {
            "status": "UNCERTAIN",
            "score": None,
            "known": False,
            "reason": "no_score",
            "speech_s": info["speech_s"],
            "snr_db": info["snr_db"],
        }

    if s >= THRESHOLD_KNOWN:
        status = "KNOWN_SPEAKER"
        known = True
        reason = "matched_profile"
    elif s < THRESHOLD_UNKNOWN:
        status = "UNKNOWN_SPEAKER"
        known = False
        reason = "below_unknown_threshold"
    else:
        status = "UNCERTAIN"
        known = False
        reason = "borderline_similarity"

    log.info(
        "Voice verify -> %s score=%.3f (known>=%.2f, unknown<%.2f, speech=%.2fs, snr=%.1fdB)",
        status,
        s,
        THRESHOLD_KNOWN,
        THRESHOLD_UNKNOWN,
        info["speech_s"],
        info["snr_db"],
    )
    return {
        "status": status,
        "score": round(float(s), 4),
        "known": known,
        "reason": reason,
        "speech_s": info["speech_s"],
        "snr_db": info["snr_db"],
    }


def is_owner(audio: np.ndarray) -> bool:
    """True unless voice ID is active and the speaker does not match KNOWN_SPEAKER (or compatibility threshold)."""
    try:
        s = score(audio)
    except Exception as exc:  # a broken model must never make Ultron deaf
        log.warning("Voice ID failed: %s", exc)
        return True
    if s is not None:
        log.info("Voice ID score %.2f (threshold %.2f)", s, THRESHOLD)
    return s is None or s >= THRESHOLD


def _cli(argv: list[str]) -> int:
    """Interactive local CLI for voice enrollment, status, verification, and reset."""
    cmd = (argv[0].lower() if argv else "status").strip()
    if cmd == "status":
        print(json.dumps(profile_summary(), indent=2))
        return 0
    if cmd == "forget":
        print("Removed voice profile:" if forget() else "No voice profile existed.")
        return 0
    if cmd == "enroll":
        import io
        import wave

        from ultron.speech.voice_io import record_until_silence

        if not ensure_model():
            print("Speaker verification model unavailable.", file=sys.stderr)
            return 1
        creator = input("Creator name (Enter to skip/keep default): ").strip()
        clips: list[np.ndarray] = []
        print(
            f"\nRecording {len(LINES)} varied speech samples locally (no audio stored on disk)."
        )
        for i, line in enumerate(LINES, 1):
            while True:
                input(
                    f'\n[{i}/{len(LINES)}] Press Enter, then read naturally:\n  "{line}"\n> '
                )
                print("Recording... speak now (pauses stop automatically).")
                wav_bytes = record_until_silence(
                    silence_seconds=1.1, startup_silence_seconds=5.0, max_seconds=12
                )
                with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                    pcm = (
                        np.frombuffer(
                            wf.readframes(wf.getnframes()), dtype=np.int16
                        ).astype(np.float32)
                        / 32768.0
                    )
                rep = assess_clip(pcm)
                print(
                    f"Quality: ok={rep['ok']} | speech={rep['speech_s']}s | snr={rep['snr_db']}dB | issues={rep['issues']}"
                )
                if rep["speech_s"] >= MIN_ENROLL_SPEECH_S:
                    ans = input("Keep this sample? [Y/r(etry)]: ").strip().lower()
                    if ans != "r":
                        clips.append(pcm)
                        break
                else:
                    print("Sample had too little active speech; please try again.")
        res = enroll_with_report(clips, creator=creator)
        print("\nEnrollment result:", json.dumps(res, indent=2))
        return 0 if res.get("enrolled") else 1
    if cmd == "verify":
        import io
        import wave

        from ultron.speech.voice_io import record_until_silence

        if not active():
            print(
                "No voice profile enrolled yet. Run: python -m ultron.voice_id enroll"
            )
            return 1
        input(
            "Press Enter and speak any sentence to verify against enrolled profile... "
        )
        wav_bytes = record_until_silence(
            silence_seconds=1.1, startup_silence_seconds=5.0, max_seconds=10
        )
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            pcm = (
                np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(
                    np.float32
                )
                / 32768.0
            )
        print(json.dumps(verify(pcm), indent=2))
        return 0
    print("Usage: python -m ultron.voice_id [status|enroll|verify|forget]")
    return 2


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
