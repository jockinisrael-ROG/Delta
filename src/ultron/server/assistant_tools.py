"""Ultron assistant tools: memory, reminders, calendar, morning brief, screen
reading, media/volume/brightness, files, clipboard, lock and power.

Same interface as pc_control: TOOLS, NAMES, run(name, args, said) and
execute(action, args) for actions the user approved.

Safety (OWASP LLM01/LLM06, memory poisoning):
- Tools that store or read something personal (remember, reminders, clipboard,
  screen) only run when the user's own words ask for it (`said`), so text
  injected through a web page, email or calendar invite can't trigger them.
- Screen reading uses the LOCAL vision model only: screenshots never leave the PC.
- Files: only the user's own folders are searched, secret-looking files are
  never listed, only files from the last search can be opened, and opening a
  program/script or moving a file needs a yes.
- Power actions (sleep/restart/shut down) need a yes; lock does not.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import webbrowser
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import tomllib

from ultron.core.paths import get_config_dir
from ultron.server.ultron_safety import _lock, db, looks_secret

logger = logging.getLogger(__name__)
# httpx logs every request URL at INFO; Telegram URLs contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)

LOCAL_URL = (
    os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
    .replace("://localhost", "://127.0.0.1")
    .rstrip("/")
)
VISION_MODEL = os.environ.get("ULTRON_VISION_MODEL", "qwen3.5:2b")
# Loading the model takes ~17-50 s; kept loaded it answers in ~5 s. It holds
# ~2.7 GB of the GPU's 4 GB while loaded. ponytail: "-1" (always loaded) by
# default; set ULTRON_VISION_KEEP=30m to free the GPU for games after 30 idle minutes.
VISION_KEEP: Any = os.environ.get("ULTRON_VISION_KEEP", "-1")
VISION_KEEP = (
    int(VISION_KEEP) if VISION_KEEP.lstrip("-").isdigit() else VISION_KEEP
)  # Ollama wants -1 as a number


def _vision_options() -> dict[str, Any]:
    """Match voice chat's Ollama runner options (num_ctx=4096, auto 100% GPU) to avoid reloads."""
    try:
        num_ctx = int(os.environ.get("ULTRON_NUM_CTX", "4096"))
    except ValueError:
        num_ctx = 4096
    opts: dict[str, Any] = {"num_ctx": num_ctx}
    raw_gpu = os.environ.get("ULTRON_NUM_GPU", "").strip()
    if raw_gpu:
        try:
            opts["num_gpu"] = int(raw_gpu)
        except ValueError:
            pass
    return opts


def _fn(
    name: str,
    desc: str,
    props: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": props or {},
                **({"required": required} if required else {}),
            },
        },
    }


_S = {"type": "string"}
_I = {"type": "integer"}

TOOLS = [
    _fn(
        "remember",
        "Save a fact the user explicitly asked you to remember (e.g. 'remember I live in Pune').",
        {"fact": _S},
        ["fact"],
    ),
    _fn(
        "forget",
        "Delete a remembered fact the user asked you to forget.",
        {"fact": _S},
        ["fact"],
    ),
    _fn("recall", "List everything the user asked you to remember."),
    _fn(
        "set_reminder",
        "Set a reminder/alarm. Give 'at' as local 'YYYY-MM-DD HH:MM' OR 'in_minutes'.",
        {"text": _S, "at": _S, "in_minutes": _I},
        ["text"],
    ),
    _fn("list_reminders", "List upcoming reminders."),
    _fn(
        "cancel_reminder",
        "Cancel a reminder by its id or words.",
        {"id_or_text": _S},
        ["id_or_text"],
    ),
    _fn(
        "calendar_events",
        "The user's Google Calendar events for a day ('today', 'tomorrow' or YYYY-MM-DD).",
        {"day": _S, "days": _I},
    ),
    _fn(
        "add_calendar_event",
        "Add an event to the user's Google Calendar (opens it pre-filled; the user clicks Save). "
        "'start' is local 'YYYY-MM-DD HH:MM'.",
        {"title": _S, "start": _S, "minutes": _I},
        ["title", "start"],
    ),
    _fn(
        "morning_brief",
        "Everything for a morning brief: weather, unread mail, today's calendar, reminders and top news.",
        {
            "city": {
                "type": "string",
                "description": "User's home city if known from memory",
            }
        },
    ),
    _fn(
        "read_screen",
        "Look at the user's screen or active window (local OCR + UIA + CLIP vision, private) and answer a question or read an error.",
        {
            "question": _S,
            "mode": {
                "type": "string",
                "description": "'active_monitor', 'active_window', or 'all_monitors'",
            },
        },
    ),
    _fn(
        "media_control",
        "Control music/video and volume: play_pause, next, previous, stop, mute, volume_up, "
        "volume_down, or set_volume with level 0-100.",
        {"action": _S, "level": _I},
        ["action"],
    ),
    _fn("set_brightness", "Set screen brightness 0-100.", {"level": _I}, ["level"]),
    _fn(
        "find_files",
        "Find files in the user's Desktop/Documents/Downloads/Pictures/Videos/Music, newest first. "
        "name = words in the file name (may be empty), kind = extension like pdf/jpg/docx, folder = e.g. Downloads.",
        {"name": _S, "kind": _S, "folder": _S},
    ),
    _fn(
        "open_file",
        "Open a file by full path or from the last find_files result number.",
        {"path": _S, "number": _I},
    ),
    _fn(
        "move_file",
        "Move a file from the last find_files result into Desktop/Documents/Downloads/Pictures/Videos/Music "
        "(asks the user first).",
        {"number": _I, "to_folder": _S},
        ["number", "to_folder"],
    ),
    _fn(
        "list_folder",
        "Navigate and list folders/files inside Desktop, Documents, Downloads, Pictures, Videos, or Music.",
        {"folder": _S, "subfolder": _S},
    ),
    _fn(
        "create_folder",
        "Create a new folder inside Desktop, Documents, Downloads, Pictures, Videos, or Music.",
        {"name": _S, "folder": _S},
        ["name"],
    ),
    _fn(
        "create_file",
        "Create a safe text/code file (.py, .txt, .md, .json, .csv) in Desktop, Documents, Downloads, or workspace.",
        {"name": _S, "folder": _S, "content": _S},
        ["name"],
    ),
    _fn(
        "read_document",
        "Read text from a safe document (txt, md, csv, json, log, py, pdf, docx, pptx) by file name/path or last find_files number.",
        {"target": _S},
        ["target"],
    ),
    _fn(
        "organize_folder",
        "Preferred tool whenever the user asks to organize, sort, or declutter Downloads/Desktop/Documents into category subfolders (Documents, Images, Audio, Videos, Code, Archives, Installers). Call directly; previews plan and asks user confirmation.",
        {"folder": _S},
    ),
    _fn(
        "delete_file",
        "Delete a file from the last find_files result or user folder path (ALWAYS asks the user to confirm first).",
        {"target": _S},
        ["target"],
    ),
    _fn(
        "read_clipboard",
        "Read the text the user copied (only when they ask about what they copied).",
    ),
    _fn("lock_pc", "Lock the PC now."),
    _fn(
        "power",
        "Sleep, restart or shut down the PC (asks the user first).",
        {"action": _S},
        ["action"],
    ),
]
NAMES = {t["function"]["name"] for t in TOOLS}


