"""Ultron desktop app: a tray icon that keeps Ultron running in the background
and always listening for "Ultron".

Run:  .venv\\Scripts\\pythonw.exe -m ultron.ultron_desktop
(the tray menu can also make it start with Windows).

Privacy by design:
- Microphone audio never leaves this PC. The wake word (openWakeWord) and
  speech-to-text (faster-whisper) both run locally. Only the sentence you say
  after "Ultron" is sent, as text, to the Ultron server on 127.0.0.1.
- After a reply Ultron listens for a follow-up for a few seconds only, so
  nearby conversation isn't transcribed and sent to the cloud.
- "Private voice" in the tray speaks with the offline Windows voice, so reply
  text isn't sent to Microsoft's online neural voice either.
- The mic pauses while the HUD page is listening (no double answers), and
  "Listening" in the tray turns it off completely.
"""

from __future__ import annotations

import collections
import ctypes
import difflib
import json
import logging
import math
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx
import numpy as np

from ultron import voice_id
from ultron.core.paths import get_config_dir

ROOT = Path(__file__).resolve().parents[2]
HOME_DIR = get_config_dir()
KEYS = HOME_DIR / "cloud-keys.env"
SETTINGS = HOME_DIR / "desktop.json"
API = "http://127.0.0.1:8000"
HUD_PORT = 5173  # ensure_services moves API/HUD to free ports if other apps hold these
HUD = "http://localhost:5173/ultron"  # vite binds IPv6 localhost; 127.0.0.1 gives a network error
SR = 16000
CHUNK = 1280  # 80 ms, openWakeWord's frame size
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

log = logging.getLogger("ultron.desktop")

_DEFAULTS = {
    "listening": True,
    "private_voice": False,
    "mic": "",
    "voice": "",  # "" = DELTA voice
    "wake_word": "Delta",
    "wake_threshold": 0.5,
    "follow_up_s": 12,
    "pause_s": 0.95,
    "owner_only": False,
}
_HALLUCINATION = re.compile(
    r"^\W*(thank you|thanks for watching|you|bye|\.+|okay)\W*$", re.I
)
_STOP = re.compile(
    r"^\W*(stop|wait|enough|quiet|shut up|cancel|ruko|bas|chup)\b\W*$", re.I
)
# Speech-to-text spellings of "Delta" (plus legacy "Ultron" only if explicitly configured).
_DELTA_EXACT = r"(delta)"
_DELTA_VARIANTS = r"(del ta|deltah|dahlta|deltar|delter|delto|deta|the alta)"
_DELTA_BORDERLINE = r"(dada)"
_ULTRON = r"(delta|del ta|deltah|dahlta|deltar|delter|delto|deta|the alta|ultron|ultrons|iron ?tron|iron throne|ultran|ultrin|eltron|ultren|altron|altran|alltron|all tron|ul tron|ultra on|ultraon|old ron|ultrón)"
_WAKE_PREFIX = re.compile(
    r"^\W*(hey|hi|he|okay|ok|hello)?\W*"
    + r"(delta|del ta|deltah|dahlta|deltar|delter|delto|deta|the alta|dada|ultron|ultrons|ultran|eltron|altron)"
    + r"\b\W*",
    re.I,
)
_WAKE_ANY = re.compile(r"\b" + _ULTRON + r"\b", re.I)

LISTENER_MACHINE_MAP = {
    "starting": "STARTING",
    "idle": "IDLE_LISTENING",
    "follow": "COMMAND_LISTENING",
    "hearing": "COMMAND_LISTENING",
    "thinking": "COMMAND_PROCESSING",
    "executing": "COMMAND_PROCESSING",
    "speaking": "RESPONSE",
    "paused": "PAUSED",
    "error": "DISCONNECTED",
}


def configured_wake_word(settings: dict | None = None) -> str:
    env_word = (
        os.environ.get("DELTA_WAKE_WORD") or os.environ.get("ULTRON_WAKE_WORD") or ""
    ).strip()
    if env_word:
        return env_word
    val = str((settings or {}).get("wake_word") or "Delta").strip()
    return val or "Delta"


def build_wake_patterns(
    wake_word: str = "Delta",
) -> tuple[re.Pattern[str], re.Pattern[str], re.Pattern[str], re.Pattern[str]]:
    w = (wake_word or "Delta").strip()
    w_esc = re.escape(w)
    if w.lower() == "delta":
        exact = re.compile(r"\b" + _DELTA_EXACT + r"\b", re.I)
        variants = re.compile(r"\b" + _DELTA_VARIANTS + r"\b", re.I)
        border = re.compile(r"\b" + _DELTA_BORDERLINE + r"\b", re.I)
        prefix = re.compile(
            r"^\W*(hey|hi|he|okay|ok|hello)?\W*"
            r"(delta|del ta|deltah|dahlta|deltar|delter|delto|deta|the alta|dada)\b\W*",
            re.I,
        )
        return prefix, exact, variants, border
    exact = re.compile(r"\b" + w_esc + r"\b", re.I)
    variants = _WAKE_ANY if w.lower() == "ultron" else exact
    border = re.compile(r"(?!x)x")
    prefix = re.compile(r"^\W*(hey|hi|he|okay|ok|hello)?\W*" + w_esc + r"\b\W*", re.I)
    return prefix, exact, variants, border


def strip_wake_prefix(text: str, wake_word: str = "Delta") -> str:
    prefix, _, _, _ = build_wake_patterns(wake_word)
    cleaned = prefix.sub("", text or "").strip()
    return (
        _WAKE_PREFIX.sub("", cleaned).strip()
        if cleaned == (text or "").strip()
        else cleaned
    )


def score_wake_match(
    heard: str,
    wake_word: str = "Delta",
    *,
    avg_logprob: float | None = None,
    no_speech_prob: float | None = None,
    threshold: float = 0.5,
) -> tuple[bool, float, str]:
    """Score wake-word hypothesis in [0.0, 1.0] combining lexical similarity & acoustic probs."""
    clean = (heard or "").strip()
    if not clean:
        return False, 0.0, ""
    _, exact_re, var_re, border_re = build_wake_patterns(wake_word)
    match_factor = 0.0
    if exact_re.search(clean):
        match_factor = 1.0
    elif var_re.search(clean):
        match_factor = 0.86
    elif border_re.search(clean):
        match_factor = 0.68
    else:
        target = wake_word.lower().strip()
        best_ratio = 0.0
        for tok in re.findall(r"[a-z]{3,}", clean.lower()):
            r = difflib.SequenceMatcher(None, tok, target).ratio()
            if r > best_ratio:
                best_ratio = r
        if best_ratio >= 0.78:
            match_factor = 0.80
        elif best_ratio >= 0.68:
            match_factor = 0.64
    if match_factor <= 0.0:
        return False, 0.0, clean
    acoustic = 0.85
    if avg_logprob is not None:
        acoustic = max(0.28, min(1.0, (float(avg_logprob) + 1.8) / 1.65))
    if no_speech_prob is not None:
        speech_prob = max(0.15, min(1.0, 1.0 - max(0.0, float(no_speech_prob) - 0.15)))
        acoustic *= speech_prob
    confidence = round(min(1.0, max(0.0, match_factor * (0.35 + 0.65 * acoustic))), 3)
    return confidence >= float(threshold), confidence, clean


_STT_HINTS = (
    "Delta, Hello Delta, first account, second account, third account, last account, "
    "next account, previous account, open my accounts, select the third one, "
    "Robotics and Programming, course, batch, semester, section, Notepad, Calculator, "
    "Chrome, Google, YouTube, Despacito, Punchiri, third video, third result, comments, subscribe, File Explorer, Downloads, VS Code."
)
_VIRTUAL = re.compile(
    r"virtual|oculus|vad|stereo mix|sound mapper|hands-free|cable|voicemeeter", re.I
)


# -- settings / environment --------------------------------------------------------


def load_settings() -> dict:
    try:
        s = {**_DEFAULTS, **json.loads(SETTINGS.read_text(encoding="utf-8"))}
        if s["voice"] == "en-GB-RyanNeural":  # the old Ultron voice -> Ultron's
            s["voice"] = ""
        return s
    except (OSError, ValueError):
        return dict(_DEFAULTS)


def save_settings(s: dict) -> None:
    SETTINGS.write_text(json.dumps(s, indent=1), encoding="utf-8")


def load_env() -> None:
    """Same environment as 'Start Ultron.cmd' (keys stay in memory, never logged)."""
    for k, v in {
        "OMNIROUTE_SERVER_HOST": "127.0.0.1",
        "OLLAMA_HOST": "http://127.0.0.1:11434",
        "OLLAMA_KEEP_ALIVE": "-1",
        "OLLAMA_NUM_PARALLEL": "2",
        "OLLAMA_FLASH_ATTENTION": "1",
        "ULTRON_LOCAL_ONLY": "1",
        "ULTRON_LOCAL_TOOLS": "auto",
        "ULTRON_VOICE_BACKEND": "fast",
        "ULTRON_NUM_CTX": "4096",
        "ULTRON_NUM_PREDICT": "220",
        "UV_NO_SYNC": "1",
    }.items():
        os.environ.setdefault(k, v)
    os.environ["PATH"] += os.pathsep + r"C:\Program Files\eSpeak NG"
    try:
        for line in KEYS.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if v.strip():
                    os.environ[k.strip()] = v.strip()
    except OSError:
        log.warning("No key file at %s", KEYS)


def _port_open(port: int) -> bool:
    # "localhost" resolves to both ::1 and 127.0.0.1, so this sees a server
    # bound to either family. Vite (the HUD) binds IPv6 localhost only, so a
    # 127.0.0.1-only check would wrongly report it down and open a dead URL.
    try:
        socket.create_connection(("localhost", port), 0.5).close()
        return True
    except OSError:
        return False


_CHILDREN: list[subprocess.Popen] = []


def _is_ultron(port: int) -> bool:
    try:
        return (
            "available"
            in httpx.get(f"http://127.0.0.1:{port}/v1/speech/health", timeout=2).json()
        )
    except (httpx.HTTPError, ValueError, TypeError):
        return False


_HUD_TITLE_RE = re.compile(
    r"<title>\s*(?:DELTA|Ultron)(?:\s*[—–\-:|]|\s*</title>)", re.I
)
_OPEN_HUD_LOCK = threading.Lock()


def _hud_origin(port: int) -> str | None:
    """Return the responding base URL for DELTA's HUD on *port*, preferring 127.0.0.1."""
    for host in ("127.0.0.1", "localhost"):
        origin = f"http://{host}:{port}"
        try:
            txt = httpx.get(f"{origin}/", timeout=1.5).text
            if _HUD_TITLE_RE.search(txt):
                return origin
        except httpx.HTTPError:
            continue
    return None


def _is_hud(port: int) -> bool:
    return _hud_origin(port) is not None


def _pick_port(first: int, ours, env: str) -> int:
    """`first`, unless another app already holds it: then the next free port. `env` pins it."""
    if os.environ.get(env, "").isdigit():
        return int(os.environ[env])
    for port in range(first, first + 10):
        if not _port_open(port) or ours(port):
            return port
    return first


def _api_port() -> int:
    return _pick_port(8000, _is_ultron, "ULTRON_API_PORT")


def ensure_services() -> None:
    """Start OmniRoute and the Ultron server (hidden) unless already running."""
    global API, HUD, HUD_PORT
    out = open(HOME_DIR / "desktop-services.log", "ab")  # noqa: SIM115 -- lives as long as the children
    if not _port_open(20128):
        omni = Path(os.environ.get("APPDATA", "")) / "npm" / "omniroute.cmd"
        log.info("Starting OmniRoute")
        _CHILDREN.append(
            subprocess.Popen(
                [str(omni), "--no-open"],  # nosemgrep
                cwd=Path.home(),
                stdout=out,
                stderr=out,
                creationflags=NOWIN,
            )
        )
    port = _api_port()
    API = f"http://127.0.0.1:{port}"
    HUD_PORT = _pick_port(5173, _is_hud, "ULTRON_HUD_PORT")
    HUD = f"{_hud_origin(HUD_PORT) or f'http://127.0.0.1:{HUD_PORT}'}/ultron"
    if (port, HUD_PORT) != (8000, 5173):
        log.info(
            "Default ports are used by another app; Ultron uses API %d, HUD %d",
            port,
            HUD_PORT,
        )
    api_up = _port_open(port)
    if not api_up or not _is_hud(HUD_PORT):  # API up but HUD down: start the HUD only
        log.info("Starting Ultron %s", "HUD" if api_up else "server")
        _CHILDREN.append(
            subprocess.Popen(
                [
                    str(ROOT / ".venv" / "Scripts" / "ultron.exe"),
                    "gui",
                    "--no-browser",
                    "--api-port",
                    str(port),
                    "--frontend-port",
                    str(HUD_PORT),
                ]
                + (["--no-server"] if api_up else []),
                cwd=ROOT,
                stdout=out,
                stderr=out,
                creationflags=NOWIN,
            )
        )
    for _ in range(180):
        if _port_open(20128) and _port_open(port):
            return
        time.sleep(1)
    log.warning("Services did not come up in time")


