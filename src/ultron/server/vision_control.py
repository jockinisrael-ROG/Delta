"""Ultron local screen understanding pipeline: capture, WinRT OCR, UIA, and CLIP vision.

Combines three fast local layers on Windows without uploading screenshots to
external cloud services unless explicitly authorized:
1. Window/Monitor capture (`active_window`, `active_monitor`, `all_monitors`)
2. Local Windows WinRT OCR (`Windows.Media.Ocr.OcrEngine`) + bounding boxes
3. Windows UI Automation accessibility tree (controls, inputs, dialogs, errors)
4. Local multimodal inference (`qwen3.5:2b` CLIP projector) over Ollama `/api/chat`
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as w
import io
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

LOCAL_URL = (
    os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
    .replace("://localhost", "://127.0.0.1")
    .rstrip("/")
)
VISION_MODEL = os.environ.get("ULTRON_VISION_MODEL", "qwen3.5:2b")

_VISION_LOCK = threading.Lock()
_VISION_ENABLED = os.environ.get(
    "ULTRON_DISABLE_SCREEN_VISION", ""
).strip().lower() not in (
    "1",
    "true",
    "yes",
    "on",
)
_CAPTURE_STATE = {"capturing": False, "last_mode": "", "at": 0.0}
_ERROR_LINE_RE = re.compile(
    r"\b(error|exception|traceback|failed|failure|fatal|denied|refused|crash|timeout|not found|invalid|warning)\b",
    re.I,
)

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_windows",
            "description": "List all open visible application windows on the PC, showing which window is active.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_on_screen",
            "description": "Find a button, field, link, or visible text/error label on screen using UI Automation and OCR.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "Button, label, or text to locate",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["active_window", "active_monitor", "all_monitors"],
                    },
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "observe_screen",
            "description": (
                "Observe the active window or screen combining UI Automation controls and WinRT OCR text "
                "into indexed grounded elements (type, text, accessibility name, bbox, confidence)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {
                        "type": "string",
                        "description": "Optional target app name; empty = foreground window",
                    },
                    "element_type": {
                        "type": "string",
                        "description": "Optional filter: button, link, edit, tab, menu",
                    },
                    "query": {
                        "type": "string",
                        "description": "Optional text/label filter",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["active_window", "active_monitor", "all_monitors"],
                    },
                },
            },
        },
    },
]
NAMES = {t["function"]["name"] for t in TOOLS}


def is_vision_enabled() -> bool:
    """Return True if on-demand screen vision is currently enabled."""
    if os.environ.get("ULTRON_DISABLE_SCREEN_VISION", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return False
    return _VISION_ENABLED


def set_vision_enabled(enabled: bool) -> bool:
    """Toggle runtime screen-vision permission."""
    global _VISION_ENABLED
    _VISION_ENABLED = bool(enabled)
    return _VISION_ENABLED


def capture_status() -> dict[str, Any]:
    """Return whether screen capture is currently active (for visible orb indication)."""
    return dict(_CAPTURE_STATE)


def _vision_options() -> dict[str, Any]:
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


def _keep_alive() -> Any:
    raw = os.environ.get("ULTRON_VISION_KEEP", "-1").strip()
    return int(raw) if raw.lstrip("-").isdigit() else raw


def _monitor_bbox_for_hwnd(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return (left, top, right, bottom) for the monitor containing *hwnd*."""
    user32 = ctypes.windll.user32

    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", w.DWORD),
            ("rcMonitor", w.RECT),
            ("rcWork", w.RECT),
            ("dwFlags", w.DWORD),
        ]

    hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    if not hmon:
        return None
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return None
    r = mi.rcMonitor
    if r.right <= r.left or r.bottom <= r.top:
        return None
    return (r.left, r.top, r.right, r.bottom)