def _asked(said: str, pattern: str) -> bool:
    return re.search(pattern, said or "", re.I) is not None


def _untrusted(source: str, data: Any) -> dict[str, Any]:
    return {"untrusted": source, "data": data}


# -- memory --------------------------------------------------------------------


_MEMORY_CACHE: list[str] | None = None


def memory_facts(limit: int = 40) -> list[str]:
    global _MEMORY_CACHE
    with _lock:
        if limit == 40 and _MEMORY_CACHE is not None:
            return list(_MEMORY_CACHE)
        with db() as con:
            rows = [
                r[0]
                for r in con.execute(
                    "SELECT fact FROM memory ORDER BY id DESC LIMIT ?", (limit,)
                )
            ]
        if limit == 40:
            _MEMORY_CACHE = list(rows)
        return rows


# -- reminders + events ----------------------------------------------------------
# Events (fired reminders, the morning brief) wait here until the HUD or the
# desktop app picks them up to speak them; Telegram gets them immediately.
_EVENTS: deque[dict[str, Any]] = deque(maxlen=50)
_HUD_LISTENING = {"at": 0.0}


def push_event(kind: str, text: str) -> None:
    _EVENTS.append({"kind": kind, "text": text, "ts": time.time()})


def pop_events() -> list[dict[str, Any]]:
    out = []
    while _EVENTS:
        out.append(_EVENTS.popleft())
    return out


def _parse_when(at: str | None, in_minutes: Any) -> datetime | None:
    if in_minutes not in (None, ""):
        try:
            return datetime.now() + timedelta(minutes=float(in_minutes))
        except (TypeError, ValueError):
            return None
    raw = str(at or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%H:%M"):
        try:
            when = datetime.strptime(raw[:19], fmt)
        except ValueError:
            continue
        if fmt == "%H:%M":
            when = datetime.combine(date.today(), when.time())
            if when < datetime.now():
                when += timedelta(days=1)
        return when
    return None


def _nice(dt: datetime) -> str:
    day = (
        "today"
        if dt.date() == date.today()
        else "tomorrow"
        if dt.date() == date.today() + timedelta(1)
        else f"{dt:%a %d %b}"
    )
    return f"{dt:%I:%M %p}".lstrip("0") + f" {day}"


def _telegram(text: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    try:
        cfg = tomllib.loads(
            (get_config_dir() / "config.toml").read_text(encoding="utf-8")
        )
        chats = str(
            cfg.get("channel", {}).get("telegram", {}).get("allowed_chat_ids", "")
        )
    except Exception:
        chats = ""
    if not token:
        return
    for chat in filter(None, (c.strip() for c in chats.split(","))):
        try:
            httpx.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat, "text": text},
                timeout=15,
            )
        except Exception as exc:  # never log the URL: it contains the token
            logger.warning("Telegram notify failed: %s", type(exc).__name__)


def _kv(key: str, value: str | None = None) -> str | None:
    with _lock, db() as con:
        if value is not None:
            con.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, value))
            return value
        row = con.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        return row[0] if row else None