def stop_services() -> None:
    import psutil

    for p in _CHILDREN:
        try:
            for c in psutil.Process(p.pid).children(recursive=True):
                c.terminate()
            p.terminate()
        except psutil.Error:
            pass


def set_autostart(on: bool) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            exe = ROOT / ".venv" / "Scripts" / "pythonw.exe"
            winreg.SetValueEx(
                k, "DELTA", 0, winreg.REG_SZ, f'"{exe}" -m ultron.ultron_desktop'
            )
            try:
                winreg.DeleteValue(k, "Ultron")
            except FileNotFoundError:
                pass
        else:
            for val in ("DELTA", "Ultron"):
                try:
                    winreg.DeleteValue(k, val)
                except FileNotFoundError:
                    pass


def autostart_on() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            for val in ("DELTA", "Ultron"):
                try:
                    winreg.QueryValueEx(k, val)
                    return True
                except FileNotFoundError:
                    continue
            return False
    except OSError:
        return False


# -- presence ------------------------------------------------------------------------------


_PRESENCE_LOCK = threading.Lock()
_PRESENCE_PENDING: dict | None = None
_PRESENCE_SENDING = False
_LAST_LISTENER_SNAPSHOT: dict | None = None


def report_state(
    state: str,
    transcript: dict | None = None,
    listener: dict | None = None,
) -> None:
    """Tell the API our voice state, listener status, and optional live transcript for the HUD."""
    global _PRESENCE_PENDING, _PRESENCE_SENDING, _LAST_LISTENER_SNAPSHOT
    payload: dict = {"state": state}
    if transcript is not None:
        payload["transcript"] = transcript

    with _PRESENCE_LOCK:
        if isinstance(listener, dict):
            _LAST_LISTENER_SNAPSHOT = dict(listener)
        if _LAST_LISTENER_SNAPSHOT is not None:
            payload["listener"] = dict(_LAST_LISTENER_SNAPSHOT)
        # Preserve an attached transcript update if a plain state-only ping follows quickly.
        prev = _PRESENCE_PENDING
        if (
            transcript is None
            and prev
            and "transcript" in prev
            and prev.get("state") == state
        ):
            payload["transcript"] = prev["transcript"]
        _PRESENCE_PENDING = payload
        if _PRESENCE_SENDING:
            return
        _PRESENCE_SENDING = True

    def flush():
        global _PRESENCE_PENDING, _PRESENCE_SENDING
        while True:
            with _PRESENCE_LOCK:
                nxt = _PRESENCE_PENDING
                _PRESENCE_PENDING = None
                if nxt is None:
                    _PRESENCE_SENDING = False
                    return
            try:
                httpx.post(f"{API}/v1/ultron/presence", json=nxt, timeout=1.5)
            except Exception:
                pass

    threading.Thread(target=flush, daemon=True).start()


# -- voice out ------------------------------------------------------------------------

# PortAudio is reset after a mic error; playback must not run while that happens.
AUDIO_LOCK = threading.Lock()


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9']+", text.lower()) if len(w) > 2]


def is_echo(heard: str, said: list[str]) -> bool:
    """Most of what was heard is words Ultron just spoke."""
    words, spoken = _words(heard), set(_words(" ".join(said)))
    return len(words) >= 2 and sum(w in spoken for w in words) >= 0.7 * len(words)


class Mouth:
    """Speaks sentences in order on its own thread; stop() cuts it off at once."""

    def __init__(self, settings: dict, *, start_threads: bool = True):
        self.s = settings
        self.q: queue.Queue[tuple[int, str] | None] = queue.Queue()
        # Sentences are synthesized one ahead of playback, so there's no gap between them.
        self.ready: queue.Queue[tuple[int, str, object] | None] = queue.Queue()
        self.gen = 0
        self.busy = False
        self.last_spoke = 0.0
        self.said: collections.deque = collections.deque(maxlen=8)  # (time, sentence)
        self._sapi = None
        self._out_stream = None
        self._out_sr = 0
        self._stream_lock = threading.Lock()
        self._closed = threading.Event()
        if start_threads:
            from ultron import ultron_voice

            ultron_voice.warm()  # so the first reply isn't held up by imports/COM
            threading.Thread(
                target=self._synth, daemon=True, name="ultron-voice"
            ).start()
            threading.Thread(
                target=self._loop, daemon=True, name="ultron-mouth"
            ).start()

    def close(self) -> None:
        self._closed.set()
        self.stop()
        with self._stream_lock:
            self._close_stream()
        try:
            self.q.put_nowait(None)
            self.ready.put_nowait(None)
        except queue.Full:
            pass

    def say(self, text: str) -> None:
        if re.search(r"[a-z0-9]", text, re.I):
            self.q.put((self.gen, text))

    def _close_stream(self) -> None:
        stream = self._out_stream
        self._out_stream = None
        self._out_sr = 0
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def stop(self) -> None:
        self.gen += 1
        if self._sapi is not None:
            try:
                self._sapi.Speak("", 3)  # SVSFlagsAsync | SVSFPurgeBeforeSpeak
            except Exception:
                pass

    def play_ack(self) -> None:
        """Play a crisp ~130 ms dual-tone chime without blocking TTS queues or polluting echo text."""
        try:
            sr = self._out_sr or 22050
            n1 = int(sr * 0.06)
            n2 = int(sr * 0.07)
            t1 = np.arange(n1, dtype=np.float32) / sr
            t2 = np.arange(n2, dtype=np.float32) / sr
            w1 = np.sin(2.0 * math.pi * 587.33 * t1) * np.hanning(n1)
            w2 = np.sin(2.0 * math.pi * 880.00 * t2) * np.hanning(n2)
            chime = (np.concatenate([w1, w2]) * 0.14).astype(np.float32)
            self._play_pcm((chime, sr), self.gen)
            self.last_spoke = time.time()
        except Exception:
            try:
                import winsound

                winsound.MessageBeep(winsound.MB_OK)
                self.last_spoke = time.time()
            except Exception:
                self.say("Yes?")

    def echo(self, heard: str) -> bool:
        """True when the mic only caught Ultron's own recent words (the desktop mic has no echo cancelling)."""
        return is_echo(heard, [t for at, t in self.said if time.time() - at < 20])

    @property
    def speaking(self) -> bool:
        return self.busy or not self.q.empty() or not self.ready.empty()

    def _edge(self, text: str) -> np.ndarray | None:
        from ultron import ultron_voice

        return ultron_voice.synth(text, self.s.get("voice") or None)

    def _local(self, text: str, gen: int) -> None:
        import comtypes.client

        if self._sapi is None:
            self._sapi = comtypes.client.CreateObject("SAPI.SpVoice")
        self._sapi.Speak(text, 1)  # async
        while gen == self.gen and not self._sapi.WaitUntilDone(100):
            pass

    def _synth(self) -> None:
        from ultron import ultron_voice

        if (
            not self.s["private_voice"]
            and ultron_voice._voice_mode(self.s.get("voice") or None) == "local"
        ):
            try:
                ultron_voice.synth_local("Ultron.")
            except Exception:
                pass
        while not self._closed.is_set():
            item = self.q.get()
            if item is None or self._closed.is_set():
                break
            gen, text = item
            if gen != self.gen:
                continue
            audio = None
            if not self.s["private_voice"]:
                try:
                    audio = self._edge(text)
                except Exception as exc:
                    log.warning(
                        "Online voice failed (%s); using the offline voice",
                        type(exc).__name__,
                    )
            else:
                try:
                    from ultron import ultron_voice

                    audio = ultron_voice.synth_local(text)
                except Exception:
                    audio = None
            self.ready.put((gen, text, audio))

    def _stream_is_active(self) -> bool:
        s = self._out_stream
        if s is None:
            return False
        try:
            return bool(s.active)
        except Exception:
            return False

    def _play_pcm(self, audio: tuple[np.ndarray, int], gen: int) -> None:
        """Write PCM through a persistent OutputStream so sentence startup skips the ~550 ms device-open penalty."""
        import sounddevice as sd

        pcm, sr = audio
        arr = np.asarray(pcm, dtype=np.float32).reshape(-1, 1)
        if not len(arr):
            return
        with AUDIO_LOCK, self._stream_lock:
            if (
                self._out_stream is None
                or self._out_sr != sr
                or not self._stream_is_active()
            ):
                self._close_stream()
                self._out_stream = sd.OutputStream(
                    samplerate=sr, channels=1, dtype="float32"
                )
                self._out_stream.start()
                self._out_sr = sr
            stream = self._out_stream
            chunk = 512
            for off in range(0, len(arr), chunk):
                if gen != self.gen:
                    self._close_stream()
                    break
                try:
                    stream.write(arr[off : off + chunk])
                except Exception:
                    self._close_stream()
                    if gen != self.gen:
                        break
                    stream = self._out_stream = sd.OutputStream(
                        samplerate=sr, channels=1, dtype="float32"
                    )
                    stream.start()
                    self._out_sr = sr
                    stream.write(arr[off : off + chunk])

    def _loop(self) -> None:
        import comtypes
        import sounddevice as sd

        comtypes.CoInitialize()
        # Pre-open persistent output stream at expected rate so even sentence 1 has < 5 ms audio startup.
        try:
            with AUDIO_LOCK:
                if self._out_stream is None:
                    sr = (
                        22050
                        if os.environ.get("ULTRON_VOICE_BACKEND", "fast").lower()
                        in {"fast", "local", "sapi"}
                        else 24000
                    )
                    self._out_stream = sd.OutputStream(
                        samplerate=sr, channels=1, dtype="float32"
                    )
                    self._out_stream.start()
                    self._out_sr = sr
        except Exception:
            pass
        while not self._closed.is_set():
            item = self.ready.get()
            if item is None or self._closed.is_set():
                break
            gen, text, audio = item
            if gen != self.gen:
                continue
            self.busy = True
            self.said.append((time.time(), text))
            try:
                if gen == self.gen:
                    if audio is not None:
                        self._play_pcm(audio, gen)
                    else:
                        self._local(text, gen)
            except Exception:
                self._close_stream()
                log.warning("Speaking failed", exc_info=True)
            finally:
                self.busy = False
                self.last_spoke = time.time()


# -- brain --------------------------------------------------------------------------------


def _persona(text: str, *, allow_creator: bool = True) -> str:
    from ultron.engine.openai_compat_engines import OmniRouteEngine
    from ultron.server import ultron_brain

    text = ultron_brain._post_clean(text)
    text = OmniRouteEngine._persona(text)
    creator = (
        os.environ.get("DELTA_CREATOR") or os.environ.get("ULTRON_CREATOR") or ""
    ).strip()
    if (
        creator and allow_creator
    ):  # swapped in on this PC only for verified creator / text mode
        text = re.sub(
            r"\bcreated by (my|your) creator\b",
            f"created by {creator}",
            text,
            flags=re.I,
        )
    return text


