"""Ultron desktop control: real mouse clicks and key presses in any Windows app.

Ultron finds *where* to click with Windows UI Automation (the accessibility
tree screen readers use: every button's name and on-screen rectangle), then
moves the real mouse there and clicks, like a person would. That also works on
the browser's own prompts (e.g. Edge's "Open DevTools?") and native apps.

Safety (OWASP LLM06): clicking anything that sounds destructive or outbound
(delete, send, buy, install, ...) and risky key combos (Alt+F4, Shift+Delete,
...) are only *prepared* ({"confirm": ...}) and run after the user's "yes".
Password fields (flagged by Windows itself) are never typed into.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import os
import re
import time
from typing import Any, NamedTuple

import psutil

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "desktop_elements",
            "description": "List the buttons, links, menus and fields visible in a desktop app window (any app, incl. the browser's own prompts). Use before desktop_click.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {
                        "type": "string",
                        "description": "App name, e.g. Edge, Chrome, File Explorer, Settings, Notepad; empty = the active window",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_click",
            "description": (
                "Really click (with the mouse) a UI element in a desktop app by visible name or by 1-based ordinal index "
                "(e.g., index=3, element_type='Button' for 'third button')."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "index": {
                        "type": "integer",
                        "description": "1-based ordinal index when selecting e.g. 3rd button",
                    },
                    "element_type": {
                        "type": "string",
                        "description": "Optional type filter: Button, Link, Edit",
                    },
                    "app": {"type": "string"},
                    "double": {"type": "boolean"},
                    "right": {"type": "boolean"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_type",
            "description": "Type text with the real keyboard into a field (by its name) or the focused field of a desktop app and verify input.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "field": {"type": "string"},
                    "app": {"type": "string"},
                    "clear_first": {"type": "boolean"},
                    "press_enter": {"type": "boolean"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_keys",
            "description": "Press a real key or shortcut in a desktop app, e.g. 'f12', 'ctrl+s', 'ctrl+a', 'ctrl+c', 'ctrl+v', 'ctrl+l', 'enter', 'alt+tab'.",
            "parameters": {
                "type": "object",
                "properties": {"keys": {"type": "string"}, "app": {"type": "string"}},
                "required": ["keys"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_mouse",
            "description": "Control real mouse movement, clicking, dragging, or scrolling (prefers UI element name, falls back to screen coordinates).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "move",
                            "click",
                            "double_click",
                            "right_click",
                            "drag",
                            "scroll",
                        ],
                    },
                    "target": {"type": "string"},
                    "app": {"type": "string"},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "end_x": {"type": "integer"},
                    "end_y": {"type": "integer"},
                    "direction": {"type": "string", "enum": ["up", "down"]},
                    "amount": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_window",
            "description": "Inspect or control desktop windows: list open windows, get active app, switch/focus, maximize, minimize, or restore.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list",
                            "active",
                            "focus",
                            "switch",
                            "maximize",
                            "minimize",
                            "restore",
                        ],
                    },
                    "app": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_clipboard",
            "description": "Perform clipboard actions: get, set, select_all_copy, or paste.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["get", "set", "select_all_copy", "paste"],
                    },
                    "text": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_calc",
            "description": "Calculate a math expression in Windows Calculator (e.g. '125 * 25') and verify the result on screen.",
            "parameters": {
                "type": "object",
                "properties": {"expression": {"type": "string"}},
                "required": ["expression"],
            },
        },
    },
]
NAMES = {t["function"]["name"] for t in TOOLS}

_RISKY = re.compile(
    r"\b(delete|remove|erase|format|uninstall|install|send|post|publish|submit|buy|pay|purchase|order|"
    r"transfer|empty recycle|reset|sign out|log ?out|shut ?down|restart|turn off|allow|grant|accept|agree)\b",
    re.I,
)
_RISKY_KEYS = {
    "alt+f4",
    "ctrl+w",
    "ctrl+shift+w",
    "shift+delete",
    "delete",
    "ctrl+shift+delete",
    "ctrl+alt+delete",
    "win+l",
}

_VK = {
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "pageup": 0x21,
    "pagedown": 0x22,
    "home": 0x24,
    "end": 0x23,
    "insert": 0x2D,
    "printscreen": 0x2C,
    "minus": 0xBD,
    "-": 0xBD,
    "equal": 0xBB,
    "=": 0xBB,
    "plus": 0xBB,
    "comma": 0xBC,
    ",": 0xBC,
    "period": 0xBE,
    ".": 0xBE,
    "slash": 0xBF,
    "/": 0xBF,
    "semicolon": 0xBA,
    ";": 0xBA,
    "apostrophe": 0xDE,
    "'": 0xDE,
    "lbracket": 0xDB,
    "[": 0xDB,
    "rbracket": 0xDD,
    "]": 0xDD,
    "backslash": 0xDC,
    "\\": 0xDC,
    "grave": 0xC0,
    "`": 0xC0,
}
_VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_CONTROL_ENABLED = True
_CONTROL_STATE = {"controlling": False, "last_action": "", "at": 0.0}
_LAST_HWND = 0


def is_control_enabled() -> bool:
    """Return True if runtime computer-control automation is enabled."""
    if os.environ.get("ULTRON_DISABLE_DESKTOP_CONTROL", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return False
    return _CONTROL_ENABLED


def set_control_enabled(enabled: bool) -> bool:
    """Toggle runtime mouse/keyboard desktop automation."""
    global _CONTROL_ENABLED
    _CONTROL_ENABLED = bool(enabled)
    return _CONTROL_ENABLED


def control_status() -> dict[str, Any]:
    """Return whether desktop input automation is actively executing."""
    return dict(_CONTROL_STATE)


def _ensure_dpi_aware() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


# -- real input --------------------------------------------------------------------


def focus(hwnd: int) -> bool:
    """Bring a window to the foreground reliably.

    Windows only lets the app that owns the foreground take focus. Attaching
    our thread's input to the foreground thread for a moment makes us part of
    that owner, so SetForegroundWindow is honoured (no Alt-key trick needed).
    """
    global _LAST_HWND
    if hwnd and _user32.IsWindow(hwnd):
        _LAST_HWND = hwnd
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    fg = _user32.GetForegroundWindow()
    if fg == hwnd:
        return True
    me = _kernel32.GetCurrentThreadId()
    fg_thread = _user32.GetWindowThreadProcessId(fg, None) if fg else 0
    target_thread = _user32.GetWindowThreadProcessId(hwnd, None)
    for t in {fg_thread, target_thread} - {0, me}:
        _user32.AttachThreadInput(me, t, True)
    try:
        _user32.BringWindowToTop(hwnd)
        _user32.SetForegroundWindow(hwnd)
        _user32.SetFocus(hwnd)
    finally:
        for t in {fg_thread, target_thread} - {0, me}:
            _user32.AttachThreadInput(me, t, False)
    time.sleep(0.15)
    if _user32.GetForegroundWindow() != hwnd:  # last resort: the Alt-tap unlock
        _user32.keybd_event(0x12, 0, 0, 0)
        _user32.keybd_event(0x12, 0, 2, 0)
        _user32.SetForegroundWindow(hwnd)
        time.sleep(0.15)
    return _user32.GetForegroundWindow() == hwnd


def press(combo: str) -> None:
    """Press e.g. 'f12', 'ctrl+shift+i' with real key events."""
    keys = [k.strip().lower() for k in combo.split("+") if k.strip()]
    vks = []
    for k in keys:
        if k in _VK:
            vks.append(_VK[k])
        elif len(k) == 1 and k.isalnum():
            vks.append(ord(k.upper()))
        else:
            raise ValueError(f"Unknown key: {k}")
    for vk in vks:
        _user32.keybd_event(vk, 0, 0, 0)
    for vk in reversed(vks):
        _user32.keybd_event(vk, 0, 2, 0)


def move_to(x: int, y: int) -> None:
    """Move mouse cursor to screen coordinate *(x, y)* cleanly."""
    _ensure_dpi_aware()
    _user32.SetCursorPos(int(x), int(y))
    time.sleep(0.03)


def click_at(x: int, y: int, *, double: bool = False, right: bool = False) -> None:
    """Move the real mouse to screen point (x, y) and click."""
    move_to(x, y)
    down, up = (0x0008, 0x0010) if right else (0x0002, 0x0004)
    time.sleep(0.02)
    for _ in range(2 if double else 1):
        _user32.mouse_event(down, 0, 0, 0, 0)
        _user32.mouse_event(up, 0, 0, 0, 0)
        time.sleep(0.05)


def drag_between(x1: int, y1: int, x2: int, y2: int, steps: int = 12) -> None:
    """Press left button at (x1, y1), smoothly drag to (x2, y2), and release."""
    move_to(x1, y1)
    _user32.mouse_event(0x0002, 0, 0, 0, 0)
    steps = max(2, min(steps, 40))
    for i in range(1, steps + 1):
        ix = int(x1 + (x2 - x1) * i / steps)
        iy = int(y1 + (y2 - y1) * i / steps)
        _user32.SetCursorPos(ix, iy)
        time.sleep(0.015)
    _user32.mouse_event(0x0004, 0, 0, 0, 0)


def scroll_mouse(direction: str = "down", amount: int = 3) -> None:
    """Scroll vertically using Windows wheel delta (120 per notch)."""
    notches = max(1, min(int(amount or 3), 20))
    delta = (
        120 * notches
        if (direction or "down").lower().startswith("u")
        else -120 * notches
    )
    _user32.mouse_event(0x0800, 0, 0, ctypes.c_uint32(delta).value, 0)


def type_text(text: str) -> None:
    """Type any Unicode text with real key events (no clipboard involved)."""

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", w.WORD),
            ("wScan", w.WORD),
            ("dwFlags", w.DWORD),
            ("time", w.DWORD),
            ("dwExtraInfo", ctypes.POINTER(w.ULONG)),
        ]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", w.DWORD), ("u", _U)]

    for ch in text:
        if ch == "\n":
            press("enter")
            continue
        for flags in (0x0004, 0x0004 | 0x0002):  # KEYEVENTF_UNICODE (+ KEYUP)
            inp = INPUT(type=1, u=_U(ki=KEYBDINPUT(0, ord(ch), flags, 0, None)))
            _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        time.sleep(0.005)


# -- UI Automation -----------------------------------------------------------------


def _is_ultron_ui_title(title: str) -> bool:
    """Return True if *title* belongs to DELTA's own orb or HUD browser window."""
    t = (title or "").strip().lower()
    return t in {
        "tk",
        "delta",
        "delta orb",
        "delta control",
        "ultron",
        "ultron orb",
        "ultron control",
    } or t.startswith(
        ("delta - ", "delta — ", "delta – ", "ultron - ", "ultron — ", "ultron – ")
    )