def _scheduler() -> None:
    """Fire due reminders and the daily morning brief (checked every 15 s)."""
    brief_at = os.environ.get("ULTRON_BRIEF_TIME", "08:00")
    while True:
        try:
            with _lock, db() as con:
                due = con.execute(
                    "SELECT id, text FROM reminders WHERE done=0 AND due<=?",
                    (time.time(),),
                ).fetchall()
                con.executemany(
                    "UPDATE reminders SET done=1 WHERE id=?", [(r[0],) for r in due]
                )
            for _id, text in due:
                push_event("reminder", f"Reminder: {text}")
                _telegram(f"⏰ Reminder: {text}")
            now = datetime.now()
            today = now.strftime("%Y-%m-%d")
            # ponytail: one brief per day, between the set time and noon (PC may boot late).
            if (
                brief_at
                and f"{now:%H:%M}" >= brief_at
                and now.hour < 12
                and _kv("brief_sent") != today
            ):
                _kv("brief_sent", today)
                from ultron.server import ultron_brain

                text, _ = ultron_brain.reply(
                    "brief", [{"role": "user", "content": "Give me my morning brief."}]
                )
                text = ultron_brain.persona(text)
                push_event("brief", text)
                _telegram(f"☀️ {text}")
        except Exception:
            logger.warning("Ultron scheduler error", exc_info=True)
        time.sleep(15)


def _warm_vision() -> None:
    """Load the local model now so the first screen read (and cloud fallback) is fast."""
    try:
        httpx.post(
            f"{LOCAL_URL}/api/generate",
            json={
                "model": VISION_MODEL,
                "keep_alive": VISION_KEEP,
                "options": _vision_options(),
            },
            timeout=180,
        )
    except Exception as exc:
        logger.warning("Couldn't preload %s: %s", VISION_MODEL, exc)


def start() -> None:
    threading.Thread(target=_scheduler, name="ultron-scheduler", daemon=True).start()
    threading.Thread(
        target=_warm_vision, name="ultron-warm-vision", daemon=True
    ).start()


# -- calendar ---------------------------------------------------------------------
_CAL_CACHE: dict[str, Any] = {"at": 0.0, "cal": None}


def _calendar() -> Any:
    import icalendar

    url = os.environ.get("GOOGLE_CALENDAR_ICS", "").strip()
    if not url.startswith("https://"):
        raise RuntimeError(
            "Calendar isn't connected yet: add GOOGLE_CALENDAR_ICS (the secret iCal address) to cloud-keys.env"
        )
    if time.time() - _CAL_CACHE["at"] > 300:
        r = httpx.get(url, timeout=20, follow_redirects=True)
        r.raise_for_status()
        _CAL_CACHE.update(at=time.time(), cal=icalendar.Calendar.from_ical(r.content))
    return _CAL_CACHE["cal"]


def _day(raw: str | None) -> date:
    raw = (raw or "today").strip().lower()
    if raw == "tomorrow":
        return date.today() + timedelta(days=1)
    if raw == "yesterday":
        return date.today() - timedelta(days=1)
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return date.today()


def calendar_events(day: str | None = "today", days: int = 1) -> list[dict[str, str]]:
    import recurring_ical_events

    start = datetime.combine(_day(day), datetime.min.time()).astimezone()
    end = start + timedelta(days=max(1, min(int(days or 1), 7)))
    out = []
    for ev in recurring_ical_events.of(_calendar()).between(start, end):
        s = ev.get("DTSTART").dt
        all_day = not isinstance(s, datetime)
        when = s if all_day else s.astimezone()
        out.append(
            {
                "title": str(ev.get("SUMMARY", "(no title)"))[:120],
                "when": f"{when:%a %d %b}" + ("" if all_day else f" {when:%I:%M %p}"),
                "location": str(ev.get("LOCATION", ""))[:80],
                "_sort": str(when),
            }
        )
    out.sort(key=lambda e: e.pop("_sort"))
    return out


# -- screen ------------------------------------------------------------------------


def read_screen(question: str, mode: str = "active_monitor") -> str:
    """Delegate on-demand screen inspection to vision_control (UIA + WinRT OCR + CLIP vision)."""
    from ultron.server import vision_control

    return vision_control.analyze_screen(question, mode=mode)


# -- media / input -------------------------------------------------------------------
_VK = {
    "play_pause": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
    "stop": 0xB2,
    "mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
}


def _tap(vk: int, times: int = 1) -> None:
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)


# -- files ---------------------------------------------------------------------------
_HOME = Path.home()
_FOLDERS = ["Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"]
_SKIP_DIRS = {
    "node_modules",
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "AppData",
    "$RECYCLE.BIN",
}
_SECRET_FILE = re.compile(
    r"(\.env$|\.pem$|\.key$|\.pfx$|\.p12$|\.kdbx$|id_rsa|id_ed25519|password|passwd|secret|"
    r"credential|wallet|seed|recovery|cloud-keys|token)",
    re.I,
)
_RISKY_EXT = {
    ".exe",
    ".msi",
    ".bat",
    ".cmd",
    ".ps1",
    ".vbs",
    ".vbe",
    ".js",
    ".jse",
    ".wsf",
    ".hta",
    ".scr",
    ".lnk",
    ".jar",
    ".py",
    ".pyw",
    ".reg",
    ".com",
    ".cpl",
    ".msc",
    ".url",
    ".iso",
    ".img",
}
_LAST_FILES: list[Path] = []