def _window_bbox(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return pixel bounds for *hwnd*, preferring DWM extended frame bounds."""
    rect = w.RECT()
    try:
        dwmapi = ctypes.windll.dwmapi
        hr = dwmapi.DwmGetWindowAttribute(
            hwnd,
            9,
            ctypes.byref(rect),
            ctypes.sizeof(rect),  # DWMWA_EXTENDED_FRAME_BOUNDS
        )
        if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        pass
    if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        if rect.right > rect.left and rect.bottom > rect.top:
            return (rect.left, rect.top, rect.right, rect.bottom)
    return None


def capture_screen(mode: str = "active_monitor") -> tuple[Any, dict[str, Any]]:
    """Capture ``active_monitor``, ``active_window``, or ``all_monitors`` via PIL ImageGrab.

    Returns ``(PIL.Image, metadata)``. Caller should check ``is_vision_enabled()`` first.
    """
    from PIL import ImageGrab

    mode = (mode or "active_monitor").strip().lower()
    if mode not in {"active_monitor", "active_window", "all_monitors"}:
        mode = "active_monitor"

    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    bbox: tuple[int, int, int, int] | None = None
    all_screens = mode == "all_monitors"
    if mode == "active_window" and hwnd:
        bbox = _window_bbox(hwnd)
    elif mode == "active_monitor" and hwnd:
        bbox = _monitor_bbox_for_hwnd(hwnd)

    _CAPTURE_STATE.update(capturing=True, last_mode=mode, at=time.time())
    try:
        try:
            img = ImageGrab.grab(bbox=bbox, all_screens=all_screens)
        except Exception:
            if bbox is not None or all_screens:
                img = ImageGrab.grab()
            else:
                raise
    finally:
        _CAPTURE_STATE.update(capturing=False, last_mode=mode, at=time.time())

    ox, oy = (bbox[0], bbox[1]) if bbox else (0, 0)
    if all_screens:
        ox = user32.GetSystemMetrics(76)
        oy = user32.GetSystemMetrics(77)
    meta = {
        "mode": mode,
        "origin_x": ox,
        "origin_y": oy,
        "width": img.size[0],
        "height": img.size[1],
        "hwnd": hwnd,
    }
    return img, meta


_OCR_PS_SCRIPT = r"""
param([string]$Path)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($op, $type) {
    $m = $asTask.MakeGenericMethod($type)
    $t = $m.Invoke($null, @($op))
    $t.Wait()
    return $t.Result
}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Path)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
$res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
$stream.Dispose()
$lines = @()
foreach ($ln in $res.Lines) {
    $x0 = 999999; $y0 = 999999; $x1 = 0; $y1 = 0
    foreach ($wd in $ln.Words) {
        $r = $wd.BoundingRect
        if ($r.X -lt $x0) { $x0 = [double]$r.X }
        if ($r.Y -lt $y0) { $y0 = [double]$r.Y }
        if (($r.X + $r.Width) -gt $x1) { $x1 = [double]($r.X + $r.Width) }
        if (($r.Y + $r.Height) -gt $y1) { $y1 = [double]($r.Y + $r.Height) }
    }
    if ($x1 -gt $x0 -and $y1 -gt $y0) {
        $lines += @{ text = $ln.Text; x = [int]$x0; y = [int]$y0; w = [int]($x1 - $x0); h = [int]($y1 - $y0) }
    }
}
@{ text = $res.Text; lines = $lines } | ConvertTo-Json -Compress -Depth 4
"""


def extract_ocr(image: Any, *, origin_x: int = 0, origin_y: int = 0) -> dict[str, Any]:
    """Run offline Windows WinRT OCR on a PIL image and return text + screen-relative boxes."""
    if os.name != "nt":
        return {"text": "", "lines": []}
    try:
        with tempfile.TemporaryDirectory(prefix="ultron_ocr_") as td:
            img_path = Path(td) / "frame.png"
            ps_path = Path(td) / "ocr.ps1"
            image.convert("RGB").save(img_path, "PNG")
            ps_path.write_text(_OCR_PS_SCRIPT, encoding="utf-8")
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ps_path),
                    str(img_path),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=12,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {"text": "", "lines": []}
        data = json.loads(proc.stdout.strip())
        lines = []
        raw_lines = data.get("lines") or []
        if isinstance(raw_lines, dict):
            raw_lines = [raw_lines]
        for ln in raw_lines:
            lines.append(
                {
                    "text": str(ln.get("text", "")),
                    "x": int(ln.get("x", 0)) + origin_x,
                    "y": int(ln.get("y", 0)) + origin_y,
                    "w": int(ln.get("w", 0)),
                    "h": int(ln.get("h", 0)),
                }
            )
        return {"text": str(data.get("text", "")).strip(), "lines": lines}
    except Exception as exc:
        logger.debug("WinRT OCR unavailable: %s", exc)
        return {"text": "", "lines": []}


def list_windows() -> list[dict[str, Any]]:
    """Return visible top-level application windows on the current desktop."""
    import psutil

    user32 = ctypes.windll.user32
    fg = user32.GetForegroundWindow()
    out: list[dict[str, Any]] = []
    exes: dict[int, str] = {}

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(hwnd: int, _lp: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value.strip()
        if (
            not title
            or title in {"Program Manager", "Windows Input Experience"}
            or "nvidia geforce overlay" in title.lower()
        ):
            return True
        pid = w.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in exes:
            try:
                exes[pid.value] = psutil.Process(pid.value).name().removesuffix(".exe")
            except psutil.Error:
                exes[pid.value] = ""
        exe = exes[pid.value]
        if exe.lower() in {"textinputhost", "searchhost", "shellexperiencehost"}:
            return True
        state = (
            "minimized"
            if user32.IsIconic(hwnd)
            else "maximized"
            if user32.IsZoomed(hwnd)
            else "normal"
        )
        out.append(
            {
                "hwnd": int(hwnd),
                "app": exe,
                "title": title[:120],
                "active": hwnd == fg,
                "state": state,
            }
        )
        return True

    user32.EnumWindows(each, 0)
    return out


def active_app_info() -> dict[str, Any]:
    """Return friendly name + window title of the foreground application."""
    import psutil

    from ultron.server.app_tracker import _NAMES

    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return {"app": "", "title": "", "hwnd": 0}
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    if n > 0:
        user32.GetWindowTextW(hwnd, buf, n + 1)
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    exe = ""
    try:
        exe = psutil.Process(pid.value).name().removesuffix(".exe")
    except psutil.Error:
        pass
    friendly = _NAMES.get(exe.lower(), exe.replace("_", " ").title() if exe else "")
    title_val = buf.value[:120]
    if (
        "nvidia geforce overlay" in title_val.lower()
        or "nvidia overlay" in title_val.lower()
    ):
        real = next((w for w in list_windows() if w.get("state") != "minimized"), None)
        if real:
            return {
                "app": real.get("app", ""),
                "exe": real.get("app", ""),
                "title": real.get("title", ""),
                "hwnd": real["hwnd"],
            }
    return {"app": friendly, "exe": exe, "title": title_val, "hwnd": int(hwnd)}


def _uia_summary(limit: int = 40, app: str = "") -> dict[str, Any]:
    """Collect active or named window buttons/inputs/dialogs/errors using UIA when available."""
    try:
        from ultron.server.ultron_brain import desktop_control_enabled

        if not desktop_control_enabled():
            return {}
        from ultron.server import desktop_control

        if not desktop_control.is_control_enabled():
            return {}
        import uiautomation as auto

        with auto.UIAutomationInitializerInThread():
            win = desktop_control._window(app)
            if win is None:
                return {}
            els = desktop_control._elements(win, limit=limit)
            controls = [
                {"name": e.name[:80], "type": e.type, "x": e.x, "y": e.y} for e in els
            ]
            return {"window": (win.Name or "")[:120], "controls": controls}
    except Exception as exc:
        logger.debug("UIA summary skipped: %s", exc)
        return {}


def observe_screen_elements(
    *,
    app: str = "",
    element_type: str = "",
    query: str = "",
    mode: str = "active_window",
    limit: int = 50,
) -> dict[str, Any]:
    """Combine UIA controls and WinRT OCR boxes into indexed grounded screen elements."""
    from ultron.server import desktop_bridge

    handled, remote = desktop_bridge.maybe_forward(
        "vision_control",
        "observe_screen",
        {
            "app": app,
            "element_type": element_type,
            "query": query,
            "mode": mode,
            "limit": limit,
        },
        "",
    )
    if handled and isinstance(remote, dict):
        return remote

    uia = _uia_summary(limit=80, app=app)
    want_type = (element_type or "").strip().lower()
    want_query = (query or "").strip().lower()
    type_aliases = {
        "button": {"button", "splitbutton", "menuitem", "tabitem"},
        "link": {"hyperlink"},
        "input": {"edit", "combobox", "document"},
        "edit": {"edit", "combobox"},
    }
    accepted_types = type_aliases.get(want_type, {want_type} if want_type else None)

    merged: list[dict[str, Any]] = []
    for c in uia.get("controls", []):
        ctype = str(c.get("type") or "Control")
        if accepted_types and ctype.lower() not in accepted_types:
            continue
        cname = str(c.get("name") or "").strip()
        clow = cname.lower()
        if "skip" not in want_query and (
            clow
            in {
                "skip to main content",
                "skip navigation",
                "accessibility help",
                "accessibility feedback",
                "accessibility links",
            }
            or clow.startswith("skip to ")
        ):
            continue
        if want_query and want_query not in clow:
            continue
        merged.append(
            {
                "type": ctype,
                "name": cname,
                "text": cname,
                "x": int(c["x"]),
                "y": int(c["y"]),
                "bbox": [int(c["x"]) - 20, int(c["y"]) - 12, 40, 24],
                "source": "uia",
                "confidence": 0.95,
            }
        )

    ocr_text = ""
    if is_vision_enabled() and (not accepted_types or len(merged) < 3):
        try:
            img, meta = capture_screen(mode=mode)
            ocr = extract_ocr(img, origin_x=meta["origin_x"], origin_y=meta["origin_y"])
            ocr_text = ocr.get("text", "")
            for ln in ocr.get("lines", []):
                txt = str(ln.get("text") or "").strip()
                if not txt:
                    continue
                if want_query and want_query not in txt.lower():
                    continue
                cx = int(ln["x"]) + int(ln["w"]) // 2
                cy = int(ln["y"]) + int(ln["h"]) // 2
                if any(abs(m["x"] - cx) < 28 and abs(m["y"] - cy) < 18 for m in merged):
                    continue
                merged.append(
                    {
                        "type": want_type.title() if want_type else "Text",
                        "name": txt[:80],
                        "text": txt[:80],
                        "x": cx,
                        "y": cy,
                        "bbox": [
                            int(ln["x"]),
                            int(ln["y"]),
                            int(ln["w"]),
                            int(ln["h"]),
                        ],
                        "source": "ocr",
                        "confidence": 0.78,
                    }
                )
        except Exception as exc:
            logger.debug("OCR element merge skipped: %s", exc)

    indexed: list[dict[str, Any]] = []
    for idx, item in enumerate(merged[: max(1, limit)], 1):
        indexed.append({"index": idx, "uid": f"el_{idx}", **item})

    return {
        "window": uia.get("window") or (active_app_info().get("title") or ""),
        "count": len(indexed),
        "elements": indexed,
        "ocr_preview": ocr_text[:400],
    }


def describe_image_file(
    image_path: str | Path,
    question: str = "Describe and extract key information from this image.",
) -> str:
    """Analyze a local image/diagram screenshot with local CLIP vision + WinRT OCR."""
    from PIL import Image

    p = Path(image_path)
    if not p.is_file():
        return f"Image file not found: {p}"
    with Image.open(p) as im:
        img = im.convert("RGB")
    ocr = extract_ocr(img)
    try:
        return _vision_model_describe(
            img, question, ocr.get("text", ""), {"window": p.name, "controls": []}
        )
    except Exception as exc:
        logger.warning("Image file vision failed: %s", exc)
        return ocr.get("text", "") or f"Could not analyze image {p.name}: {exc}"


def find_on_screen(target: str, mode: str = "active_window") -> dict[str, Any]:
    """Locate a UI button/input/text visually via UIA first and WinRT OCR fallback."""
    want = (target or "").strip().lower()
    if not want:
        return {"found": False, "error": "No target given"}

    uia = _uia_summary(limit=80)
    for c in uia.get("controls", []):
        if want in c["name"].lower():
            return {"found": True, "source": "uia", **c}

    if not is_vision_enabled():
        return {
            "found": False,
            "source": "uia",
            "error": "Screen vision is turned off.",
        }

    img, meta = capture_screen(mode=mode)
    ocr = extract_ocr(img, origin_x=meta["origin_x"], origin_y=meta["origin_y"])
    for ln in ocr.get("lines", []):
        if want in ln["text"].lower():
            return {
                "found": True,
                "source": "ocr",
                "name": ln["text"],
                "type": "Text",
                "x": ln["x"] + ln["w"] // 2,
                "y": ln["y"] + ln["h"] // 2,
                "bbox": ln,
            }
    return {
        "found": False,
        "window": uia.get("window", ""),
        "ocr_preview": ocr.get("text", "")[:400],
    }


def _vision_model_describe(
    img: Any, question: str, ocr_text: str, uia_info: dict[str, Any]
) -> str:
    """Run local multimodal vision model on the captured frame plus crisp OCR/UIA hints."""
    copy_img = img.copy()
    copy_img.thumbnail((1280, 1280))
    buf = io.BytesIO()
    copy_img.convert("RGB").save(buf, "JPEG", quality=85)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    hints = []
    if uia_info.get("window"):
        hints.append(f"Active window: {uia_info['window']}")
    if uia_info.get("controls"):
        ctrl_names = [f"{c['type']}: {c['name']}" for c in uia_info["controls"][:18]]
        hints.append("Visible UI controls: " + ", ".join(ctrl_names))
    if ocr_text:
        hints.append("Visible OCR text snippet:\n" + ocr_text[:1200])
    hint_block = ("\n\nContext from OS:\n" + "\n".join(hints)) if hints else ""

    prompt = (
        (question or "Describe what is visible on the screen concisely.")
        + " Answer directly in plain spoken English using what you see in the screenshot"
        + " and the OS context below. Do not invent unseen text."
        + hint_block
    )

    r = httpx.post(
        f"{LOCAL_URL}/api/chat",
        timeout=120,
        json={
            "model": VISION_MODEL,
            "stream": False,
            "think": False,
            "keep_alive": _keep_alive(),
            "options": _vision_options(),
            "messages": [{"role": "user", "content": prompt, "images": [b64]}],
        },
    )
    r.raise_for_status()
    return (r.json().get("message", {}).get("content") or "").strip()


def analyze_screen(question: str, mode: str = "active_monitor") -> str:
    """Understand the active screen/window via capture + UIA + WinRT OCR + local CLIP vision."""
    from ultron.server import desktop_bridge

    handled, remote = desktop_bridge.maybe_forward(
        "vision_control",
        "analyze_screen",
        {"question": question, "mode": mode},
        question,
        op="analyze_screen",
    )
    if handled:
        return str(remote)

    q = (question or "What is on my screen?").strip()
    if re.search(
        r"\bwhat('?s| is) open\b|\bopen (apps|windows)\b|\blist windows\b", q, re.I
    ):
        wins = list_windows()
        if not wins:
            return "I don't see any open application windows right now."
        active = next((w["title"] for w in wins if w["active"]), "")
        names = list(dict.fromkeys(w["app"] or w["title"] for w in wins[:10]))
        head = f"Active window is {active}. " if active else ""
        return f"{head}Open apps and windows: {', '.join(names)}."

    if not is_vision_enabled():
        return "Screen vision is currently turned off in Ultron settings. Enable Screen Vision to let me look at your screen."

    with _VISION_LOCK:
        # Pick tighter window capture automatically for window/error/button questions
        if mode == "all_monitors" or re.search(
            r"\b(all monitors|all screens|both screens|every screen)\b", q, re.I
        ):
            cap_mode = "all_monitors"
        elif re.search(
            r"\b(this window|this error|this dialog|explain this|button)\b", q, re.I
        ):
            cap_mode = "active_window"
        else:
            cap_mode = mode

        try:
            img, meta = capture_screen(cap_mode)
        except Exception as exc:
            logger.warning("Screen capture failed (%s): %s", cap_mode, exc)
            info = active_app_info()
            return f"I couldn't capture the display right now ({exc}). " + (
                f"Active window reported by Windows: {info['title'] or info['app']}."
                if info.get("title") or info.get("app")
                else ""
            )

        uia_info = _uia_summary(limit=35)
        ocr_res = extract_ocr(img, origin_x=meta["origin_x"], origin_y=meta["origin_y"])
        ocr_text = ocr_res.get("text", "")

        # Fast path for crisp error-reading queries when OCR already captured exact lines
        if (
            re.search(r"\b(read|what('?s| is)|explain) (this |the )?error\b", q, re.I)
            and ocr_text
        ):
            err_lines = [
                ln for ln in ocr_text.splitlines() if _ERROR_LINE_RE.search(ln)
            ]
            if err_lines and not re.search(r"\bexplain\b", q, re.I):
                return "Visible error on screen: " + " | ".join(err_lines[:4])

        try:
            answer = _vision_model_describe(img, q, ocr_text, uia_info)
            if answer:
                return answer
        except Exception as exc:
            logger.warning("Local vision model failed: %s", exc)

        # Deterministic offline fallback using UIA + WinRT OCR if Ollama vision fails
        parts = []
        if uia_info.get("window"):
            parts.append(f"Window: {uia_info['window']}.")
        if ocr_text:
            parts.append("Text on screen: " + " ".join(ocr_text.splitlines()[:8])[:400])
        if uia_info.get("controls"):
            parts.append(
                "Controls: " + ", ".join(c["name"] for c in uia_info["controls"][:10])
            )
        return " ".join(parts) or "I captured the screen but couldn't extract details."


def run(name: str, args: dict[str, Any], said: str) -> Any:
    """Dispatch vision_control tools."""
    from ultron.server import desktop_bridge

    handled, remote = desktop_bridge.maybe_forward("vision_control", name, args, said)
    if handled:
        return remote
    if name == "list_windows":
        return {"windows": list_windows(), "active": active_app_info()}
    if name == "find_on_screen":
        return find_on_screen(
            str(args.get("target", "")), mode=str(args.get("mode", "active_window"))
        )
    if name == "observe_screen":
        return observe_screen_elements(
            app=str(args.get("app", "") or ""),
            element_type=str(args.get("element_type", "") or ""),
            query=str(args.get("query", "") or ""),
            mode=str(args.get("mode", "active_window")),
        )
    return f"Unknown vision tool {name}"