def _is_ignored_foreground_title(title: str) -> bool:
    t = (title or "").strip().lower()
    return _is_ultron_ui_title(t) or t in {
        "nvidia geforce overlay",
        "nvidia geforce overlay dt",
        "nvidia overlay",
        "program manager",
        "windows input experience",
    }


def _window(app: str) -> Any:
    """Top-level window for *app* (process or title match), skipping Ultron HUD/Orb."""
    import uiautomation as auto

    global _LAST_HWND
    want = (app or "").lower().strip().removesuffix(".exe")
    if not want or want in {"active", "current", "this"}:
        fg = _user32.GetForegroundWindow()
        if fg:
            buf = ctypes.create_unicode_buffer(160)
            _user32.GetWindowTextW(fg, buf, 160)
            if not _is_ignored_foreground_title(buf.value):
                ctrl = auto.ControlFromHandle(fg)
                if ctrl is not None:
                    return ctrl
        # Fallback to active conversation target window (never type into Ultron HUD!)
        try:
            from ultron.server import task_context

            ctx = task_context.latest_desktop_context()
            ctx_hwnd = int(ctx.get("active_hwnd") or 0)
            if (
                ctx_hwnd
                and _user32.IsWindow(ctx_hwnd)
                and _user32.IsWindowVisible(ctx_hwnd)
            ):
                buf = ctypes.create_unicode_buffer(160)
                _user32.GetWindowTextW(ctx_hwnd, buf, 160)
                if not _is_ultron_ui_title(buf.value):
                    ctrl = auto.ControlFromHandle(ctx_hwnd)
                    if ctrl is not None:
                        return ctrl
            if ctx.get("active_app"):
                resolved = _window(str(ctx["active_app"]))
                if resolved is not None:
                    return resolved
        except Exception:
            pass
        if (
            _LAST_HWND
            and _user32.IsWindow(_LAST_HWND)
            and _user32.IsWindowVisible(_LAST_HWND)
        ):
            buf = ctypes.create_unicode_buffer(160)
            _user32.GetWindowTextW(_LAST_HWND, buf, 160)
            if not _is_ultron_ui_title(buf.value):
                ctrl = auto.ControlFromHandle(_LAST_HWND)
                if ctrl is not None:
                    return ctrl
        try:
            from ultron.server import vision_control

            for winfo in vision_control.list_windows():
                if not _is_ultron_ui_title(winfo.get("title") or ""):
                    _LAST_HWND = int(winfo["hwnd"])
                    return auto.ControlFromHandle(_LAST_HWND)
        except Exception:
            pass
        return auto.ControlFromHandle(fg) if fg else None
    alias = {
        "edge": "msedge",
        "microsoft edge": "msedge",
        "chrome": "chrome",
        "google chrome": "chrome",
        "file explorer": "explorer",
        "explorer": "explorer",
        "settings": "systemsettings",
        "vs code": "code",
        "vscode": "code",
        "calculator": "calculatorapp",
        "calc": "calculatorapp",
        "notepad": "notepad",
        "terminal": "windowsterminal",
    }.get(want, want)
    hwnd = _find_hwnd(want, alias)
    if hwnd:
        _LAST_HWND = hwnd
    return auto.ControlFromHandle(hwnd) if hwnd else None