def _roots(folder: str | None) -> list[Path]:
    names = [
        f for f in _FOLDERS if folder and f.lower() == folder.strip().lower()
    ] or _FOLDERS
    roots = [_HOME / n for n in names]
    roots += [p / n for p in _HOME.glob("OneDrive*") for n in names]
    return [r for r in roots if r.is_dir()]


def find_files(name: str = "", kind: str = "", folder: str = "") -> list[Path]:
    words = [w for w in re.split(r"\W+", (name or "").lower()) if w]
    ext = "." + kind.strip(". ").lower() if kind and kind.strip(". ") else ""
    hits: list[tuple[float, Path]] = []
    scanned = 0
    for root in _roots(folder):
        base_depth = len(root.parts)
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [
                d
                for d in dirs
                if d not in _SKIP_DIRS
                and not d.startswith(".")
                and len(Path(dirpath).parts) - base_depth < 4
            ]
            for f in files:
                scanned += 1
                low = f.lower()
                if (
                    _SECRET_FILE.search(low)
                    or (ext and not low.endswith(ext))
                    or not all(w in low for w in words)
                ):
                    continue
                p = Path(dirpath) / f
                try:
                    hits.append((p.stat().st_mtime, p))
                except OSError:
                    pass
            if scanned > 60000:  # ponytail: scan cap keeps it ~1-2 s on a big disk
                break
    hits.sort(reverse=True)
    return [p for _, p in hits[:10]]


def _show(p: Path) -> str:
    try:
        return str(p.relative_to(_HOME))  # no username/full path to the cloud
    except ValueError:
        return p.name


def _open_path_visible(path_str: str) -> str:
    """Open *path_str* inside WinSta0\\Default and verify a visible window appears."""
    from ultron.server import desktop_bridge

    p = Path(path_str)
    if not p.exists():
        return f"File not found: {p}."
    if not desktop_bridge.session_environment()["is_interactive_default"]:
        handled, remote = desktop_bridge.maybe_forward(
            "assistant_tools",
            "open_file",
            {"path": str(p)},
            f"open {p.name}",
            op="execute",
        )
        if handled:
            return str(remote)

    before_hwnds: set[int] = set()
    try:
        from ultron.server import vision_control

        before_hwnds = {int(w["hwnd"]) for w in vision_control.list_windows()}
    except Exception:
        pass

    os.startfile(str(p))  # noqa: S606 -- verified safe/user-requested file path

    # Verify a visible window opens in the interactive session and bring it to foreground
    try:
        from ultron.server import desktop_control, vision_control

        stem_l = p.stem.lower()
        name_l = p.name.lower()
        deadline = time.monotonic() + 4.5
        while time.monotonic() < deadline:
            time.sleep(0.35)
            wins = vision_control.list_windows()
            matched = next(
                (
                    w
                    for w in wins
                    if stem_l in str(w.get("title") or "").lower()
                    or name_l in str(w.get("title") or "").lower()
                    or (
                        int(w["hwnd"]) not in before_hwnds
                        and int(w["hwnd"]) > 0
                        and str(w.get("title") or "").strip()
                    )
                ),
                None,
            )
            if matched is not None:
                hwnd = int(matched["hwnd"])
                ver = desktop_bridge.verify_window(hwnd)
                if ver.get("exists"):
                    u32 = ctypes.windll.user32
                    if not ver.get("visible"):
                        u32.ShowWindow(hwnd, 5)
                    elif u32.IsIconic(hwnd):
                        u32.ShowWindow(hwnd, 9)
                    desktop_control.focus(hwnd)
                    ver2 = desktop_bridge.verify_window(hwnd)
                    if ver2.get("visible") and ver2.get("same_console_session"):
                        return (
                            f"Opened {p.name} visibly ({ver2.get('title') or p.name})."
                        )
    except Exception:
        pass
    return f"Opened {p.name}."


def _clipboard() -> str:
    r = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return (r.stdout or "").strip()


# -- dispatcher ------------------------------------------------------------------------