class Brain:
    SYSTEM = (
        "You are DELTA — Autonomous Desktop AI Assistant, the user's personal AI assistant, created by your creator. Address the user as 'sir'. "
        "Your manner is calm, confident, precise and helpful to the user. "
        "You are speaking out loud: answer in one to three short sentences, no lists or markdown."
    )

    def __init__(self, mouth: Mouth, app: UltronApp | None = None):
        self.mouth = mouth
        self.app = app
        self.history: list[dict] = []
        self._cancel_flag = threading.Event()
        self._http = httpx.Client(
            timeout=httpx.Timeout(connect=5.0, read=180.0, write=10.0, pool=5.0),
            limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
        )

    def cancel(self) -> None:
        """Stop current speech and notify backend to cancel any multi-step action loop."""
        self._cancel_flag.set()
        self.mouth.stop()
        try:
            self._http.post(
                f"{API}/v1/ultron/cancel",
                json={"conversation_id": "voice"},
                timeout=2,
            )
        except Exception:
            pass

    def ask(self, text: str, on_text=None, speaker: dict | None = None) -> str:
        self._cancel_flag.clear()
        if self.app is not None:
            self.app.brain_busy = True
            self.app.set_machine_state("COMMAND_PROCESSING", state="thinking")
        self.history.append({"role": "user", "content": text})
        allow_creator = not speaker or speaker.get("status") not in {
            "UNKNOWN_SPEAKER",
            "UNCERTAIN",
        }
        # Use the exact same conversation_id ("voice") and unified brain prompt pipeline as the Open Screen text UI.
        messages = list(self.history[-6:])
        gen = self.mouth.gen
        full = pending = partial = ""
        last_tr_emit = 0.0
        local_only = os.environ.get("ULTRON_LOCAL_ONLY", "1").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        body: dict[str, object] = {
            "conversation_id": "voice",
            "messages": messages,
            "events": True,
            "local_only": local_only,
        }
        if speaker is not None:
            body["speaker"] = speaker
        try:
            with self._http.stream(
                "POST",
                f"{API}/v1/ultron/reply/stream",
                json=body,
            ) as r:
                r.raise_for_status()
                for raw in r.iter_text():
                    if gen != self.mouth.gen or self._cancel_flag.is_set():
                        break
                    partial += raw
                    delta = ""
                    while "\x1e" in partial:
                        pos = partial.index("\x1e")
                        delta += partial[:pos]
                        nl = partial.find("\n", pos)
                        if nl == -1:
                            partial = partial[pos:]
                            break
                        raw_ev = partial[pos + 1 : nl]
                        partial = partial[nl + 1 :]
                        try:
                            ev = json.loads(raw_ev)
                            if self.app is not None:
                                if (
                                    ev.get("type") == "tool"
                                    and ev.get("phase") == "start"
                                ):
                                    self.app.set_state("executing")
                                elif ev.get("type") == "error":
                                    self.app.set_state("error")
                        except ValueError:
                            pass
                    else:
                        delta += partial
                        partial = ""
                    if not delta:
                        continue
                    full += delta
                    pending += delta
                    now_tr = time.monotonic()
                    if self.app is not None and (
                        now_tr - last_tr_emit >= 0.14
                        or any(c in delta for c in ".!?…।")
                    ):
                        last_tr_emit = now_tr
                        clean_reply = _persona(
                            full, allow_creator=allow_creator
                        ).strip()
                        self.app.set_machine_state("RESPONSE", state="speaking")
                        self.app.set_transcript(
                            "speaking", "ultron", clean_reply, user_text=text
                        )
                        report_state(
                            "speaking",
                            {
                                "role": "ultron",
                                "stage": "speaking",
                                "text": clean_reply,
                                "user_text": text,
                            },
                        )
                    while m := re.match(r"^([\s\S]*?[.!?…।])(\s+)", pending):
                        self.mouth.say(
                            _persona(m.group(1), allow_creator=allow_creator)
                        )
                        pending = pending[m.end() :]
        except Exception as exc:
            log.warning("Brain request failed: %s", exc)
            if self.app is not None:
                self.app.set_state("error")
            full = full or "Sorry sir, I can't reach my brain right now."
            pending = pending or full
        finally:
            if self.app is not None:
                self.app.brain_busy = False
        if gen == self.mouth.gen and not self._cancel_flag.is_set():
            self.mouth.say(_persona(pending, allow_creator=allow_creator))
        if self.app is not None and full.strip():
            clean_reply = _persona(full, allow_creator=allow_creator).strip()
            self.app.set_machine_state("RESPONSE", state="speaking")
            self.app.set_transcript("speaking", "ultron", clean_reply, user_text=text)
            report_state(
                "speaking",
                {
                    "role": "ultron",
                    "stage": "speaking",
                    "text": clean_reply,
                    "user_text": text,
                },
            )
        self.history.append({"role": "assistant", "content": full.strip()})
        if on_text is not None:
            on_text(full)
        return full


# -- ears ------------------------------------------------------------------------------------


def pick_mic(wanted: str) -> int | None:
    import sounddevice as sd

    mme = next(i for i, h in enumerate(sd.query_hostapis()) if h["name"] == "MME")
    mics = [
        (i, d["name"])
        for i, d in enumerate(sd.query_devices())
        if d["max_input_channels"] > 0 and d["hostapi"] == mme
    ]
    if wanted:
        hit = next((i for i, n in mics if wanted.lower() in n.lower()), None)
        if hit is not None:
            return hit
    default = sd.default.device[0]
    if (
        default is not None
        and default >= 0
        and not _VIRTUAL.search(sd.query_devices(default)["name"])
    ):
        return default
    return next((i for i, n in mics if not _VIRTUAL.search(n)), None)


def list_mics() -> list[str]:
    import sounddevice as sd

    mme = next(i for i, h in enumerate(sd.query_hostapis()) if h["name"] == "MME")
    return [
        d["name"]
        for d in sd.query_devices()
        if d["max_input_channels"] > 0
        and d["hostapi"] == mme
        and not _VIRTUAL.search(d["name"])
    ]


# "Learn my voice" opens the voice setup in the window (recording there, never by ear:
# by ear it learned Ultron's own prompts). The server answers it and "forget my voice".
_LEARN = re.compile(r"\b(learn|train on|record|set up|remember) my voice\b", re.I)