# Enumerating windows through UI Automation took ~4 s per call here; the plain
# Win32 window list is milliseconds. Matches remembered per app name.
_HWNDS: dict[str, int] = {}


def _find_hwnd(want: str, alias: str) -> int | None:
    cached = _HWNDS.get(want)
    if cached and _user32.IsWindow(cached) and _user32.IsWindowVisible(cached):
        return cached
    fg = _user32.GetForegroundWindow()
    exes: dict[int, str] = {}
    best: list[int] = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(hwnd: int, _lp: int) -> bool:
        n = _user32.GetWindowTextLengthW(hwnd)
        if not n or not _user32.IsWindowVisible(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        _user32.GetWindowTextW(hwnd, buf, n + 1)
        if want != "ultron" and _is_ultron_ui_title(buf.value):
            return True
        pid = w.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in exes:
            try:
                exes[pid.value] = (
                    psutil.Process(pid.value).name().lower().removesuffix(".exe")
                )
            except psutil.Error:
                exes[pid.value] = ""
        exe = exes[pid.value]
        # UWP apps (Calculator, Settings) live in an ApplicationFrameHost window
        # titled with the app's name, so the title match covers them.
        if exe == alias or (alias and alias in exe) or want in buf.value.lower():
            if not best or hwnd == fg:
                best[:] = [hwnd]
        return True

    _user32.EnumWindows(each, 0)
    if best:
        _HWNDS[want] = best[0]
        return best[0]
    return None


_CLICKABLE = {
    "ButtonControl",
    "HyperlinkControl",
    "MenuItemControl",
    "TabItemControl",
    "ListItemControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "TreeItemControl",
    "SplitButtonControl",
    "EditControl",
    "ComboBoxControl",
    "DocumentControl",
}


class _El(NamedTuple):
    name: str
    type: str
    x: int  # screen point to click (centre of the control)
    y: int
    password: bool


# Walking a window's accessibility tree over COM is slow (seconds for big
# apps), so each window is scanned once into plain data and reused for 15 s.
# ponytail: positions can go stale if the window moves within that window of
# time; a name that isn't found triggers one fresh scan.
_CACHE: dict[int, tuple[float, list[_El]]] = {}
_TTL_S = 15


def _snapshot(win: Any, fresh: bool = False) -> list[_El]:
    import uiautomation as auto

    hwnd, now = win.NativeWindowHandle, time.monotonic()
    hit = _CACHE.get(hwnd)
    if hit and not fresh and now - hit[0] < _TTL_S:
        return hit[1]
    els: list[_El] = []
    for ctrl, _depth in auto.WalkControl(win, maxDepth=25):
        try:
            ctype = ctrl.ControlTypeName
            if ctype not in _CLICKABLE:
                continue
            cname = ctrl.Name
            if not cname:
                continue
            r = ctrl.BoundingRectangle
            if r.right <= r.left or r.bottom <= r.top or ctrl.IsOffscreen:
                continue
            kind = ctype.removesuffix("Control")
            els.append(
                _El(
                    cname,
                    kind,
                    (r.left + r.right) // 2,
                    (r.top + r.bottom) // 2,
                    kind == "Edit" and bool(getattr(ctrl, "IsPassword", False)),
                )
            )
        except Exception:
            continue
        if len(els) >= 400:
            break
    _CACHE[hwnd] = (now, els)
    return els


def _elements(win: Any, limit: int = 80) -> list[_El]:
    return _snapshot(win, fresh=True)[:limit]


def _find(win: Any, name: str) -> _El | None:
    want = name.lower().strip()
    if len(want) < 2 or want in {"it", "this", "that", "one", "them"}:
        return None
    wb = re.compile(rf"\b{re.escape(want)}\b")
    for fresh in (False, True):
        exact = word_hit = partial = None
        for el in _snapshot(win, fresh=fresh):
            label = el.name.lower().strip()
            if label == want:
                exact = el
                break
            if word_hit is None and wb.search(label):
                word_hit = el
            elif partial is None and len(want) >= 4 and want in label:
                partial = el
        if exact or word_hit or partial:
            return exact or word_hit or partial
    return None


# -- tools -------------------------------------------------------------------------


def _read_focused_text(focused: Any) -> str | None:
    """Read text from the focused UIA control when ValuePattern or TextPattern is supported."""
    if focused is None:
        return None
    try:
        vp = focused.GetValuePattern()
        if vp is not None:
            return str(vp.Value or "")
    except Exception:
        pass
    try:
        tp = focused.GetTextPattern()
        if tp is not None and tp.DocumentRange is not None:
            return str(tp.DocumentRange.GetText(-1) or "")
    except Exception:
        pass
    return None


def _clipboard_set(text: str) -> None:
    import subprocess

    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Set-Clipboard -Value ([Console]::In.ReadToEnd())",
        ],
        input=text,
        text=True,
        encoding="utf-8",
        timeout=10,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
    )