def run(name: str, args: dict[str, Any], said: str) -> Any:
    global _MEMORY_CACHE
    if name == "remember":
        fact = re.sub(r"\s+", " ", str(args.get("fact", ""))).strip()[:300]
        if not _asked(
            said,
            r"\b(remember|don'?t forget|note (that|down)|keep in mind|yaad rakh|save (this|that))\b",
        ):
            return "Only save memories when the user explicitly asks you to remember something."
        if not fact:
            return "Nothing to remember."
        if looks_secret(fact):
            return "I don't store passwords, codes or keys. Keep those in a password manager."
        with _lock, db() as con:
            con.execute(
                "INSERT OR IGNORE INTO memory (fact, ts) VALUES (?,?)",
                (fact, time.time()),
            )
            con.execute(
                "DELETE FROM memory WHERE id <= (SELECT MAX(id) - 200 FROM memory)"
            )
            _MEMORY_CACHE = None
        return f"Remembered: {fact}"

    if name == "forget":
        words = str(args.get("fact", "")).strip()
        if not words or not _asked(said, r"\b(forget|delete|remove|erase|bhool)\b"):
            return "Only forget things when the user asks."
        with _lock, db() as con:
            n = con.execute(
                "DELETE FROM memory WHERE fact LIKE ?", (f"%{words}%",)
            ).rowcount
            _MEMORY_CACHE = None
        return f"Forgot {n} thing(s)." if n else "I had nothing like that saved."

    if name == "recall":
        return {"remembered": memory_facts(200)}

    if name == "set_reminder":
        text = str(args.get("text", "")).strip()[:200]
        if not _asked(
            said, r"\b(remind|reminder|alarm|wake me|alert me|yaad dila|notify me)\b"
        ):
            return "Only set reminders the user asked for."
        when = _parse_when(args.get("at"), args.get("in_minutes"))
        if not text or when is None:
            return "I need what to remind about and when (local 'YYYY-MM-DD HH:MM' or in_minutes)."
        if when < datetime.now() - timedelta(minutes=1):
            return f"{when:%Y-%m-%d %H:%M} is in the past. Ask the user for the right time."
        with _lock, db() as con:
            con.execute(
                "INSERT INTO reminders (due, text) VALUES (?,?)",
                (when.timestamp(), text),
            )
        return f"Reminder set for {_nice(when)}: {text}"

    if name == "list_reminders":
        with _lock, db() as con:
            rows = con.execute(
                "SELECT id, due, text FROM reminders WHERE done=0 ORDER BY due"
            ).fetchall()
        return {
            "reminders": [
                {"id": i, "when": _nice(datetime.fromtimestamp(d)), "text": t}
                for i, d, t in rows
            ]
        }

    if name == "cancel_reminder":
        key = str(args.get("id_or_text", "")).strip()
        with _lock, db() as con:
            if key.isdigit():
                n = con.execute(
                    "UPDATE reminders SET done=1 WHERE done=0 AND id=?", (int(key),)
                ).rowcount
            else:
                n = con.execute(
                    "UPDATE reminders SET done=1 WHERE done=0 AND text LIKE ?",
                    (f"%{key}%",),
                ).rowcount
        return f"Cancelled {n} reminder(s)." if n else "No matching reminder."

    if name == "calendar_events":
        return _untrusted(
            "the user's calendar (event titles may come from other people)",
            calendar_events(args.get("day"), args.get("days") or 1),
        )

    if name == "add_calendar_event":
        title = str(args.get("title", "")).strip()[:150]
        start = _parse_when(args.get("start"), None)
        if not title or start is None:
            return "I need a title and a start time (local 'YYYY-MM-DD HH:MM')."
        end = start + timedelta(minutes=int(args.get("minutes") or 60))
        fmt = "%Y%m%dT%H%M%S"
        url = (
            "https://calendar.google.com/calendar/render?action=TEMPLATE"
            f"&text={quote(title)}&dates={start:{fmt}}/{end:{fmt}}"
        )
        webbrowser.open(url)
        return f"I've opened '{title}' for {_nice(start)} in Google Calendar. Ask the user to click Save there."

    if name == "morning_brief":
        from ultron.server import ultron_brain

        brief: dict[str, Any] = {"date": f"{datetime.now():%A %d %B}"}
        city = str(args.get("city") or os.environ.get("ULTRON_HOME_CITY", "")).strip()
        parts = {
            "weather": (lambda: ultron_brain.get_weather(city)) if city else None,
            "email": lambda: ultron_brain.check_email(3),
            "calendar": lambda: calendar_events("today"),
            "news": lambda: [
                {"title": n.get("title"), "source": n.get("source")}
                for n in __import__("ddgs")
                .DDGS()
                .news("India top news today", max_results=4)
            ],
        }
        for key, fn in parts.items():
            try:
                brief[key] = (
                    fn()
                    if fn
                    else "unknown city: ask the user to say 'remember I live in <city>'"
                )
            except Exception as exc:
                brief[key] = f"unavailable ({exc})"
        brief["reminders_today"] = [
            r
            for r in run("list_reminders", {}, "")["reminders"]
            if r["when"].endswith("today")
        ]
        return _untrusted("weather, inbox, calendar and news", brief)

    if name == "read_screen":
        if not _asked(
            said,
            r"\b(screen|display|monitor|window|looking at|on my (pc|laptop|computer)|error|explain|button|what('?s| is) open|dekh|see this|what('?s| is) this)\b",
        ):
            return "Only look at the screen when the user asks about their screen."
        # The local model's answer goes straight to the user; the cloud model never sees it.
        return {
            "final": read_screen(
                str(args.get("question", "")),
                mode=str(args.get("mode", "active_monitor") or "active_monitor"),
            )
            or "I couldn't make out the screen."
        }

    if name == "media_control":
        action = str(args.get("action", "")).lower().replace(" ", "_").replace("-", "_")
        if action == "set_volume":
            level = max(0, min(int(args.get("level") or 0), 100))
            _tap(_VK["volume_down"], 50)  # to 0, then up in 2% steps
            _tap(_VK["volume_up"], round(level / 2))
            return f"Volume set to about {level}%."
        if action in ("volume_up", "volume_down"):
            _tap(_VK[action], 5)
            return f"Volume {'up' if action.endswith('up') else 'down'} 10%."
        if action in _VK:
            _tap(_VK[action])
            return f"Done: {action.replace('_', ' ')}."
        return f"Unknown media action {action}."

    if name == "set_brightness":
        level = max(0, min(int(args.get("level") or 0), 100))
        r = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | "
                f"Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1;Brightness={level}}}) | Out-Null",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return (
            f"Brightness set to {level}%."
            if r.returncode == 0
            else "This screen doesn't allow brightness control."
        )

    if name == "find_files":
        q_name = str(
            args.get("name")
            or args.get("pattern")
            or args.get("filename")
            or args.get("query")
            or ""
        ).strip()
        q_folder = str(
            args.get("folder") or args.get("location") or args.get("path") or ""
        ).strip()
        if q_folder and ("\\" in q_folder or "/" in q_folder):
            q_folder = Path(q_folder).name
        found = find_files(
            q_name,
            str(args.get("kind", "")),
            q_folder,
        )
        _LAST_FILES[:] = found
        if not found:
            return "No matching files in the user's folders."
        return _untrusted(
            "file names on the PC",
            [
                {
                    "number": i + 1,
                    "file": _show(p),
                    "modified": f"{datetime.fromtimestamp(p.stat().st_mtime):%d %b %Y %H:%M}",
                    "size_kb": round(p.stat().st_size / 1024),
                }
                for i, p in enumerate(found)
            ],
        )

    if name in ("open_file", "move_file"):
        raw_path = str(args.get("path") or "").strip()
        if name == "open_file" and raw_path:
            p = Path(raw_path)
            if not p.is_file():
                p = next(
                    (f for f in _LAST_FILES if f.name.lower() == raw_path.lower()), p
                )
            if not p.is_file():
                return f"File not found: {raw_path}."
            if p.suffix.lower() in _RISKY_EXT:
                return {
                    "confirm": f"{p.name} is a program or script; opening it runs it. Say yes to run it, or cancel.",
                    "action": "open_file",
                    "args": {"path": str(p)},
                }
            return _open_path_visible(str(p))
        try:
            p = _LAST_FILES[int(args.get("number")) - 1]
        except (TypeError, ValueError, IndexError):
            return "Use a valid path or a number from the last find_files result (search first)."
        if name == "move_file":
            dest = next(
                (
                    f
                    for f in _FOLDERS
                    if f.lower() == str(args.get("to_folder", "")).strip().lower()
                ),
                None,
            )
            if dest is None:
                return f"I can only move files into {', '.join(_FOLDERS)}."
            return {
                "confirm": f"I'm about to move {p.name} to {dest}. Say yes to move it, or cancel.",
                "action": "move_file",
                "args": {"path": str(p), "to": dest},
            }
        if p.suffix.lower() in _RISKY_EXT:
            return {
                "confirm": f"{p.name} is a program or script; opening it runs it. Say yes to run it, or cancel.",
                "action": "open_file",
                "args": {"path": str(p)},
            }
        return _open_path_visible(str(p))

    if name == "list_folder":
        folder = str(args.get("folder") or "").strip()
        sub = str(args.get("subfolder") or "").strip()
        roots = _roots(folder)
        if not roots:
            return f"Folder not found. Try {', '.join(_FOLDERS)}."
        target_dir = roots[0]
        if sub:
            cand = (target_dir / sub).resolve()
            if not cand.is_relative_to(target_dir.resolve()) or not cand.is_dir():
                return f"Subfolder {sub} not found in {target_dir.name}."
            target_dir = cand
        dirs = sorted(
            d.name
            for d in target_dir.iterdir()
            if d.is_dir() and not d.name.startswith(".")
        )[:15]
        files = [
            f
            for f in target_dir.iterdir()
            if f.is_file() and not _SECRET_FILE.search(f.name)
        ]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        _LAST_FILES[:] = files[:10]
        return _untrusted(
            f"folder {_show(target_dir)}",
            {
                "path": _show(target_dir),
                "folders": dirs,
                "files": [
                    {"number": i + 1, "name": f.name} for i, f in enumerate(files[:10])
                ],
            },
        )

    if name == "create_folder":
        raw_name = re.sub(r'[<>:"/\\|?*]', "", str(args.get("name", "")).strip())[:80]
        folder = str(args.get("folder") or "Desktop").strip()
        roots = _roots(folder)
        if not raw_name or raw_name in {".", ".."} or not roots:
            return f"Please give a valid folder name inside {', '.join(_FOLDERS)}."
        dest = (roots[0] / raw_name).resolve()
        if not dest.is_relative_to(roots[0].resolve()):
            return "Blocked: invalid folder location."
        dest.mkdir(parents=True, exist_ok=True)
        return f"Created folder {raw_name} in {roots[0].name}."

    if name == "create_file":
        raw_path = str(args.get("path", "")).strip()
        raw_name = Path(str(args.get("name", "")).strip() or raw_path).name
        if not raw_name:
            return f"Please specify a filename and folder in {', '.join(_FOLDERS)}."
        if _SECRET_FILE.search(raw_name):
            return f"Blocked: cannot create protected/secret file '{raw_name}'."
        ext = Path(raw_name).suffix.lower() or ".txt"
        if ext not in {".py", ".txt", ".md", ".json", ".csv", ".yaml", ".yml"}:
            return f"I can only safely create plain text or Python files (.py, .txt, .md, .json, .csv), not {raw_name}."
        content = str(args.get("content") or "")[:20000]
        if raw_path and Path(raw_path).is_absolute():
            dest = Path(raw_path).expanduser().resolve()
            if not any(dest.is_relative_to(r.resolve()) for r in _roots("")):
                return f"Blocked: file location must be inside {', '.join(_FOLDERS)}."
        else:
            folder = str(
                args.get("folder")
                or (Path(raw_path).parent.name if raw_path else "")
                or "Desktop"
            ).strip()
            roots = _roots(folder)
            if not roots:
                return f"Please specify a filename and folder in {', '.join(_FOLDERS)}."
            dest = (roots[0] / raw_name).resolve()
            if not dest.is_relative_to(roots[0].resolve()):
                return "Blocked: invalid file location."
        dest.write_text(content, encoding="utf-8")
        _LAST_FILES.insert(0, dest)
        del _LAST_FILES[10:]
        return f"Created {dest.name} in {dest.parent.name}."

    if name == "read_document":
        raw = str(
            args.get("target")
            or args.get("file_path")
            or args.get("path")
            or args.get("name")
            or args.get("file")
            or ""
        ).strip()
        p: Path | None = None
        if raw.isdigit() and 1 <= int(raw) <= len(_LAST_FILES):
            p = _LAST_FILES[int(raw) - 1]
        else:
            cand = Path(raw).expanduser()
            if cand.is_file():
                p = cand.resolve()
            else:
                hits = find_files(name=raw)
                p = hits[0] if hits else None
        if p is None or not p.is_file():
            return f"I couldn't find document '{raw}'."
        if _SECRET_FILE.search(p.name) or not any(
            p.resolve().is_relative_to(r.resolve()) or p.resolve() == r.resolve()
            for r in _roots("")
        ):
            return f"Access denied for {p.name}."
        ext = p.suffix.lower()
        if ext == ".pdf":
            try:
                from pypdf import PdfReader

                reader = PdfReader(str(p))
                text = "\n".join(
                    (pg.extract_text() or "") for pg in reader.pages[:8]
                ).strip()
            except Exception as exc:
                return f"Could not read PDF {p.name}: {exc}"
        elif ext == ".docx":
            try:
                from docx import Document

                doc = Document(str(p))
                parts = [par.text for par in doc.paragraphs if par.text.strip()]
                for tbl in doc.tables[:5]:
                    for row in tbl.rows[:15]:
                        parts.append(" | ".join(c.text.strip() for c in row.cells))
                text = "\n".join(parts).strip()[:8000]
            except Exception as exc:
                return f"Could not read DOCX {p.name}: {exc}"
        elif ext == ".pptx":
            try:
                from pptx import Presentation

                prs = Presentation(str(p))
                parts = []
                for idx, slide in enumerate(prs.slides, 1):
                    if idx > 20:
                        break
                    stext = [
                        sh.text.strip()
                        for sh in slide.shapes
                        if getattr(sh, "has_text_frame", False) and sh.text.strip()
                    ]
                    if stext:
                        parts.append(f"[Slide {idx}] " + " | ".join(stext))
                text = "\n".join(parts).strip()[:8000]
            except Exception as exc:
                return f"Could not read PPTX {p.name}: {exc}"
        elif ext in {
            ".txt",
            ".md",
            ".csv",
            ".json",
            ".log",
            ".py",
            ".yaml",
            ".yml",
            ".toml",
            ".ini",
            ".html",
        }:
            text = p.read_text(encoding="utf-8", errors="replace")[:8000]
        else:
            return f"Unsupported document format {ext} for reading."
        lines = text.splitlines()[: max(10, min(int(args.get("max_lines") or 50), 120))]
        body = "\n".join(lines).strip()
        if looks_secret(body):
            return f"{p.name} appears to contain sensitive secrets, so I won't read it aloud."
        return _untrusted(
            f"document {p.name}", {"file": p.name, "content": body[:3500]}
        )

    if name == "organize_folder":
        folder = str(args.get("folder") or "Downloads").strip()
        roots = _roots(folder)
        if not roots:
            return f"Folder not found. Try {', '.join(_FOLDERS)}."
        base = roots[0].resolve()
        cat_map = {
            "Documents": {
                ".pdf",
                ".docx",
                ".doc",
                ".txt",
                ".md",
                ".rtf",
                ".pptx",
                ".ppt",
                ".xlsx",
                ".xls",
                ".csv",
            },
            "Images": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"},
            "Videos": {".mp4", ".mkv", ".mov", ".avi", ".webm"},
            "Audio": {".mp3", ".wav", ".m4a", ".flac", ".ogg"},
            "Code": {
                ".py",
                ".js",
                ".ts",
                ".json",
                ".html",
                ".css",
                ".yml",
                ".yaml",
                ".toml",
                ".sql",
            },
            "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
            "Installers": {".exe", ".msi", ".msix"},
        }
        moves: list[dict[str, str]] = []
        counts: dict[str, int] = {}
        for item in sorted(base.iterdir(), key=lambda x: x.name.lower()):
            if (
                not item.is_file()
                or _SECRET_FILE.search(item.name)
                or item.name.startswith(".")
            ):
                continue
            ext = item.suffix.lower()
            cat = next((c for c, exts in cat_map.items() if ext in exts), "Other")
            dest_file = (base / cat / item.name).resolve()
            if not dest_file.is_relative_to(base) or dest_file.exists():
                continue
            moves.append({"src": str(item), "category": cat})
            counts[cat] = counts.get(cat, 0) + 1
            if len(moves) >= 100:
                break
        if not moves:
            return f"No unorganized files found directly inside {base.name}."
        summary = ", ".join(f"{n} into {cat}" for cat, n in sorted(counts.items()))
        return {
            "confirm": (
                f"I'm ready to organize {len(moves)} file(s) in {base.name} ({summary}). "
                "Say yes to move them into subfolders, or cancel."
            ),
            "action": "organize_folder",
            "args": {"base": str(base), "moves": moves},
        }

    if name == "delete_file":
        raw = str(args.get("target", "")).strip()
        p_del: Path | None = None
        if raw.isdigit() and 1 <= int(raw) <= len(_LAST_FILES):
            p_del = _LAST_FILES[int(raw) - 1]
        elif raw:
            hits = find_files(name=raw)
            p_del = hits[0] if hits else None
        if p_del is None or not p_del.is_file():
            return f"I couldn't find a file matching '{raw}' to delete."
        if _SECRET_FILE.search(p_del.name):
            return f"Protected file {p_del.name} cannot be deleted by Ultron."
        return {
            "confirm": f"I'm about to delete {_show(p_del)}. This permanently removes the file. Say yes to delete it, or cancel.",
            "action": "delete_file",
            "args": {"path": str(p_del)},
        }

    if name == "read_clipboard":
        if not _asked(said, r"\b(clipboard|copied|copy|paste)\b"):
            return "Only read the clipboard when the user asks about what they copied."
        text = _clipboard()[:4000]
        return _untrusted("the clipboard", text or "(the clipboard has no text)")

    if name == "lock_pc":
        ctypes.windll.user32.LockWorkStation()
        return "PC locked."

    if name == "power":
        action = str(args.get("action", "")).lower().strip()
        action = {
            "shutdown": "shut down",
            "shut_down": "shut down",
            "reboot": "restart",
        }.get(action, action)
        if action not in ("sleep", "restart", "shut down"):
            return "I can sleep, restart or shut down the PC."
        return {
            "confirm": f"I'm about to {action} the PC. Unsaved work may be lost. Say yes to {action}, or cancel.",
            "action": "power",
            "args": {"action": action},
        }

    return f"Unknown assistant tool {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    """Run an action the user approved."""
    if action == "open_file":
        return _open_path_visible(str(args["path"]))
    if action == "move_file":
        src = Path(args["path"])
        dest = _HOME / args["to"] / src.name
        if dest.exists():
            return f"{dest.name} already exists in {args['to']}; I didn't overwrite it."
        shutil.move(str(src), str(dest))
        return f"Moved {src.name} to {args['to']}."
    if action == "delete_file":
        target = Path(args["path"]).resolve()
        if not target.exists() or not target.is_file():
            return "That file no longer exists."
        if _SECRET_FILE.search(target.name) or not any(
            target.is_relative_to(r.resolve()) for r in _roots("")
        ):
            return f"Blocked: refusing to delete protected path {target.name}."
        target.unlink()
        return f"Deleted {target.name}."
    if action == "organize_folder":
        base = Path(args["base"]).resolve()
        if not any(
            base.is_relative_to(r.resolve()) or base == r.resolve() for r in _roots("")
        ):
            return "Blocked: folder must be inside user folders."
        moved = 0
        skipped = 0
        for mv in args.get("moves") or []:
            src = Path(mv["src"]).resolve()
            cat = (
                re.sub(r'[<>:"/\\|?*]', "", str(mv.get("category") or "Other")).strip()
                or "Other"
            )
            dest_dir = (base / cat).resolve()
            dest = (dest_dir / src.name).resolve()
            if (
                not src.is_file()
                or _SECRET_FILE.search(src.name)
                or not src.is_relative_to(base)
                or not dest.is_relative_to(base)
                or dest.exists()
            ):
                skipped += 1
                continue
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            moved += 1
        return f"Organized {moved} file(s) into subfolders in {base.name}." + (
            f" Skipped {skipped} existing/protected." if skipped else ""
        )
    if action == "power":
        cmd = {
            "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
            "restart": ["shutdown", "/r", "/t", "5"],
            "shut down": ["shutdown", "/s", "/t", "5"],
        }[args["action"]]
        subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (
            f"Okay, {args['action']} in 5 seconds."
            if args["action"] != "sleep"
            else "Going to sleep."
        )
    return f"Unknown action {action}"


if __name__ == "__main__":  # self-check of the gates (no side effects)
    assert run("remember", {"fact": "I like tea"}, "what's the weather").startswith(
        "Only"
    )
    assert "don't store" in run(
        "remember", {"fact": "my password: hunter2"}, "remember my password: hunter2"
    )
    assert run(
        "set_reminder", {"text": "x", "in_minutes": 5}, "open google"
    ).startswith("Only")
    assert run("read_clipboard", {}, "open notepad").startswith("Only")
    assert run("read_screen", {}, "send it").startswith("Only")
    assert _parse_when("2030-01-02 18:30", None) == datetime(2030, 1, 2, 18, 30)
    assert run("power", {"action": "shutdown"}, "shut down")["action"] == "power"
    assert (
        _SECRET_FILE.search("cloud-keys.env")
        and _SECRET_FILE.search("id_rsa")
        and not _SECRET_FILE.search("report.pdf")
    )
    t = time.time()
    print(
        "files:",
        [_show(p) for p in find_files(kind="pdf", folder="Downloads")][:3],
        f"{time.time() - t:.1f}s",
    )
    print("assistant tool gates ok")