class Ears:
    ENGINE_NAME = "faster-whisper/tiny.en"
    WAKE_DEBOUNCE_S = 1.5

    def __init__(self, app: UltronApp):
        from concurrent.futures import ThreadPoolExecutor

        self.app = app
        self.restart = threading.Event()
        self._vid_pool = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="ultron-vid"
        )
        self._last_wake_mono = 0.0

    def _models(self):
        from faster_whisper import WhisperModel

        threads = int(os.environ.get("ULTRON_WHISPER_THREADS", "4"))
        stt_name = os.environ.get("ULTRON_DESKTOP_STT", "tiny.en").strip() or "tiny.en"
        # Share a single warm int8 WhisperModel for wake + STT when using tiny.en
        # so startup stays fast and RAM isn't duplicated.
        wake = WhisperModel(
            "tiny.en", device="cpu", compute_type="int8", cpu_threads=threads
        )
        wake_word = configured_wake_word(self.app.s)
        thresh = float(self.app.s.get("wake_threshold", 0.5) or 0.5)
        log.info(
            "Wake-word engine loaded: engine=%s wake_word=%r threshold=%.2f stt=%s",
            self.ENGINE_NAME,
            wake_word,
            thresh,
            stt_name,
        )
        if stt_name == "tiny.en":
            return wake, wake
        stt = WhisperModel(
            stt_name, device="cpu", compute_type="int8", cpu_threads=threads
        )
        return wake, stt

    def evaluate_wake(
        self,
        wake,
        audio: np.ndarray,
        *,
        wake_word: str | None = None,
        threshold: float | None = None,
        peak: float = 0.0,
        noise: float = 300.0,
        mouth: Mouth | None = None,
    ) -> tuple[bool, float, str]:
        target_word = wake_word or configured_wake_word(self.app.s)
        thresh = float(
            threshold
            if threshold is not None
            else (self.app.s.get("wake_threshold", 0.5) or 0.5)
        )
        try:
            segs, _ = wake.transcribe(
                audio,
                language="en",
                beam_size=1,
                hotwords=target_word,
                initial_prompt=f"{target_word}, Hey {target_word}",
                without_timestamps=True,
                condition_on_previous_text=False,
            )
            seg_list = list(segs)
        except Exception as exc:
            log.warning("Recognition error in wake check: %s", exc, exc_info=True)
            return False, 0.0, ""
        heard = " ".join(getattr(seg, "text", "") for seg in seg_list).strip()
        logprobs = [
            float(seg.avg_logprob)
            for seg in seg_list
            if getattr(seg, "avg_logprob", None) is not None
        ]
        noprobs = [
            float(seg.no_speech_prob)
            for seg in seg_list
            if getattr(seg, "no_speech_prob", None) is not None
        ]
        avg_lp = sum(logprobs) / len(logprobs) if logprobs else None
        avg_ns = sum(noprobs) / len(noprobs) if noprobs else None
        hit, conf, clean = score_wake_match(
            heard,
            target_word,
            avg_logprob=avg_lp,
            no_speech_prob=avg_ns,
            threshold=thresh,
        )
        now_m = time.monotonic()
        if hit and now_m - self._last_wake_mono < self.WAKE_DEBOUNCE_S:
            log.info(
                "Wake debounced: heard=%r conf=%.3f (dt=%.2fs)",
                clean[:80],
                conf,
                now_m - self._last_wake_mono,
            )
            return False, conf, clean
        if hit and mouth is not None:
            recent_tts = mouth.speaking or (time.time() - mouth.last_spoke < 1.5)
            if recent_tts:
                recent_words = set(
                    _words(" ".join(t for at, t in mouth.said if time.time() - at < 15))
                )
                heard_words = _words(clean)
                is_self_word = bool(heard_words) and all(
                    w in recent_words for w in heard_words
                )
                if (mouth.echo(clean) or is_self_word) and peak < max(noise * 7, 1600):
                    log.info(
                        "Ignored wake echo from DELTA speech: %r (peak=%.0f)",
                        clean[:80],
                        peak,
                    )
                    return False, conf, clean
        log.info(
            "Wake check: word=%r heard=%r confidence=%.3f -> %s",
            target_word,
            clean[:80],
            conf,
            "WAKE" if hit else "no",
        )
        if hit:
            self._last_wake_mono = now_m
        return hit, conf, clean

    @staticmethod
    def is_wake(wake, audio: np.ndarray, wake_word: str = "Delta") -> bool:
        segs, _ = wake.transcribe(
            audio,
            language="en",
            beam_size=1,
            hotwords=wake_word,
            initial_prompt=f"{wake_word}, Hey {wake_word}",
            without_timestamps=True,
        )
        heard = " ".join(seg.text for seg in segs)
        hit, conf, _ = score_wake_match(heard, wake_word=wake_word)
        log.info(
            "Wake check: %r confidence=%.3f -> %s",
            heard.strip()[:80],
            conf,
            "WAKE" if hit else "no",
        )
        return hit

    def run(self) -> None:
        import sounddevice as sd

        wake, stt = self._models()
        log.info("Ears ready")
        voice_id.ensure_model()  # first start: fetch it now, for the voice setup
        disconnected = False
        while not self.app.done:
            self.restart.clear()
            dev = pick_mic(self.app.s["mic"])
            try:
                dev_name = (
                    sd.query_devices(dev)["name"] if dev is not None else "default mic"
                )
            except Exception:
                dev_name = "default mic"
            try:
                with sd.InputStream(
                    samplerate=SR,
                    channels=1,
                    dtype="int16",
                    blocksize=CHUNK,
                    device=dev,
                ) as raw_stream:
                    log.info(
                        "Microphone initialized: device=%r rate=%d channels=1",
                        dev_name,
                        SR,
                    )
                    if disconnected:
                        log.info("Microphone reconnected: device=%r", dev_name)
                        disconnected = False
                    log.info(
                        "Listening started: machine_state=IDLE_LISTENING device=%r wake_word=%r",
                        dev_name,
                        configured_wake_word(self.app.s),
                    )
                    self.app.update_listener(
                        active=bool(
                            self.app.s["listening"] and not self.app.hud_listening
                        ),
                        stream_open=True,
                        machine_state="IDLE_LISTENING"
                        if (self.app.s["listening"] and not self.app.hud_listening)
                        else "PAUSED",
                        engine=self.ENGINE_NAME,
                        device=dev_name,
                        wake_word=configured_wake_word(self.app.s),
                        last_error="",
                    )
                    # Continuously drain hardware audio frames into a queue so Whisper wake checks
                    # never cause dropped words between the wake word and the rest of the sentence.
                    buf_q: queue.Queue = queue.Queue(maxsize=250)
                    stop_reader = threading.Event()

                    def _drain() -> None:
                        while (
                            not stop_reader.is_set()
                            and not self.restart.is_set()
                            and not self.app.done
                        ):
                            try:
                                data, _ = raw_stream.read(CHUNK)
                                chunk_arr = np.array(data[:, 0], copy=True)
                                try:
                                    buf_q.put_nowait(chunk_arr)
                                except queue.Full:
                                    try:
                                        buf_q.get_nowait()
                                    except queue.Empty:
                                        pass
                                    buf_q.put_nowait(chunk_arr)
                            except Exception:
                                if not stop_reader.is_set():
                                    buf_q.put(None)
                                break

                    class _BufferedStream:
                        def read(self, _n: int):
                            item = buf_q.get(timeout=5.0)
                            if item is None:
                                raise RuntimeError("Microphone stream ended")
                            return item[:, None], False

                    reader = threading.Thread(
                        target=_drain, daemon=True, name="ultron-mic-reader"
                    )
                    reader.start()
                    try:
                        self._loop(_BufferedStream(), wake, stt, dev_name=dev_name)
                    finally:
                        stop_reader.set()
                        reader.join(timeout=1.0)
                        self.app.update_listener(
                            active=False,
                            stream_open=False,
                        )
            except Exception as exc:
                if self.app.done:
                    break
                disconnected = True
                log.warning(
                    "Microphone disconnected (%s); retrying in 3 s",
                    exc,
                    exc_info=True,
                )
                self.app.update_listener(
                    active=False,
                    stream_open=False,
                    machine_state="DISCONNECTED",
                    device=dev_name,
                    last_error=str(exc) or type(exc).__name__,
                )
                self.app.set_state("error")
                time.sleep(3)
                # A dead stream (device reset, sleep, a mic unplugged) leaves PortAudio in a bad
                # state; reopening on top of it can corrupt memory and kill the app. Start it fresh.
                try:
                    with AUDIO_LOCK:
                        sd._terminate()
                        sd._initialize()
                except Exception:
                    log.warning("Audio reset failed", exc_info=True)

    def close(self) -> None:
        self.restart.set()
        try:
            self._vid_pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    def _dispatch_command(self, text: str, speaker: dict | None) -> None:
        threading.Thread(
            target=self.app.brain.ask,
            args=(text, None, speaker),
            daemon=True,
            name="ultron-brain-ask",
        ).start()

    def _loop(self, stream, wake, stt, dev_name: str = "default mic") -> None:
        s = self.app.s
        mouth = self.app.mouth
        noise = 300.0
        # The 0.4 s before the trigger: the soft start of "Del-ta" is under the
        # loudness bar, and Whisper hears nothing without it.
        pre: collections.deque = collections.deque(maxlen=5)
        last_heartbeat = time.monotonic()
        was_paused = False
        while not self.restart.is_set():
            chunk = stream.read(CHUNK)[0][:, 0]
            if not s["listening"] or self.app.hud_listening:
                if not was_paused:
                    was_paused = True
                    pre.clear()
                    self.app.update_listener(
                        active=False,
                        stream_open=True,
                        machine_state="PAUSED",
                        device=dev_name,
                    )
                    self.app.set_state("paused")
                continue
            if was_paused:
                was_paused = False
                log.info(
                    "Listening resumed: machine_state=IDLE_LISTENING device=%r",
                    dev_name,
                )
                self.app.update_listener(
                    active=True,
                    stream_open=True,
                    machine_state="IDLE_LISTENING",
                    device=dev_name,
                    last_error="",
                )
            level = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
            follow = (
                not mouth.speaking
                and not self.app.brain_busy
                and time.time() - mouth.last_spoke < s["follow_up_s"]
                and self.app.conversing
            )
            # While DELTA talks (and for the room's echo just after) its own voice reaches the
            # mic, so only a much louder voice counts.
            echoing = mouth.speaking or time.time() - mouth.last_spoke < 0.8
            loud = level > max(noise * (6 if echoing else 3), 500)
            if follow and loud:
                self.app.set_machine_state("COMMAND_LISTENING", state="hearing")
                self._hear(
                    stream,
                    stt,
                    [*pre, chunk],
                    noise,
                    wake_word=False,
                    inline_wake=True,
                )
                pre.clear()
            elif loud:
                frames, quiet, peak, voiced_hits = [chunk], 0, level, 1
                # Up to 1.6 s, or until 0.32 s of silence. Require >=2 voiced chunks so impulsive clicks don't wake.
                while len(frames) < 12 and quiet < 4:
                    c = stream.read(CHUNK)[0][:, 0]
                    frames.append(c)
                    lv = float(np.sqrt(np.mean(c.astype(np.float32) ** 2)))
                    peak = max(peak, lv)
                    if lv >= max(noise * 1.8, 250):
                        quiet = 0
                        voiced_hits += 1
                    else:
                        quiet += 1
                if voiced_hits < 2 and peak < max(noise * 4, 800):
                    pre.extend(frames[-2:])
                    continue
                audio = np.concatenate([*pre, *frames]).astype(np.float32) / 32768.0
                audio = np.concatenate(
                    [audio, np.zeros(SR // 4, np.float32)]
                )  # Whisper mishears clipped endings
                log.info(
                    "Wake burst %.2fs, peak %.0f, noise %.0f",
                    len(audio) / SR,
                    peak,
                    noise,
                )
                frames = [*pre, *frames]
                pre.clear()
                wake_word = configured_wake_word(s)
                hit, conf, heard_wake = self.evaluate_wake(
                    wake,
                    audio,
                    wake_word=wake_word,
                    threshold=float(s.get("wake_threshold", 0.5) or 0.5),
                    peak=peak,
                    noise=noise,
                    mouth=mouth,
                )
                if hit:
                    log.info(
                        "Wake word detected: word=%r heard=%r confidence=%.3f",
                        wake_word,
                        heard_wake[:80],
                        conf,
                    )
                    mouth.stop()
                    self.app.update_listener(
                        active=True,
                        stream_open=True,
                        machine_state="WAKE_WORD_DETECTED",
                        last_confidence=conf,
                        wake_word=wake_word,
                    )
                    self.app.set_machine_state("WAKE_WORD_DETECTED", state="hearing")
                    remainder = strip_wake_prefix(heard_wake, wake_word)
                    has_inline = bool(
                        remainder
                        and not _HALLUCINATION.match(remainder)
                        and len(remainder) >= 2
                    )
                    if has_inline:
                        log.info("Command recording started: mode=inline_wake")
                        self.app.set_machine_state("COMMAND_LISTENING", state="hearing")
                        self._hear(
                            stream,
                            stt,
                            frames,
                            noise,
                            wake_word=True,
                            inline_wake=True,
                        )
                    else:
                        mouth.play_ack()
                        # Drain 2 hardware chunks (~160 ms) during the short chime tail so we don't
                        # feed our own ack into STT, while preserving speech onset immediately after.
                        tail_frames: list[np.ndarray] = []
                        for _ in range(2):
                            c = stream.read(CHUNK)[0][:, 0]
                            lv = float(np.sqrt(np.mean(c.astype(np.float32) ** 2)))
                            if lv > max(noise * 2.5, 420):
                                tail_frames.append(c)
                            else:
                                tail_frames = tail_frames[-1:]
                        log.info("Command recording started: mode=post_ack")
                        self.app.set_machine_state("COMMAND_LISTENING", state="hearing")
                        self._hear(
                            stream,
                            stt,
                            tail_frames[-2:],
                            noise,
                            wake_word=True,
                            inline_wake=False,
                        )
            else:
                pre.append(chunk)
                noise = noise * 0.98 + level * 0.02 if not mouth.speaking else noise
                if mouth.speaking:
                    self.app.set_machine_state("RESPONSE", state="speaking")
                elif self.app.brain_busy:
                    # Keep thinking/executing until Brain finishes or starts speaking.
                    if self.app.state not in {"thinking", "executing", "error"}:
                        self.app.set_machine_state(
                            "COMMAND_PROCESSING", state="thinking"
                        )
                elif follow:
                    self.app.set_machine_state("COMMAND_LISTENING", state="follow")
                else:
                    self.app.set_machine_state("IDLE_LISTENING", state="idle")
                now_hb = time.monotonic()
                if now_hb - last_heartbeat >= 25.0:
                    last_heartbeat = now_hb
                    self.app.update_listener(
                        active=True,
                        stream_open=True,
                        machine_state="IDLE_LISTENING"
                        if not follow
                        else "COMMAND_LISTENING",
                        device=dev_name,
                        wake_word=configured_wake_word(s),
                    )
                    report_state(self.app.state or "idle")

    def _hear(
        self,
        stream,
        stt,
        frames,
        noise,
        wake_word: bool,
        inline_wake: bool = True,
    ) -> None:
        s = self.app.s
        active_wake = configured_wake_word(s)
        try:
            silence_s = float(
                os.environ.get("ULTRON_SILENCE_S") or s.get("pause_s", 0.95)
            )
            silence_s = max(0.45, min(4.0, silence_s))
        except (TypeError, ValueError):
            silence_s = 0.95
        try:
            vad_mult = max(
                1.6, min(5.0, float(os.environ.get("ULTRON_NOISE_MULT") or 2.5))
            )
        except (TypeError, ValueError):
            vad_mult = 2.5
        start = last_voice = time.time()
        voiced = bool(frames) if inline_wake else False
        onset_timeout = 5.0 if inline_wake else 6.5
        # Clear any stale conversation above the floating orb right as listening begins.
        self.app.set_transcript("listening", "user", "")
        report_state("hearing", {"role": "user", "stage": "listening", "text": ""})
        partial_lock = threading.Lock()
        partial_state = {"busy": False, "last_at": 0.0, "aborted": False}

        def _run_partial(snap: list[np.ndarray]) -> None:
            try:
                p_audio = np.concatenate(snap).astype(np.float32) / 32768.0
                # Trim to most recent 8s so partial updates stay sub-120ms on CPU.
                if len(p_audio) > SR * 8:
                    p_audio = p_audio[-SR * 8 :]
                p_segs, _ = stt.transcribe(
                    p_audio,
                    language="en",
                    beam_size=1,
                    best_of=1,
                    temperature=0.0,
                    without_timestamps=True,
                    condition_on_previous_text=False,
                    no_speech_threshold=0.6,
                    initial_prompt=_STT_HINTS,
                )
                with partial_lock:
                    if partial_state["aborted"]:
                        return
                partial_raw = " ".join(seg.text for seg in p_segs).strip()
                partial_cmd = strip_wake_prefix(partial_raw, active_wake)
                if partial_cmd and not _HALLUCINATION.match(partial_cmd):
                    self.app.set_transcript("listening", "user", partial_cmd)
                    report_state(
                        "hearing",
                        {"role": "user", "stage": "listening", "text": partial_cmd},
                    )
            except Exception:
                pass
            finally:
                with partial_lock:
                    partial_state["busy"] = False

        end_reason = "max_duration"
        while (
            not self.restart.is_set() and not self.app.done and time.time() - start < 20
        ):
            chunk = stream.read(CHUNK)[0][:, 0]
            frames.append(chunk)
            if float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2))) > max(
                noise * vad_mult, 380
            ):
                last_voice, voiced = time.time(), True
            now_rec = time.time()
            if (
                voiced
                and len(frames) >= 8
                and now_rec - partial_state["last_at"] >= 0.70
                and not partial_state["busy"]
            ):
                with partial_lock:
                    if not partial_state["busy"] and not partial_state["aborted"]:
                        partial_state["busy"] = True
                        partial_state["last_at"] = now_rec
                        snap = [np.array(f, copy=True) for f in frames]
                        threading.Thread(
                            target=_run_partial, args=(snap,), daemon=True
                        ).start()
            if voiced and now_rec - last_voice > silence_s:
                end_reason = "vad_silence"
                break
            if not voiced and now_rec - start > onset_timeout:
                with partial_lock:
                    partial_state["aborted"] = True
                log.info(
                    "Speech ended: duration=%.2fs reason=no_command_timeout",
                    now_rec - start,
                )
                self.app.set_transcript("idle", "user", "")
                report_state("idle", {"role": "user", "stage": "idle", "text": ""})
                self.app.set_machine_state("IDLE_LISTENING", state="idle")
                if wake_word:
                    self.app.mouth.say("Yes?")
                    self.app.conversing = True
                return
        with partial_lock:
            partial_state["aborted"] = True
        log.info(
            "Speech ended: duration=%.2fs reason=%s", time.time() - start, end_reason
        )
        if not frames:
            self.app.set_transcript("idle", "user", "")
            self.app.set_machine_state("IDLE_LISTENING", state="idle")
            return
        audio = np.concatenate(frames).astype(np.float32) / 32768.0
        # Pad 0.25s silence so final word/consonants aren't clipped by faster-whisper
        audio_stt = np.concatenate([audio, np.zeros(SR // 4, np.float32)])
        self.app.set_machine_state("COMMAND_PROCESSING", state="thinking")
        # Run speaker verification concurrently with Whisper STT so verification adds ~0 ms latency.
        vid_fut = (
            self._vid_pool.submit(voice_id.verify, audio) if voice_id.active() else None
        )
        t_stt = time.monotonic()
        try:
            segs, _ = stt.transcribe(
                audio_stt,
                language="en",
                beam_size=1,
                best_of=1,
                temperature=0.0,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 420, "speech_pad_ms": 220},
                condition_on_previous_text=False,
                no_speech_threshold=0.55,
                initial_prompt=_STT_HINTS,
            )
            raw_transcript = " ".join(seg.text for seg in segs).strip()
        except Exception as exc:
            log.warning("Recognition error in command STT: %s", exc, exc_info=True)
            self.app.set_transcript("idle", "user", "")
            self.app.set_machine_state("IDLE_LISTENING", state="idle")
            return
        text = strip_wake_prefix(raw_transcript, active_wake)
        speaker: dict | None = None
        if vid_fut is not None:
            try:
                speaker = vid_fut.result(timeout=2.0)
                if speaker and speaker.get("status") == "KNOWN_SPEAKER":
                    speaker["creator"] = (
                        voice_id.profile_summary().get("creator")
                        or os.environ.get("ULTRON_CREATOR", "").strip()
                    )
            except Exception:
                log.warning("Speaker verification future failed", exc_info=True)
        log.info(
            "Transcription completed: raw=%r cmd=%r stt_s=%.2f speaker=%s score=%s",
            raw_transcript[:200],
            text[:200],
            time.monotonic() - t_stt,
            (speaker or {}).get("status", "off"),
            (speaker or {}).get("score"),
        )
        if not text or _HALLUCINATION.match(text):
            self.app.set_transcript("idle", "user", "")
            report_state("idle", {"role": "user", "stage": "idle", "text": ""})
            self.app.set_machine_state("IDLE_LISTENING", state="idle")
            if wake_word:
                self.app.mouth.say("Yes?")
                self.app.conversing = True
            return
        if s.get("owner_only") and speaker and speaker.get("status") != "KNOWN_SPEAKER":
            log.info("Ignored (%s): strict owner_only enabled", speaker.get("status"))
            self.app.set_transcript("idle", "user", "")
            report_state("idle", {"role": "user", "stage": "idle", "text": ""})
            self.app.set_machine_state("IDLE_LISTENING", state="idle")
            return
        if _LEARN.search(text):
            open_hud()
        if self.app.mouth.echo(text):
            log.info("Ignored: DELTA's own voice")
            self.app.set_transcript("idle", "user", "")
            report_state("idle", {"role": "user", "stage": "idle", "text": ""})
            self.app.set_machine_state("IDLE_LISTENING", state="idle")
            return
        if _STOP.match(text):
            self.app.brain.cancel()
            self.app.conversing = False
            self.app.set_transcript("idle", "user", "")
            report_state("idle", {"role": "user", "stage": "idle", "text": ""})
            self.app.set_machine_state("IDLE_LISTENING", state="idle")
            return
        self.app.set_transcript("final", "user", text)
        report_state("thinking", {"role": "user", "stage": "final", "text": text})
        self.app.conversing = True
        self._dispatch_command(text, speaker)


# -- HUD window + floating widget ------------------------------------------------------------------

EDGE = next(
    (
        p
        for p in (
            Path(os.environ.get("ProgramFiles(x86)", ""))
            / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", ""))
            / "Microsoft/Edge/Application/msedge.exe",
        )
        if p.is_file()
    ),
    None,
)


def _process_image_name(pid: int) -> str:
    """Return lowercased executable basename for *pid* on Windows without spawning tools."""
    if not pid:
        return ""
    try:
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        k32.QueryFullProcessImageNameW.restype = ctypes.c_int
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_int
        handle = k32.OpenProcess(
            0x1000, 0, int(pid)
        )  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = ctypes.c_uint32(512)
            if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name.lower()
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return ""
    return ""


def _matches_hud_window(
    exe_name: str, class_name: str, title: str, ex_style: int
) -> bool:
    """True only for the standalone DELTA dashboard window (never normal Chrome tabs or tools)."""
    if ex_style & 0x00000080:  # WS_EX_TOOLWINDOW (skip floating orb & tooltips)
        return False
    if class_name != "Chrome_WidgetWin_1":
        return False
    clean_title = (title or "").strip()
    if exe_name == "msedge.exe":
        return clean_title == "DELTA" or clean_title.startswith(
            ("DELTA —", "DELTA -", "DELTA –", "Ultron")
        )
    if exe_name == "chrome.exe":
        return clean_title == "DELTA — Autonomous Desktop AI Assistant"
    return False


def _find_hud_window() -> int:
    """Return the HWND of an existing visible/minimized DELTA dashboard window, or 0."""
    try:
        from ctypes import wintypes as wt

        u32 = ctypes.windll.user32
        found: list[int] = []

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def cb(hwnd, _):
            if not u32.IsWindow(hwnd):
                return True
            if not (u32.IsWindowVisible(hwnd) or u32.IsIconic(hwnd)):
                return True
            n = u32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            tbuf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, tbuf, n + 1)
            cbuf = ctypes.create_unicode_buffer(128)
            u32.GetClassNameW(hwnd, cbuf, 128)
            pid = wt.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            ex = int(u32.GetWindowLongW(hwnd, -20))
            exe = _process_image_name(pid.value)
            if _matches_hud_window(exe, cbuf.value, tbuf.value, ex):
                found.append(int(hwnd))
                return False
            return True

        u32.EnumWindows(cb, 0)
        return found[0] if found else 0
    except Exception:
        log.exception("Failed while searching for existing DELTA HUD window")
        return 0


_APP_ICO = Path(__file__).with_name("assets") / "delta.ico"
_HICON_CACHE: dict[tuple[int, int], int] = {}


def _load_ico_handle(width: int, height: int) -> int:
    """Load and cache a sized Win32 HICON from the bundled purple delta.ico."""
    key = (int(width), int(height))
    if key in _HICON_CACHE:
        return _HICON_CACHE[key]
    if not _APP_ICO.is_file():
        return 0
    try:
        from ctypes import wintypes as wt

        u32 = ctypes.windll.user32
        u32.LoadImageW.argtypes = [
            wt.HINSTANCE,
            wt.LPCWSTR,
            wt.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wt.UINT,
        ]
        u32.LoadImageW.restype = wt.HANDLE
        # IMAGE_ICON=1, LR_LOADFROMFILE=0x0010
        hicon = int(u32.LoadImageW(None, str(_APP_ICO), 1, key[0], key[1], 0x0010) or 0)
        if hicon:
            _HICON_CACHE[key] = hicon
        return hicon
    except Exception:
        return 0


def _apply_window_icon(hwnd: int) -> bool:
    """Force Windows title-bar, taskbar, and Alt+Tab icons for *hwnd* to the purple DELTA icon."""
    if not hwnd or not _APP_ICO.is_file():
        return False
    try:
        from ctypes import wintypes as wt

        u32 = ctypes.windll.user32
        u32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u32.SendMessageW.restype = ctypes.c_ssize_t
        small_w = max(16, int(u32.GetSystemMetrics(49) or 16))  # SM_CXSMICON
        big_w = max(32, int(u32.GetSystemMetrics(11) or 32))  # SM_CXICON
        h_small = _load_ico_handle(small_w, small_w)
        h_big = _load_ico_handle(big_w, big_w)
        WM_SETICON = 0x0080
        if h_small:
            u32.SendMessageW(hwnd, WM_SETICON, 0, h_small)  # ICON_SMALL
        if h_big:
            u32.SendMessageW(hwnd, WM_SETICON, 1, h_big)  # ICON_BIG
        # Also update window class icons when permitted (64-bit safe SetClassLongPtrW)
        try:
            set_cls = getattr(u32, "SetClassLongPtrW", None)
            if set_cls is not None:
                set_cls.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
                set_cls.restype = ctypes.c_ssize_t
                if h_big:
                    set_cls(hwnd, -14, h_big)  # GCLP_HICON
                if h_small:
                    set_cls(hwnd, -34, h_small)  # GCLP_HICONSM
        except Exception:
            pass
        return bool(h_small or h_big)
    except Exception:
        return False


def _activate_window(hwnd: int) -> tuple[bool, bool]:
    """Restore (if minimized) and bring *hwnd* to the foreground on Windows.

    Returns (visible_and_restored, is_foreground).
    """
    try:
        from ctypes import wintypes as wt

        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        u32.IsWindow.argtypes = [wt.HWND]
        u32.IsWindow.restype = wt.BOOL
        u32.IsIconic.argtypes = [wt.HWND]
        u32.IsIconic.restype = wt.BOOL
        u32.IsWindowVisible.argtypes = [wt.HWND]
        u32.IsWindowVisible.restype = wt.BOOL
        u32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        u32.ShowWindow.restype = wt.BOOL
        u32.BringWindowToTop.argtypes = [wt.HWND]
        u32.BringWindowToTop.restype = wt.BOOL
        u32.SetForegroundWindow.argtypes = [wt.HWND]
        u32.SetForegroundWindow.restype = wt.BOOL
        u32.GetForegroundWindow.argtypes = []
        u32.GetForegroundWindow.restype = wt.HWND
        u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u32.GetWindowThreadProcessId.restype = wt.DWORD
        u32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
        u32.AttachThreadInput.restype = wt.BOOL
        u32.SetWindowPos.argtypes = [
            wt.HWND,
            wt.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        u32.SetWindowPos.restype = wt.BOOL

        if not u32.IsWindow(hwnd):
            return False, False
        _apply_window_icon(hwnd)
        if u32.IsIconic(hwnd):
            u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        elif not u32.IsWindowVisible(hwnd):
            u32.ShowWindow(hwnd, 5)  # SW_SHOW

        fg = u32.GetForegroundWindow()
        cur_tid = k32.GetCurrentThreadId()
        fg_tid = u32.GetWindowThreadProcessId(fg, None) if fg else 0
        tgt_tid = u32.GetWindowThreadProcessId(hwnd, None)
        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(u32.AttachThreadInput(cur_tid, fg_tid, True))
            if tgt_tid and tgt_tid != cur_tid:
                attached_tgt = bool(u32.AttachThreadInput(cur_tid, tgt_tid, True))
            # Brief topmost pulse reliably raises over fullscreen/foreground Chrome without
            # leaving the dashboard permanently above the floating orb.
            u32.SetWindowPos(hwnd, wt.HWND(-1), 0, 0, 0, 0, 0x0043)  # HWND_TOPMOST
            u32.SetWindowPos(hwnd, wt.HWND(-2), 0, 0, 0, 0, 0x0043)  # HWND_NOTOPMOST
            u32.BringWindowToTop(hwnd)
            u32.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                u32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                u32.AttachThreadInput(cur_tid, fg_tid, False)

        ok_visible = bool(u32.IsWindowVisible(hwnd) and not u32.IsIconic(hwnd))
        focused = int(u32.GetForegroundWindow() or 0) == int(hwnd)
        return ok_visible, focused
    except Exception:
        log.exception("Failed to activate DELTA HUD window hwnd=%s", hwnd)
        return False, False


def _resolve_hud_url(route: str = "/ultron", max_wait_s: float = 120.0) -> str:
    """Resolve the live DELTA HUD URL, waiting up to *max_wait_s* while Vite starts."""
    norm_route = route if route.startswith("/") else f"/{route}"
    deadline = time.monotonic() + max_wait_s
    while True:
        env = os.environ.get("ULTRON_HUD_PORT", "")
        ports = [int(env)] if env.isdigit() else range(5173, 5183)
        for p in ports:
            origin = _hud_origin(p)
            if origin:
                return f"{origin}{norm_route}"
        if time.monotonic() >= deadline:
            break
        time.sleep(0.5)
    base = HUD[: -len("/ultron")] if HUD.endswith("/ultron") else HUD.rstrip("/")
    return f"{base}{norm_route}"


def open_hud(route: str = "/ultron", *, block: bool = False) -> None:
    """Open or focus the single DELTA dashboard window without creating duplicates."""

    def go() -> None:
        if not _OPEN_HUD_LOCK.acquire(blocking=False):
            log.info("open_hud ignored: launch/activation already in progress")
            return
        try:
            existing = _find_hud_window()
            if existing:
                vis, focused = _activate_window(existing)
                log.info(
                    "Activated existing DELTA HUD hwnd=%s visible=%s focused=%s",
                    existing,
                    vis,
                    focused,
                )
                return

            url = _resolve_hud_url(route, max_wait_s=120.0)
            log.info("Launching DELTA HUD window: %s", url)
            if EDGE:  # fixed exe paths, arg lists, no shell (semgrep false positive)
                subprocess.Popen(
                    [
                        str(EDGE),
                        f"--app={url}",
                        "--window-size=1280,820",
                        "--new-window",
                    ],  # nosemgrep
                    creationflags=NOWIN,
                )
            else:
                webbrowser.open(url)

            # Hold the lock briefly until the new window appears so rapid clicks do not duplicate it.
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                hwnd = _find_hud_window()
                if hwnd:
                    vis, focused = _activate_window(hwnd)
                    log.info(
                        "DELTA HUD ready hwnd=%s visible=%s focused=%s",
                        hwnd,
                        vis,
                        focused,
                    )
                    return
                time.sleep(0.15)
            log.warning("DELTA HUD launch timed out waiting for window handle")
        except Exception:
            log.exception("Failed to open DELTA HUD")
        finally:
            _OPEN_HUD_LOCK.release()

    if block:
        go()
    else:
        threading.Thread(target=go, daemon=True, name="ultron-open-hud").start()


def orb_frames(state: str, size: int):
    """Load refined 32-bit RGBA purple AI core animation frames cleanly without color-key artifacts."""
    from PIL import Image, ImageOps, ImageSequence

    look = {
        "follow": "hearing",
        "starting": "idle",
        "paused": "idle",
        "executing": "thinking",
    }.get(state, state)
    path = Path(__file__).with_name("widget_orb") / f"{look}.webp"
    if not path.exists():
        path = Path(__file__).with_name("widget_orb") / "idle.webp"
    frames = []
    with Image.open(path) as im:
        for f in ImageSequence.Iterator(im):
            f = f.convert("RGBA").resize((size, size), Image.LANCZOS)
            if state in (
                "starting",
                "paused",
            ):  # cool muted amethyst-grey while starting up or paused
                gray = ImageOps.grayscale(f).convert("RGB")
                r_ch, g_ch, b_ch = gray.split()
                a_ch = f.getchannel("A")
                f = Image.merge(
                    "RGBA",
                    (
                        r_ch.point(lambda v: min(255, int(v * 0.92))),
                        g_ch.point(lambda v: min(255, int(v * 0.85))),
                        b_ch,
                        a_ch,
                    ),
                )
            frames.append(f)
    return frames


def _load_futuristic_font(px_size: int):
    from PIL import ImageFont

    for fname in (
        r"C:\Windows\Fonts\bahnschrift.ttf",
        r"C:\Windows\Fonts\seguisb.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
    ):
        try:
            font = ImageFont.truetype(fname, px_size)
            if "bahnschrift" in fname.lower():
                try:
                    font.set_variation_by_axes([600, 100])
                except Exception:
                    pass
            return font
        except Exception:
            continue
    return ImageFont.load_default()


def _render_delta_label(width: int, height: int):
    """Render clean supersampled 'D E L T A' purple gradient label with soft violet halo."""
    from PIL import Image, ImageDraw, ImageFilter

    ss = 3
    w_ss, h_ss = width * ss, height * ss
    mask_ss = Image.new("L", (w_ss, h_ss), 0)
    draw = ImageDraw.Draw(mask_ss)
    font = _load_futuristic_font(max(11, round(height * 0.42)) * ss)
    label = "D E L T A"
    bbox = draw.textbbox((0, 0), label, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = (w_ss - tw) // 2 - bbox[0]
    ty = (h_ss - th) // 2 - bbox[1]
    draw.text((tx, ty), label, fill=255, font=font)
    mask = mask_ss.resize((width, height), Image.LANCZOS)

    glow_a = (
        np.array(mask.filter(ImageFilter.GaussianBlur(radius=2.8)), dtype=np.float32)
        * 0.72
    )
    halo = np.zeros((height, width, 4), dtype=np.uint8)
    halo[..., 0], halo[..., 1], halo[..., 2] = 109, 40, 217
    halo[..., 3] = np.clip(glow_a, 0, 255).astype(np.uint8)

    rows = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    fill = np.zeros((height, width, 4), dtype=np.uint8)
    fill[..., 0] = (232 * (1.0 - rows) + 147 * rows).astype(np.uint8)
    fill[..., 1] = (204 * (1.0 - rows) + 51 * rows).astype(np.uint8)
    fill[..., 2] = (255 * (1.0 - rows) + 234 * rows).astype(np.uint8)
    fill[..., 3] = np.array(mask, dtype=np.uint8)
    return Image.alpha_composite(
        Image.fromarray(halo, "RGBA"), Image.fromarray(fill, "RGBA")
    )


def _rgba_to_premul_bgra(im) -> bytes:
    """Convert PIL RGBA image into premultiplied BGRA bytes required by Windows ULW_ALPHA."""
    arr = np.asarray(im.convert("RGBA"), dtype=np.uint16)
    alpha = arr[..., 3:4]
    rgb_pre = ((arr[..., :3] * alpha + 127) // 255).astype(np.uint8)
    bgra = np.empty((arr.shape[0], arr.shape[1], 4), dtype=np.uint8)
    bgra[..., 0] = rgb_pre[..., 2]
    bgra[..., 1] = rgb_pre[..., 1]
    bgra[..., 2] = rgb_pre[..., 0]
    bgra[..., 3] = arr[..., 3].astype(np.uint8)
    return bgra.tobytes()


class _LayeredSurface:
    """Persistent Win32 UpdateLayeredWindow surface for true 32-bit per-pixel transparency."""

    def __init__(self, win, *, clickthrough: bool = False):
        import ctypes.wintypes as wt

        self.win = win
        self.clickthrough = clickthrough
        self._u32 = ctypes.windll.user32
        self._g32 = ctypes.windll.gdi32
        self._wt = wt

        # Declare explicit 64-bit handle signatures so HWND/HDC/HBITMAP > 0x7FFFFFFF never overflow c_int.
        self._u32.GetDC.argtypes = [wt.HWND]
        self._u32.GetDC.restype = wt.HDC
        self._u32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        self._u32.ReleaseDC.restype = ctypes.c_int
        self._g32.CreateCompatibleDC.argtypes = [wt.HDC]
        self._g32.CreateCompatibleDC.restype = wt.HDC
        self._g32.DeleteDC.argtypes = [wt.HDC]
        self._g32.DeleteDC.restype = wt.BOOL
        self._g32.CreateDIBSection.argtypes = [
            wt.HDC,
            ctypes.c_void_p,
            wt.UINT,
            ctypes.POINTER(ctypes.c_void_p),
            wt.HANDLE,
            wt.DWORD,
        ]
        self._g32.CreateDIBSection.restype = wt.HBITMAP
        self._g32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
        self._g32.SelectObject.restype = wt.HGDIOBJ
        self._g32.DeleteObject.argtypes = [wt.HGDIOBJ]
        self._g32.DeleteObject.restype = wt.BOOL
        self._u32.UpdateLayeredWindow.argtypes = [
            wt.HWND,
            wt.HDC,
            ctypes.POINTER(wt.POINT),
            ctypes.POINTER(wt.SIZE),
            wt.HDC,
            ctypes.POINTER(wt.POINT),
            wt.COLORREF,
            ctypes.c_void_p,
            wt.DWORD,
        ]
        self._u32.UpdateLayeredWindow.restype = wt.BOOL

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [
                ("BlendOp", ctypes.c_ubyte),
                ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte),
            ]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wt.DWORD),
                ("biWidth", wt.LONG),
                ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD),
                ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG),
                ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD),
            ]

        self._BLENDFUNCTION = BLENDFUNCTION
        self._BITMAPINFOHEADER = BITMAPINFOHEADER
        self._hwnd = 0
        self._ulw_ready = False
        self._hdc_mem = None
        self._hbmp = None
        self._old_bmp = None
        self._bits = ctypes.c_void_p()
        self._dib_size = (0, 0)

    def ensure_ready(self) -> bool:
        try:
            self.win.update_idletasks()
            hwnd = self._u32.GetAncestor(self.win.winfo_id(), 2) or self.win.winfo_id()
            if not hwnd:
                return False
            if self._ulw_ready and hwnd == self._hwnd:
                return True
            self._hwnd = hwnd
            ex = self._u32.GetWindowLongW(hwnd, -20)
            extra = 0x00080000 | 0x00000080  # WS_EX_LAYERED | WS_EX_TOOLWINDOW
            if self.clickthrough:
                extra |= 0x00000020 | 0x08000000  # WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
            # Toggle WS_EX_LAYERED cleanly so Windows drops any prior LWA_COLORKEY state
            self._u32.SetWindowLongW(hwnd, -20, ex & ~0x00080000)
            self._u32.SetWindowLongW(hwnd, -20, (ex & ~0x00080000) | extra)
            self._ulw_ready = True
            return True
        except Exception:
            return False

    def _ensure_dib(self, w: int, h: int, hdc_screen) -> bool:
        if (
            self._dib_size == (w, h)
            and self._hbmp is not None
            and self._hdc_mem is not None
        ):
            return True
        self._free_dib()
        self._hdc_mem = self._g32.CreateCompatibleDC(hdc_screen)
        if not self._hdc_mem:
            return False
        bmi = self._BITMAPINFOHEADER(
            ctypes.sizeof(self._BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0
        )
        bits = ctypes.c_void_p()
        hbmp = self._g32.CreateDIBSection(
            self._hdc_mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0
        )
        if not hbmp or not bits.value:
            self._free_dib()
            return False
        self._hbmp = hbmp
        self._bits = bits
        self._old_bmp = self._g32.SelectObject(self._hdc_mem, hbmp)
        self._dib_size = (w, h)
        return True

    def present(self, rgba_im, x: int, y: int, alpha: float = 1.0) -> bool:
        if not self.ensure_ready():
            return False
        w, h = rgba_im.size
        hdc_screen = self._u32.GetDC(0)
        try:
            if not self._ensure_dib(w, h, hdc_screen):
                return False
            bgra = _rgba_to_premul_bgra(rgba_im)
            ctypes.memmove(self._bits, bgra, len(bgra))
            pt_src = self._wt.POINT(0, 0)
            sz = self._wt.SIZE(w, h)
            pt_dst = self._wt.POINT(int(x), int(y))
            const_a = max(0, min(255, int(round(alpha * 255))))
            bf = self._BLENDFUNCTION(0, 0, const_a, 1)  # AC_SRC_OVER, AC_SRC_ALPHA
            ok = self._u32.UpdateLayeredWindow(
                self._hwnd,
                hdc_screen,
                ctypes.byref(pt_dst),
                ctypes.byref(sz),
                self._hdc_mem,
                ctypes.byref(pt_src),
                0,
                ctypes.byref(bf),
                2,  # ULW_ALPHA
            )
            return bool(ok)
        except Exception:
            return False
        finally:
            self._u32.ReleaseDC(0, hdc_screen)

    def _free_dib(self) -> None:
        if self._hdc_mem is not None:
            if self._old_bmp is not None:
                try:
                    self._g32.SelectObject(self._hdc_mem, self._old_bmp)
                except Exception:
                    pass
                self._old_bmp = None
            if self._hbmp is not None:
                try:
                    self._g32.DeleteObject(self._hbmp)
                except Exception:
                    pass
                self._hbmp = None
            try:
                self._g32.DeleteDC(self._hdc_mem)
            except Exception:
                pass
            self._hdc_mem = None
        self._bits = ctypes.c_void_p()
        self._dib_size = (0, 0)

    def close(self) -> None:
        self._free_dib()
        self._ulw_ready = False


def _tail_words(text: str, max_chars: int = 210) -> str:
    """Clamp very long text on word boundaries from the front so newest words remain visible."""
    clean = re.sub(r"\s+", " ", text or "").strip()
    if len(clean) <= max_chars:
        return clean
    tail = clean[-max_chars:]
    space = tail.find(" ")
    trimmed = tail[space + 1 :] if 0 < space < 24 else tail
    return f"…{trimmed}"


def compute_transcript_geometry(
    orb_x: int,
    orb_y: int,
    orb_size: int,
    orb_label_h: int,
    tr_w: int,
    tr_h: int,
    vx: int,
    vy: int,
    vw: int,
    vh: int,
    gap: int = 8,
) -> tuple[int, int]:
    """Compute (x, y) placing the transcript centered directly above the floating desktop orb."""
    max_x = vx + max(6, vw - tr_w - 6)
    tx = min(max(vx + 6, orb_x + orb_size // 2 - tr_w // 2), max_x)
    ty = orb_y - tr_h - gap
    if ty < vy + 4:
        # Only place below if the orb sits flush against the top edge of the monitor.
        below = orb_y + orb_size + orb_label_h + gap
        ty = min(below, vy + max(4, vh - tr_h - 4))
    return int(tx), int(ty)


class Widget:
    """Small always-on-top orb: dim when idle, bright while you talk to DELTA. Click = open DELTA, drag = move."""

    KEY = "#010203"  # retained for canvas fallback & desktop transcript compatibility
    ALPHA = {
        "idle": 0.96,
        "follow": 1.0,
        "hearing": 1.0,
        "thinking": 1.0,
        "executing": 1.0,
        "speaking": 1.0,
        "paused": 0.62,
        "error": 0.92,
        "starting": 0.72,
    }
    ACTIVE = ("hearing", "thinking", "executing", "speaking", "follow")
    SIZE = 104

    def __init__(self, app: UltronApp):
        import tkinter as tk

        from PIL import Image

        self.app = app
        self.SIZE = round(
            104 * ctypes.windll.user32.GetDpiForSystem() / 96
        )  # crisp high-DPI purple sphere
        self.scale = max(1.0, self.SIZE / 104.0)
        self.root = tk.Tk()
        self.root.withdraw()
        self.win = tk.Toplevel(self.root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True, "-transparentcolor", self.KEY)
        self.win.configure(bg=self.KEY)
        self.LABEL_H = round(self.SIZE * 0.28)
        self.WIN_H = self.SIZE + self.LABEL_H
        self.canvas = tk.Canvas(
            self.win,
            width=self.SIZE,
            height=self.WIN_H,
            bg=self.KEY,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack()
        self.img = self.canvas.create_image(0, 0, anchor="nw")
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = app.s.get("widget_pos") or (sw - self.SIZE - 24, sh - self.WIN_H - 90)
        # keep it on screen, counting every monitor (the virtual desktop)
        m = ctypes.windll.user32.GetSystemMetrics
        vx, vy, vw, vh = m(76), m(77), m(78), m(79)
        x, y = (
            min(max(vx, x), vx + vw - self.SIZE),
            min(max(vy, y), vy + vh - self.WIN_H),
        )
        self.win.geometry(f"{self.SIZE}x{self.WIN_H}+{x}+{y}")
        self._label_img = _render_delta_label(self.SIZE, self.LABEL_H)
        self._orb_layer = _LayeredSurface(self.win, clickthrough=False)
        self._ulw_active = False
        # Pre-allocate reusable full-window composite buffer
        self._comp_buf = Image.new("RGBA", (self.SIZE, self.WIN_H), (0, 0, 0, 0))
        self._last_orb_alpha = 0.96

        # Attached transparent, click-through overlay rendered directly ABOVE the desktop orb.
        self.TR_W = round(296 * self.scale)
        self.tr_h = round(42 * self.scale)
        self.tr_shown = False
        self._tr_last: tuple[int, str, str] | None = None
        self._tr_bitmap = None
        self._orb_last_xy = (x, y)
        self.tr_win = tk.Toplevel(self.root)
        self.tr_win.overrideredirect(True)
        self.tr_win.attributes(
            "-topmost", True, "-transparentcolor", self.KEY, "-alpha", 1.0
        )
        self.tr_win.configure(bg=self.KEY)
        self.tr_canvas = tk.Canvas(
            self.tr_win,
            width=self.TR_W,
            height=self.tr_h,
            bg=self.KEY,
            highlightthickness=0,
            bd=0,
        )
        self.tr_canvas.pack()
        self.tr_win.withdraw()
        self._make_clickthrough(self.tr_win)
        self._tr_layer = _LayeredSurface(self.tr_win, clickthrough=True)

        self.frames: dict[str, list] = {}
        self.tick, self.press, self.shown = 0, None, None
        self.pil: dict[str, list] = {}
        self._stop_orb = threading.Event()
        # Decode idle first so the purple orb displays immediately, then
        # decode remaining animation states off the UI thread.
        try:
            self.pil["idle"] = orb_frames("idle", self.SIZE)
        except Exception:
            log.exception("Orb initial idle rendering failed")

        def render():
            try:
                for st in (
                    "starting",
                    "paused",
                    "hearing",
                    "speaking",
                    "thinking",
                    "executing",
                    "follow",
                    "error",
                ):
                    if self.app.done or self._stop_orb.is_set():
                        return
                    self.pil[st] = orb_frames(st, self.SIZE)
            except Exception:
                log.exception("Orb rendering failed")

        self._orb_thread = threading.Thread(
            target=render, daemon=True, name="ultron-orb"
        )
        self._orb_thread.start()
        self.menu = tk.Menu(
            self.win,
            tearoff=0,
            bg="#0d071b",
            fg="#f5f2ff",
            activebackground="#2a1852",
            activeforeground="#f5f2ff",
            bd=1,
            relief="solid",
        )
        self.menu.add_command(label="Open DELTA", command=open_hud)
        self.menu.add_command(
            label="Conversation",
            command=lambda: open_hud("/conversation"),
        )
        self.menu.add_command(
            label="Settings",
            command=lambda: open_hud("/settings"),
        )
        self.menu.add_separator()
        self.menu.add_command(label="Hide Floating Orb", command=app.toggle_widget)
        for ev, fn in (
            ("<ButtonPress-1>", self._down),
            ("<B1-Motion>", self._drag),
            ("<ButtonRelease-1>", self._up),
            ("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root)),
        ):
            self.canvas.bind(ev, fn)
        self._frame()

    def _make_clickthrough(self, win) -> None:
        try:
            win.update_idletasks()
            u32 = ctypes.windll.user32
            # GA_ROOT = 2 resolves the outer toplevel HWND composited by DWM
            hwnd = u32.GetAncestor(win.winfo_id(), 2) or win.winfo_id()
            ex = u32.GetWindowLongW(hwnd, -20)
            # WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            u32.SetWindowLongW(
                hwnd, -20, ex | 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000
            )
        except Exception:
            pass

    def _render_transcript_bitmap(self, role: str, shown_text: str):
        """Render anti-aliased transparent 32-bit transcript image with soft glow (no dark cards/edges)."""
        from PIL import Image, ImageDraw, ImageFilter

        ss = 2
        w_ss = self.TR_W * ss
        pad_x = round(10 * self.scale) * ss
        pad_y = round(4 * self.scale) * ss
        role_label = "DELTA" if role == "ultron" else "YOU"
        role_rgb = (192, 132, 252) if role == "ultron" else (216, 180, 254)
        body_rgb = (245, 243, 255)
        role_font = _load_futuristic_font(max(8, round(8.5 * self.scale)) * ss)
        body_font = _load_futuristic_font(max(10, round(10.5 * self.scale)) * ss)

        # Simple word wrap at w_ss - 2 * pad_x
        max_w = max(40, w_ss - 2 * pad_x)
        tmp_draw = ImageDraw.Draw(Image.new("L", (w_ss, 10), 0))
        words = shown_text.split(" ")
        lines: list[str] = []
        cur = ""
        for w in words:
            cand = f"{cur} {w}".strip()
            bb = tmp_draw.textbbox((0, 0), cand, font=body_font)
            if cur and (bb[2] - bb[0]) > max_w:
                lines.append(cur)
                cur = w
            else:
                cur = cand
        if cur:
            lines.append(cur)

        r_bb = tmp_draw.textbbox((0, 0), role_label, font=role_font)
        r_h = max(12, r_bb[3] - r_bb[1])
        line_h = max(16, round(14 * self.scale * ss))
        total_h_ss = (
            pad_y * 2 + r_h + round(4 * self.scale * ss) + max(1, len(lines)) * line_h
        )
        self.tr_h = max(round(36 * self.scale), round(total_h_ss / ss))
        h_ss = self.tr_h * ss

        mask_role = Image.new("L", (w_ss, h_ss), 0)
        mask_body = Image.new("L", (w_ss, h_ss), 0)
        dr = ImageDraw.Draw(mask_role)
        db = ImageDraw.Draw(mask_body)
        dr.text(
            (w_ss // 2, pad_y - r_bb[1]),
            role_label,
            fill=255,
            font=role_font,
            anchor="ma",
        )
        y_line = pad_y + r_h + round(4 * self.scale * ss)
        for ln in lines:
            db.text((w_ss // 2, y_line), ln, fill=255, font=body_font, anchor="ma")
            y_line += line_h

        m_r = mask_role.resize((self.TR_W, self.tr_h), Image.LANCZOS)
        m_b = mask_body.resize((self.TR_W, self.tr_h), Image.LANCZOS)
        glow_src = np.maximum(
            np.array(m_r, dtype=np.float32), np.array(m_b, dtype=np.float32)
        )
        glow_img = Image.fromarray(glow_src.astype(np.uint8), "L").filter(
            ImageFilter.GaussianBlur(radius=2.2)
        )

        canvas_rgba = np.zeros((self.tr_h, self.TR_W, 4), dtype=np.uint8)
        canvas_rgba[..., 0], canvas_rgba[..., 1], canvas_rgba[..., 2] = 46, 16, 101
        canvas_rgba[..., 3] = np.clip(
            np.array(glow_img, dtype=np.float32) * 0.75, 0, 255
        ).astype(np.uint8)
        base = Image.fromarray(canvas_rgba, "RGBA")

        r_layer = np.zeros((self.tr_h, self.TR_W, 4), dtype=np.uint8)
        r_layer[..., 0], r_layer[..., 1], r_layer[..., 2] = role_rgb
        r_layer[..., 3] = np.array(m_r, dtype=np.uint8)
        b_layer = np.zeros((self.tr_h, self.TR_W, 4), dtype=np.uint8)
        b_layer[..., 0], b_layer[..., 1], b_layer[..., 2] = body_rgb
        b_layer[..., 3] = np.array(m_b, dtype=np.uint8)
        return Image.alpha_composite(
            Image.alpha_composite(base, Image.fromarray(r_layer, "RGBA")),
            Image.fromarray(b_layer, "RGBA"),
        )

    def _sync_transcript_pos(
        self, orb_x: int | None = None, orb_y: int | None = None
    ) -> None:
        if not self.tr_shown or self.tr_win is None or self.win is None:
            return
        if orb_x is None:
            orb_x = self.win.winfo_x()
        if orb_y is None:
            orb_y = self.win.winfo_y()
        m = ctypes.windll.user32.GetSystemMetrics
        vx, vy, vw, vh = m(76), m(77), m(78), m(79)
        tx, ty = compute_transcript_geometry(
            orb_x,
            orb_y,
            self.SIZE,
            self.LABEL_H,
            self.TR_W,
            self.tr_h,
            vx,
            vy,
            vw,
            vh,
            gap=round(8 * self.scale),
        )
        self.tr_win.geometry(f"{self.TR_W}x{self.tr_h}+{tx}+{ty}")
        if self._tr_bitmap is not None:
            self._tr_layer.present(self._tr_bitmap, tx, ty, alpha=1.0)

    def _render_transcript(self, visible: bool) -> None:
        if self.tr_win is None:
            return
        tr = self.app.get_transcript() if visible else None
        if not tr or not tr.get("text"):
            if self.tr_shown:
                self.tr_win.withdraw()
                self.tr_shown = False
                self._tr_last = None
                self._tr_bitmap = None
            return
        role = tr.get("role", "user")
        shown_text = _tail_words(tr["text"], 210)
        sig = (tr["seq"], role, shown_text)
        if sig != self._tr_last:
            self._tr_last = sig
            self.tr_canvas.delete("all")
            pad_x = round(8 * self.scale)
            pad_y = round(4 * self.scale)
            role_label = "DELTA" if role == "ultron" else "YOU"
            role_color = "#c084fc" if role == "ultron" else "#d8b4fe"
            role_font = ("Segoe UI Semibold", max(8, round(8.5 * self.scale)))
            body_font = ("Segoe UI Semibold", max(10, round(10.5 * self.scale)))
            role_id = self.tr_canvas.create_text(
                self.TR_W // 2,
                pad_y,
                anchor="n",
                text=role_label,
                fill=role_color,
                font=role_font,
                justify="center",
            )
            rbox = self.tr_canvas.bbox(role_id) or (0, pad_y, 0, pad_y + 14)
            body_y = rbox[3] + round(2 * self.scale)
            self.tr_canvas.create_text(
                self.TR_W // 2,
                body_y,
                anchor="n",
                width=self.TR_W - 2 * pad_x,
                text=shown_text,
                fill="#f5f3ff",
                font=body_font,
                justify="center",
            )
            self._tr_bitmap = self._render_transcript_bitmap(role, shown_text)
            self.tr_canvas.configure(width=self.TR_W, height=self.tr_h)
            if not self.tr_shown:
                self.tr_shown = True
                self.tr_win.deiconify()
                self.tr_win.attributes("-topmost", True)
                self._sync_transcript_pos()
                self._make_clickthrough(self.tr_win)
                self._sync_transcript_pos()
            else:
                self._sync_transcript_pos()
        elif self.win is not None:
            cur_xy = (self.win.winfo_x(), self.win.winfo_y())
            if cur_xy != self._orb_last_xy:
                self._orb_last_xy = cur_xy
                self._sync_transcript_pos(*cur_xy)

    def _down(self, e):
        self.press = [e.x_root, e.y_root, self.win.winfo_x(), self.win.winfo_y(), False]

    def _drag(self, e):
        x0, y0, wx, wy, moved = self.press
        dx, dy = e.x_root - x0, e.y_root - y0
        if moved or abs(dx) + abs(dy) > 6:
            self.press[4] = True
            nx, ny = wx + dx, wy + dy
            self.win.geometry(f"+{nx}+{ny}")
            if self._ulw_active:
                self._orb_layer.present(
                    self._comp_buf, nx, ny, alpha=self._last_orb_alpha
                )
            self._orb_last_xy = (nx, ny)
            self._sync_transcript_pos(nx, ny)

    def _up(self, _e):
        if self.press and self.press[4]:
            nx, ny = self.win.winfo_x(), self.win.winfo_y()
            self.app.s["widget_pos"] = [nx, ny]
            save_settings(self.app.s)
            self._sync_transcript_pos(nx, ny)
            log.info("Floating orb moved to (%d, %d)", nx, ny)
        else:
            log.info("Floating orb clicked -> opening DELTA dashboard")
            open_hud()
        self.press = None

    def _present_orb_frame(self, orb_pil, alpha: float) -> None:
        buf = self._comp_buf
        buf.paste((0, 0, 0, 0), (0, 0, self.SIZE, self.WIN_H))
        buf.paste(orb_pil, (0, 0), orb_pil)
        buf.paste(self._label_img, (0, self.SIZE), self._label_img)
        self._last_orb_alpha = alpha
        x, y = self.win.winfo_x(), self.win.winfo_y()
        if self._orb_layer.present(buf, x, y, alpha=alpha):
            self._ulw_active = True
        elif not self._ulw_active:
            from PIL import ImageTk

            self.win.attributes("-alpha", alpha)
            tk_im = ImageTk.PhotoImage(buf, master=self.root)
            self._fallback_img = tk_im
            self.canvas.itemconfigure(self.img, image=tk_im)

    def _frame(self):
        if self.app.done:
            import gc

            self._stop_orb.set()
            th = getattr(self, "_orb_thread", None)
            if th is not None and th.is_alive():
                th.join(timeout=1.5)
            try:
                self.canvas.itemconfigure(self.img, image="")
            except Exception:
                pass
            self._orb_layer.close()
            self._tr_layer.close()
            self.frames.clear()
            self.pil.clear()
            if getattr(self.app, "widget", None) is self:
                self.app.widget = None
            try:
                self.root.destroy()
            finally:
                self.tr_win = None
                self.tr_canvas = None
                self.win = None
                self.menu = None
                self.root = None
                gc.collect()
            return
        state = self.app.state or "starting"
        visible = self.app.s.get("widget", True)
        if visible != self.shown:
            (self.win.deiconify if visible else self.win.withdraw)()
            self.shown = visible
        if visible:
            alpha = self.ALPHA.get(state, 0.96)
            frames_pil = self.pil.get(state) or self.pil.get("idle")
            if frames_pil:
                self.tick += 1
                i = (
                    self.tick if state in self.ACTIVE else self.tick // 2
                )  # calm states turn slowly
                self._present_orb_frame(frames_pil[i % len(frames_pil)], alpha)
        self._render_transcript(visible)
        self.root.after(70, self._frame)

    def run(self):
        self.root.mainloop()


# -- tray app -----------------------------------------------------------------------------------


class UltronApp:
    COLORS = {
        "idle": (168, 85, 247),
        "follow": (192, 132, 252),
        "hearing": (180, 105, 255),
        "thinking": (147, 51, 234),
        "executing": (192, 132, 252),
        "speaking": (216, 180, 254),
        "paused": (110, 110, 110),
        "error": (192, 80, 220),
        "starting": (120, 80, 160),
    }
    TIPS = {
        "idle": 'DELTA: say "Delta"',
        "follow": "DELTA: listening for your follow-up",
        "hearing": "DELTA: hearing you",
        "thinking": "DELTA: thinking",
        "executing": "DELTA: executing desktop action",
        "speaking": "DELTA: speaking",
        "paused": "DELTA: microphone off",
        "error": "DELTA: microphone problem (see desktop.log)",
        "starting": "DELTA: starting up",
    }

    def __init__(self, *, start_audio: bool = True):
        self.s = load_settings()
        self.mouth = Mouth(self.s, start_threads=start_audio)
        self.brain = Brain(self.mouth, self)
        self.ears = Ears(self)
        self.hud_listening = False
        self.brain_busy = False
        self.conversing = False
        self.state = ""
        self.icon = None
        self.done = False
        self._icon_lock = threading.Lock()
        self._tr_lock = threading.Lock()
        self._tr: dict = {
            "seq": 0,
            "stage": "idle",
            "role": "user",
            "text": "",
            "user_text": "",
            "updated_at": 0.0,
            "expires_at": 0.0,
        }
        self._listener_lock = threading.Lock()
        self._listener: dict = {
            "active": False,
            "stream_open": False,
            "state": "starting",
            "machine_state": "STARTING",
            "engine": Ears.ENGINE_NAME,
            "device": "",
            "wake_word": configured_wake_word(self.s),
            "last_confidence": 0.0,
            "last_error": "",
            "updated_at": time.time(),
        }

    def update_listener(self, push: bool = True, **updates) -> dict:
        with self._listener_lock:
            prev = dict(self._listener)
            self._listener.update(updates)
            self._listener["updated_at"] = time.time()
            snap = dict(self._listener)
        changed = any(
            prev.get(k) != snap.get(k)
            for k in (
                "active",
                "stream_open",
                "machine_state",
                "device",
                "last_error",
                "last_confidence",
            )
        )
        if push and changed:
            report_state(self.state or snap.get("state") or "idle", listener=snap)
        return snap

    def get_listener_status(self) -> dict:
        with self._listener_lock:
            return dict(self._listener)

    def set_machine_state(self, machine_state: str, state: str | None = None) -> None:
        mapped = state or next(
            (k for k, v in LISTENER_MACHINE_MAP.items() if v == machine_state),
            "idle",
        )
        snap = self.update_listener(
            push=False, state=mapped, machine_state=machine_state
        )
        self.set_state(mapped, listener=snap)

    def set_transcript(
        self, stage: str, role: str, text: str, user_text: str = ""
    ) -> None:
        now = time.monotonic()
        clean = (text or "").strip()
        with self._tr_lock:
            seq = self._tr["seq"] + 1
            if stage == "idle" or (stage != "listening" and not clean):
                self._tr = {
                    "seq": seq,
                    "stage": "idle",
                    "role": role,
                    "text": "",
                    "user_text": "",
                    "updated_at": now,
                    "expires_at": 0.0,
                }
                return
            exp = now + 8.0 if stage == "final" else 0.0
            self._tr = {
                "seq": seq,
                "stage": stage,
                "role": role,
                "text": clean,
                "user_text": (user_text or "").strip(),
                "updated_at": now,
                "expires_at": exp,
            }

    def get_transcript(self) -> dict | None:
        now = time.monotonic()
        with self._tr_lock:
            tr = self._tr
            if not tr["text"]:
                return None
            if (
                tr["stage"] == "speaking"
                and not self.mouth.speaking
                and tr["expires_at"] == 0.0
                and now - tr.get("updated_at", 0.0) >= 1.5
            ):
                tr["expires_at"] = now + 4.5
            if tr["expires_at"] and now >= tr["expires_at"]:
                self._tr = {
                    "seq": tr["seq"] + 1,
                    "stage": "idle",
                    "role": "user",
                    "text": "",
                    "user_text": "",
                    "updated_at": now,
                    "expires_at": 0.0,
                }
                return None
            return dict(tr)

    def _image(self, rgb):
        from PIL import Image, ImageDraw

        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((4, 4, 60, 60), outline=rgb + (255,), width=6)
        d.ellipse((22, 22, 42, 42), fill=rgb + (255,))
        return img

    def set_state(self, state: str, listener: dict | None = None) -> None:
        if state not in self.COLORS:
            state = "idle"
        snap = listener or self.update_listener(
            state=state,
            machine_state=LISTENER_MACHINE_MAP.get(state, "IDLE_LISTENING"),
        )
        with self._icon_lock:
            if state == self.state:
                return
            self.state = state
            report_state(state, listener=snap)
            if self.icon is None:
                return
            try:
                self.icon.icon = self._image(self.COLORS[state])
                self.icon.title = self.TIPS[state]
            except OSError:
                pass

    def _events(self) -> None:
        """Speak reminders / morning brief and pause while the HUD listens."""
        while True:
            try:
                d = httpx.get(
                    f"{API}/v1/ultron/events", params={"client": "desktop"}, timeout=5
                ).json()
                self.hud_listening = bool(d.get("hud_listening"))
                for ev in d.get("events", []):
                    if (
                        time.time() - ev.get("ts", 0) < 600
                    ):  # don't read out stale reminders
                        self.mouth.say(_persona(ev["text"]))
                        if self.icon is not None:
                            self.icon.notify(ev["text"][:250], "DELTA")
            except Exception:
                pass
            time.sleep(4)

    def _toggle(self, key: str):
        def fn(_icon, _item):
            self.s[key] = not self.s[key]
            save_settings(self.s)
            if key == "listening" and not self.s[key]:
                self.mouth.stop()

        return fn

    def _set_mic(self, name: str):
        def fn(_icon, _item):
            self.s["mic"] = name
            save_settings(self.s)
            self.ears.restart.set()

        return fn

    def menu(self):
        import pystray
        from pystray import MenuItem as Item

        mics = [
            Item(
                n,
                self._set_mic(n),
                checked=lambda _i, n=n: self.s["mic"] == n,
                radio=True,
            )
            for n in list_mics()
        ]
        return pystray.Menu(
            Item("Open DELTA", lambda *_: open_hud(), default=True),
            Item(
                "Floating widget",
                lambda *_: self.toggle_widget(),
                checked=lambda _i: self.s.get("widget", True),
            ),
            Item(
                'Listening ("Delta")',
                self._toggle("listening"),
                checked=lambda _i: self.s["listening"],
            ),
            Item(
                "Private voice (offline, robotic)",
                self._toggle("private_voice"),
                checked=lambda _i: self.s["private_voice"],
            ),
            Item("Microphone", pystray.Menu(*mics)),
            Item(
                "Start with Windows",
                lambda *_: set_autostart(not autostart_on()),
                checked=lambda _i: autostart_on(),
            ),
            pystray.Menu.SEPARATOR,
            Item("Quit DELTA", self.quit),
        )

    def toggle_widget(self) -> None:
        self.s["widget"] = not self.s.get("widget", True)
        save_settings(self.s)

    def quit(self, icon, _item) -> None:
        self.done = True
        self.ears.close()
        self.mouth.close()
        try:
            self.brain._http.close()
        except Exception:
            pass
        try:
            from ultron.server import desktop_bridge

            desktop_bridge.stop_bridge()
        except Exception:
            pass
        stop_services()
        icon.stop()

    def _boot(self) -> None:
        self.set_state("starting")
        try:
            from ultron.server import desktop_bridge

            desktop_bridge.start_bridge()
        except Exception:
            log.warning("Could not start desktop bridge", exc_info=True)
        ensure_services()
        # Online as soon as the brain answers; the voice models keep loading in the background.
        self.set_state("idle")
        threading.Thread(target=self._events, daemon=True, name="ultron-events").start()
        threading.Thread(target=self.ears.run, daemon=True, name="ultron-ears").start()
        self.mouth.say("DELTA online.")

    def run(self) -> None:
        import pystray

        self.icon = pystray.Icon(
            "delta",
            self._image(self.COLORS["starting"]),
            "DELTA: starting up",
            self.menu(),
        )
        threading.Thread(target=self._boot, daemon=True, name="ultron-boot").start()
        self.icon.run_detached()  # tray runs in the background; the widget needs the main thread
        Widget(self).run()


def watchdog() -> None:
    """Run the app in a child process and start it again if it crashes.

    The audio and tray libraries are native code; a crash there (Windows heap corruption)
    can't be caught in Python. Quit from the tray exits with 0 and ends this too.
    """
    args = [a for a in sys.argv[1:] if a != "--child"]
    crashes: list[float] = []
    while True:
        rc = subprocess.call(
            [sys.executable, "-m", "ultron.ultron_desktop", "--child", *args]
        )
        if rc == 0:
            return
        now = time.time()
        crashes = [t for t in crashes if now - t < 300] + [now]
        log.error("Ultron desktop exited with code %#x; restarting", rc & 0xFFFFFFFF)
        if len(crashes) > 5:  # crashing over and over: stop instead of looping forever
            log.error("Ultron desktop keeps crashing; giving up")
            return
        args = [a for a in args if a != "--open"]  # the window is already open
        time.sleep(3)


def main() -> None:
    HOME_DIR.mkdir(exist_ok=True)
    logging.basicConfig(
        filename=HOME_DIR / "desktop.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # no line per 4-second poll
    if "--child" not in sys.argv:
        watchdog()
        return
    # One copy per Windows desktop only (avoids invisible/sandbox desktops locking out Default).
    _desk = ""
    try:
        _hd = ctypes.windll.user32.GetThreadDesktop(
            ctypes.windll.kernel32.GetCurrentThreadId()
        )
        _buf = ctypes.create_unicode_buffer(128)
        _need = ctypes.c_uint()
        ctypes.windll.user32.GetUserObjectInformationW(
            _hd, 2, _buf, 256, ctypes.byref(_need)
        )
        _desk = re.sub(r"[^A-Za-z0-9_]", "_", _buf.value or "Default")[:48]
    except Exception:
        _desk = "Default"
    ctypes.windll.kernel32.CreateMutexW(None, False, f"Local\\UltronDesktop_{_desk}")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        if (
            "--open" in sys.argv
        ):  # already running: the shortcut just opens/focuses the window
            open_hud(block=True)
        return
    try:  # draw the orb at real pixels (sharp) instead of letting Windows stretch it
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    load_env()
    if "--open" in sys.argv:
        # Ensure explicit launch Shortcut / Start Ultron always shows the visible floating orb.
        _cur = load_settings()
        if not _cur.get("widget", True):
            _cur["widget"] = True
            save_settings(_cur)
        open_hud()
    try:
        UltronApp().run()
    except Exception:
        log.exception("Ultron desktop crashed")
        raise


if __name__ == "__main__":
    if "--check" in sys.argv:  # quick self-check, no mic or tray
        assert (
            _WAKE_PREFIX.sub("", "Hey Ultron, what's the time?").strip()
            == "what's the time?"
        )
        assert (
            _WAKE_PREFIX.match(" He Ultron")
            and _WAKE_PREFIX.match("Altron.")
            and not _WAKE_PREFIX.match("Ultraviolet light")
        )
        assert _HALLUCINATION.match("Thank you.") and not _HALLUCINATION.match(
            "thank you for the help"
        )
        assert _STOP.match("stop") and not _STOP.match("stop the music")
        print("mic:", pick_mic(""), list_mics())
        print("desktop checks ok")
    else:
        main()