def _clipboard_get() -> str:
    import subprocess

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


def run(name: str, args: dict[str, Any], said: str) -> Any:
    if not is_control_enabled() and name not in {"desktop_elements", "desktop_window"}:
        return "Computer control is currently turned off in DELTA settings. Enable Computer Control to run mouse/keyboard actions."

    from ultron.server import desktop_bridge

    handled, remote = desktop_bridge.maybe_forward("desktop_control", name, args, said)
    if handled:
        return remote

    _ensure_dpi_aware()
    _CONTROL_STATE.update(controlling=True, last_action=name, at=time.time())
    try:
        return _run_impl(name, args, said)
    finally:
        _CONTROL_STATE.update(controlling=False, last_action=name, at=time.time())


def _run_impl(name: str, args: dict[str, Any], said: str) -> Any:
    import uiautomation as auto

    if name == "desktop_window":
        from ultron.server import vision_control

        act = str(args.get("action", "active")).lower().strip()
        app = str(args.get("app", "") or "").strip()
        if act == "list":
            wins = vision_control.list_windows()
            return {"windows": wins, "count": len(wins)}
        if act == "active":
            return vision_control.active_app_info()
        win_hwnd = (
            _find_hwnd(
                app.lower(),
                {
                    "edge": "msedge",
                    "microsoft edge": "msedge",
                    "chrome": "chrome",
                    "google chrome": "chrome",
                    "vs code": "code",
                    "vscode": "code",
                    "notepad": "notepad",
                    "explorer": "explorer",
                    "file explorer": "explorer",
                }.get(app.lower(), app.lower()),
            )
            if app
            else _user32.GetForegroundWindow()
        )
        if not win_hwnd:
            return f"I couldn't find an open window for {app or 'any active app'}."
        if act in {"focus", "switch"}:
            ok = focus(win_hwnd)
            info = vision_control.active_app_info()
            return (
                f"Switched to {info.get('title') or app}."
                if ok
                else f"Couldn't bring {app} to the front."
            )
        if act == "maximize":
            focus(win_hwnd)
            _user32.ShowWindow(win_hwnd, 3)  # SW_MAXIMIZE
            return f"Maximized {app or 'the active window'}."
        if act == "minimize":
            _user32.ShowWindow(win_hwnd, 6)  # SW_MINIMIZE
            return f"Minimized {app or 'the active window'}."
        if act == "restore":
            _user32.ShowWindow(win_hwnd, 9)  # SW_RESTORE
            focus(win_hwnd)
            return f"Restored {app or 'the active window'}."
        return f"Unknown window action {act}."

    if name == "desktop_clipboard":
        act = str(args.get("action", "get")).lower().strip()
        if act == "get":
            from ultron.server.ultron_safety import looks_secret

            txt = _clipboard_get()[:4000]
            if looks_secret(txt):
                return "The clipboard appears to hold a secret/password, so I won't expose it."
            return txt or "(clipboard is empty)"
        if act == "set":
            txt = str(args.get("text", ""))[:4000]
            _clipboard_set(txt)
            return f"Copied {len(txt)} characters to clipboard."
        if act == "select_all_copy":
            press("ctrl+a")
            time.sleep(0.05)
            press("ctrl+c")
            time.sleep(0.05)
            return "Selected all and copied to clipboard."
        if act == "paste":
            press("ctrl+v")
            return "Pasted from clipboard."
        return f"Unknown clipboard action {act}."

    if name == "desktop_calc":
        from ultron.server import pc_control

        raw_expr = str(args.get("expression", "") or "").strip()
        expr = raw_expr.lower()
        for word, sym in (
            ("multiplied by", "*"),
            ("multiply by", "*"),
            ("times", "*"),
            ("divided by", "/"),
            ("over", "/"),
            ("plus", "+"),
            ("add", "+"),
            ("minus", "-"),
            ("subtract", "-"),
        ):
            expr = re.sub(rf"\b{re.escape(word)}\b", sym, expr)
        expr = re.sub(r"\bx\b", "*", expr)
        expr = re.sub(r"[^0-9+\-*/().%]", "", expr)
        if not expr or not any(ch.isdigit() for ch in expr):
            return f"I couldn't parse a math expression from '{raw_expr}'."

        with auto.UIAutomationInitializerInThread():
            win = _window("Calculator")
            if win is None:
                pc_control.run("open_app", {"name": "Calculator"}, "open Calculator")
                win = _window("Calculator")
            if win is None:
                return "Could not open Windows Calculator to compute that."

            focus(win.NativeWindowHandle)
            time.sleep(0.15)
            # Clear previous state, type expression via Calculator UIA buttons first
            # (works even if Windows blocks foreground lock) or real keys fallback.
            _calc_btn = {
                "0": "Zero",
                "1": "One",
                "2": "Two",
                "3": "Three",
                "4": "Four",
                "5": "Five",
                "6": "Six",
                "7": "Seven",
                "8": "Eight",
                "9": "Nine",
                "+": "Plus",
                "-": "Minus",
                "*": "Multiply by",
                "/": "Divide by",
                ".": "Decimal separator",
                "(": "Open parenthesis",
                ")": "Close parenthesis",
                "%": "Percent",
            }
            els = {e.name.lower(): e for e in _snapshot(win, fresh=True)}
            clr = els.get("clear") or els.get("clear entry")
            if clr is not None and "Multiply by".lower() in els:
                click_at(clr.x, clr.y)
                time.sleep(0.05)
                for ch in expr:
                    bname = (_calc_btn.get(ch) or "").lower()
                    btn = els.get(bname)
                    if btn is not None:
                        click_at(btn.x, btn.y)
                        time.sleep(0.03)
                eq = els.get("equals")
                if eq is not None:
                    click_at(eq.x, eq.y)
                else:
                    press("enter")
            else:
                press("escape")
                time.sleep(0.05)
                type_text(expr + "=")

            time.sleep(0.25)
            res_text = ""
            for c, _d in auto.WalkControl(win, maxDepth=8):
                if getattr(c, "AutomationId", "") == "CalculatorResults":
                    res_text = str(c.Name or "").strip()
                    break
            cleaned = re.sub(r"^Display is\s*", "", res_text, flags=re.I).strip()
            if cleaned:
                return f"Calculator is open and shows {raw_expr} = {cleaned}."
            return f"Sent '{expr}' to Calculator, though I couldn't read back its result display."

    if name == "desktop_mouse":
        act = str(args.get("action", "click")).lower().strip()
        target = str(args.get("target", "") or "").strip()[:100]
        app = str(args.get("app", "") or "").strip()
        if target and _RISKY.search(target):
            return {
                "confirm": f"I'm about to {act} on “{target}”. Say yes to confirm, or cancel.",
                "action": "mouse",
                "args": dict(args),
            }
        with auto.UIAutomationInitializerInThread():
            if act == "scroll":
                if app:
                    wobj = _window(app)
                    if wobj is not None:
                        focus(wobj.NativeWindowHandle)
                scroll_mouse(
                    str(args.get("direction", "down")), int(args.get("amount") or 3)
                )
                return f"Scrolled {args.get('direction', 'down')}."
            if act == "drag":
                x1, y1 = args.get("x"), args.get("y")
                x2, y2 = args.get("end_x"), args.get("end_y")
                if None in (x1, y1, x2, y2):
                    return "Drag needs x, y, end_x, and end_y coordinates."
                drag_between(int(x1), int(y1), int(x2), int(y2))
                return f"Dragged from ({x1}, {y1}) to ({x2}, {y2})."

            tx, ty = args.get("x"), args.get("y")
            if target:
                wobj = _window(app)
                ctrl = _find(wobj, target) if wobj is not None else None
                if ctrl is not None:
                    focus(wobj.NativeWindowHandle)
                    tx, ty = ctrl.x, ctrl.y
                else:
                    from ultron.server import vision_control

                    hit = vision_control.find_on_screen(target, mode="active_window")
                    if hit.get("found"):
                        tx, ty = hit["x"], hit["y"]
                    else:
                        return f"I couldn't find “{target}” via UI Automation or OCR."
            if tx is None or ty is None:
                return "Specify a target control name or x/y coordinates."
            if act == "move":
                move_to(int(tx), int(ty))
                return f"Moved mouse to ({tx}, {ty})."
            click_at(
                int(tx),
                int(ty),
                double=(act == "double_click"),
                right=(act == "right_click"),
            )
            return f"Performed {act} at {target or f'({tx}, {ty})'}."

    with auto.UIAutomationInitializerInThread():
        app = str(args.get("app", "") or "")
        if name == "desktop_keys":
            combo = str(args.get("keys", "")).strip().lower().replace(" ", "")
            if combo in _RISKY_KEYS:
                return {
                    "confirm": f"I'm about to press {combo} in {app or 'the active window'}. That can close or delete "
                    "things. Say yes to press it, or cancel.",
                    "action": "keys",
                    "args": {"keys": combo, "app": app},
                }
            return execute("keys", {"keys": combo, "app": app})

        win = _window(app)
        if win is None:
            return f"I can't see a window for {app}. Is it open?"

        if name == "desktop_elements":
            items = [{"name": e.name[:60], "type": e.type} for e in _elements(win)]
            return {
                "page": {"window": win.Name, "elements": items}
            }  # untrusted, like a web page

        if name == "desktop_click":
            target = str(args.get("name", "") or "").strip()[:100]
            ord_idx = args.get("index")
            el_type = str(args.get("element_type", "") or "").strip()
            win_label = "the window"
            try:
                win_label = win.Name or win_label
            except Exception:
                pass
            if ord_idx is not None:
                try:
                    idx_n = int(ord_idx)
                except (TypeError, ValueError):
                    idx_n = 0
                from ultron.server import vision_control

                obs = vision_control.observe_screen_elements(
                    app=app,
                    element_type=el_type or ("Button" if not target else ""),
                    query=target,
                    mode="active_window",
                    limit=60,
                )
                els = obs.get("elements") or []
                if idx_n < 1 or idx_n > len(els):
                    return (
                        f"I only found {len(els)} matching {el_type or 'element'}(s) in {win_label}; "
                        f"couldn't pick #{idx_n or ord_idx}."
                    )
                chosen = els[idx_n - 1]
                label = chosen.get("name") or f"{el_type or 'element'} #{idx_n}"
                payload = {
                    "name": label,
                    "app": app,
                    "double": bool(args.get("double")),
                    "right": bool(args.get("right")),
                    "x": chosen["x"],
                    "y": chosen["y"],
                }
                if _RISKY.search(label):
                    return {
                        "confirm": f"I'm about to click “{label}” (#{idx_n}) in {win_label}. Say yes to click it, or cancel.",
                        "action": "click",
                        "args": payload,
                    }
                return execute("click", payload)

            ctrl = _find(win, target) if target else None
            ocr_coords = None
            if ctrl is None and target:
                from ultron.server import vision_control

                hit = vision_control.find_on_screen(target, mode="active_window")
                if hit.get("found"):
                    ocr_coords = (hit["x"], hit["y"], hit.get("name", target))
            if ctrl is None and ocr_coords is None:
                return f"I couldn't find “{target}” in {win_label}. Try observe_screen or desktop_elements to see what's there."
            label = ctrl.name if ctrl is not None else ocr_coords[2]
            payload = {
                "name": target,
                "app": app,
                "double": bool(args.get("double")),
                "right": bool(args.get("right")),
            }
            if ocr_coords is not None:
                payload["x"] = ocr_coords[0]
                payload["y"] = ocr_coords[1]
            if _RISKY.search(label or target):
                return {
                    "confirm": f"I'm about to click “{label}” in {win_label}. That may delete, send, buy, install "
                    "or change something. Say yes to click it, or cancel.",
                    "action": "click",
                    "args": payload,
                }
            return execute("click", payload)

        if name == "desktop_type":
            text, field = (
                str(args.get("text", ""))[:2000],
                str(args.get("field", "") or "").strip(),
            )
            if re.search(r"pass(word|code)|\bpin\b|otp|cvv|card number", field, re.I):
                return "I don't type passwords, PINs, codes or card numbers. Please type that yourself."
            if field:
                ctrl = _find(win, field)
                if ctrl is None and field.lower() in {
                    "text area",
                    "textarea",
                    "text box",
                    "textbox",
                    "editor",
                    "document",
                    "main area",
                    "body",
                    "note",
                    "page",
                    "canvas",
                    "input",
                }:
                    ctrl = _find(win, "Text editor") or next(
                        (
                            e
                            for e in _snapshot(win, fresh=True)
                            if e.type in ("Document", "Edit")
                        ),
                        None,
                    )
                if ctrl is None:
                    return f"I couldn't find a field called {field} in {win.Name}."
                if ctrl.password:
                    return "That's a password field, so I won't type into it. Please type it yourself."
                focus(win.NativeWindowHandle)
                click_at(ctrl.x, ctrl.y)
            can_focus = True if field else focus(win.NativeWindowHandle)
            if not can_focus:
                # Fallback to direct UIA/Win32 edit control messaging when foreground lock blocks focus.
                target_ctrl = None
                for c, _depth in auto.WalkControl(win, maxDepth=10):
                    if c.ControlTypeName in ("EditControl", "DocumentControl"):
                        if field and field.lower() not in (c.Name or "").lower():
                            continue
                        if getattr(c, "IsPassword", False):
                            return "The target field is a password field, so I won't type into it."
                        target_ctrl = c
                        break
                if target_ctrl is None:
                    return f"Windows wouldn't let me focus {win.Name}."
                edit_hwnd = target_ctrl.NativeWindowHandle or 0
                if args.get("clear_first"):
                    try:
                        vp = target_ctrl.GetValuePattern()
                        if vp is not None:
                            vp.SetValue("")
                    except Exception:
                        pass
                if edit_hwnd:
                    for ch in text:
                        code = 0x0D if ch == "\n" else ord(ch)
                        _user32.SendMessageW(edit_hwnd, 0x0102, code, 0)  # WM_CHAR
                    if args.get("press_enter"):
                        _user32.SendMessageW(edit_hwnd, 0x0102, 0x0D, 0)
                time.sleep(0.08)
                content_after = _read_focused_text(target_ctrl)
                if content_after is None or (
                    text and text.splitlines()[0] not in content_after
                ):
                    try:
                        vp = target_ctrl.GetValuePattern()
                        if vp is not None:
                            existing = (
                                "" if args.get("clear_first") else (str(vp.Value or ""))
                            )
                            vp.SetValue(existing + text)
                            time.sleep(0.05)
                            content_after = _read_focused_text(target_ctrl)
                    except Exception:
                        pass
                if (
                    content_after is not None
                    and text
                    and text.splitlines()[0] in content_after
                ):
                    return f"Typed and verified text inside {field or win.Name}."
                return f"Windows wouldn't let me focus {win.Name}."
            focused = auto.GetFocusedControl()
            if focused is not None and getattr(focused, "IsPassword", False):
                return "The focused field is a password field, so I won't type into it."
            if args.get("clear_first"):
                press("ctrl+a")
                time.sleep(0.03)
                press("backspace")
                time.sleep(0.03)
            type_text(text)
            if args.get("press_enter"):
                press("enter")
            time.sleep(0.08)
            content_after = _read_focused_text(focused)
            if (
                content_after is not None
                and text
                and text.splitlines()[0] in content_after
            ):
                return f"Typed and verified text inside {field or win.Name}."
            return f"Typed into {field or win.Name}."

    return f"Unknown desktop tool {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    if not is_control_enabled():
        return "Computer control is turned off."
    from ultron.server import desktop_bridge

    handled, remote = desktop_bridge.maybe_forward(
        "desktop_control", action, args, op="execute"
    )
    if handled:
        return str(remote)
    _ensure_dpi_aware()
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        win = _window(args.get("app", ""))
        if action == "keys":
            if win is not None and not focus(win.NativeWindowHandle):
                return f"Windows wouldn't let me focus {win.Name}."
            press(args["keys"])
            return f"Pressed {args['keys']}" + (
                f" in {win.Name}." if win is not None else "."
            )
        if action == "click":
            if win is None:
                return "That window is gone."
            win_label = "the window"
            try:
                win_label = win.Name or win_label
            except Exception:
                pass
            if args.get("x") is not None and args.get("y") is not None:
                focus(win.NativeWindowHandle)
                click_at(
                    int(args["x"]),
                    int(args["y"]),
                    double=args.get("double", False),
                    right=args.get("right", False),
                )
                return f"Clicked “{args.get('name', 'target')}” in {win_label}."
            ctrl = _find(win, args["name"])
            if ctrl is None:
                return f"“{args['name']}” is no longer there."
            focus(win.NativeWindowHandle)
            click_at(
                ctrl.x,
                ctrl.y,
                double=args.get("double", False),
                right=args.get("right", False),
            )
            return f"Clicked “{ctrl.name}” in {win_label}."
        if action == "mouse":
            return _run_impl(
                "desktop_mouse", {**args, "target": args.get("target", "")}, ""
            )
    return f"Unknown desktop action {action}"


if __name__ == "__main__":  # read-only self-check: what's in the active window?
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        win = _window("")
        print("active window:", win.Name if win else None)
        print([e.name for e in _elements(win, 15)] if win else [])
        print(
            "press parse:",
            [k for k in ("f12", "ctrl+shift+i", "alt+f4")],
            "risky alt+f4:",
            "alt+f4" in _RISKY_KEYS,
        )
