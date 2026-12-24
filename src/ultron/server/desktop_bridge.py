"""Loopback bridge linking Ultron's backend to the user's interactive Windows session.

If the backend happens to run from an isolated desktop/session (for example a
service, background runner, or sandboxed tool desktop) while ``ultron_desktop``
is running inside the user's real ``WinSta0\\Default`` interactive desktop,
UI/app/vision actions forward over authenticated localhost to this bridge so
windows actually open visibly on the user's monitor.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import hmac
import http.server
import json
import logging
import os
import secrets
import threading
import time
from typing import Any

import httpx

from ultron.core.paths import get_config_dir

logger = logging.getLogger(__name__)

_BRIDGE_FILE = get_config_dir() / "desktop-bridge.json"
_IN_BRIDGE = threading.local()
_SERVER_LOCK = threading.Lock()
_HTTPD: http.server.ThreadingHTTPServer | None = None
_THREAD: threading.Thread | None = None
_TOKEN: str = ""

_ALLOWED_MODULES = frozenset(
    {
        "pc_control",
        "desktop_control",
        "vision_control",
        "assistant_tools",
        "native_browser",
    }
)


def _user_object_name(handle: int) -> str:
    if not handle:
        return ""
    user32 = ctypes.windll.user32
    buf = ctypes.create_unicode_buffer(128)
    needed = w.DWORD()
    # UOI_NAME = 2
    if user32.GetUserObjectInformationW(
        handle, 2, buf, ctypes.sizeof(buf), ctypes.byref(needed)
    ):
        return str(buf.value or "")
    return ""


def session_environment() -> dict[str, Any]:
    """Return current process session ID, active console session, window station, and desktop."""
    k32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32
    pid = os.getpid()
    proc_sess = w.DWORD()
    k32.ProcessIdToSessionId(pid, ctypes.byref(proc_sess))
    console_sess = int(k32.WTSGetActiveConsoleSessionId())
    station = _user_object_name(user32.GetProcessWindowStation())
    desktop = _user_object_name(user32.GetThreadDesktop(k32.GetCurrentThreadId()))
    interactive = (
        station.lower() == "winsta0"
        and desktop.lower() == "default"
        and int(proc_sess.value) == console_sess
        and console_sess != 0xFFFFFFFF
    )
    return {
        "pid": pid,
        "process_session_id": int(proc_sess.value),
        "active_console_session_id": console_sess,
        "window_station": station,
        "desktop_name": desktop,
        "is_interactive_default": interactive,
    }


def verify_window(hwnd: int) -> dict[str, Any]:
    """Verify whether *hwnd* is a real visible window in the active console Windows session."""
    if not hwnd:
        return {
            "hwnd": 0,
            "exists": False,
            "visible": False,
            "pid": 0,
            "session_id": -1,
            "same_console_session": False,
            "title": "",
        }
    k32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32
    exists = bool(user32.IsWindow(hwnd))
    visible = bool(exists and user32.IsWindowVisible(hwnd))
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    win_sess = w.DWORD()
    if pid.value:
        k32.ProcessIdToSessionId(pid.value, ctypes.byref(win_sess))
    console_sess = int(k32.WTSGetActiveConsoleSessionId())
    n = user32.GetWindowTextLengthW(hwnd) if exists else 0
    title = ""
    if n > 0:
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value.strip()
    return {
        "hwnd": int(hwnd),
        "exists": exists,
        "visible": visible,
        "pid": int(pid.value),
        "session_id": int(win_sess.value) if pid.value else -1,
        "same_console_session": bool(pid.value and int(win_sess.value) == console_sess),
        "title": title,
    }


def _dispatch_local(
    module: str, op: str, name: str, args: dict[str, Any], said: str
) -> Any:
    if module not in _ALLOWED_MODULES:
        raise ValueError(f"Module {module!r} is not allowed via desktop bridge")
    setattr(_IN_BRIDGE, "active", True)
    try:
        if module == "pc_control":
            from ultron.server import pc_control

            return (
                pc_control.execute(name, args)
                if op == "execute"
                else pc_control.run(name, args, said)
            )
        if module == "desktop_control":
            from ultron.server import desktop_control

            return (
                desktop_control.execute(name, args)
                if op == "execute"
                else desktop_control.run(name, args, said)
            )
        if module == "vision_control":
            from ultron.server import vision_control

            if op == "analyze_screen":
                return vision_control.analyze_screen(
                    str(args.get("question", "")),
                    mode=str(args.get("mode", "active_monitor")),
                )
            if op == "set_enabled":
                return vision_control.set_vision_enabled(
                    bool(args.get("enabled", True))
                )
            return vision_control.run(name, args, said)
        if module == "native_browser":
            from ultron.server import native_browser

            return native_browser.run(name, args, said)
        if module == "assistant_tools":
            if name not in {"read_screen", "open_file"}:
                raise ValueError(f"Assistant tool {name!r} is not bridgeable")
            from ultron.server import assistant_tools

            if op == "execute" and name == "open_file":
                return assistant_tools.execute("open_file", args)
            return assistant_tools.run(name, args, said)
    finally:
        setattr(_IN_BRIDGE, "active", False)
    raise ValueError(f"Unsupported bridge dispatch {module}.{name}")


class _BridgeHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if self.path != "/health":
            self._send_json(404, {"error": "not found"})
            return
        env = session_environment()
        env["ok"] = True
        self._send_json(200, env)

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/exec":
            self._send_json(404, {"error": "not found"})
            return
        tok = self.headers.get("X-Ultron-Bridge-Token") or ""
        if not _TOKEN or not hmac.compare_digest(tok, _TOKEN):
            self._send_json(403, {"error": "forbidden"})
            return
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 2_000_000)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            res = _dispatch_local(
                str(body.get("module") or ""),
                str(body.get("op") or "run"),
                str(body.get("name") or ""),
                dict(body.get("args") or {}),
                str(body.get("said") or ""),
            )
            self._send_json(200, {"ok": True, "result": res})
        except Exception as exc:
            logger.exception("Bridge execution failed")
            self._send_json(500, {"ok": False, "error": str(exc)})


def start_bridge() -> dict[str, Any] | None:
    """Start the authenticated interactive-session bridge if running on WinSta0\\Default."""
    global _HTTPD, _THREAD, _TOKEN
    env = session_environment()
    if not env["is_interactive_default"]:
        logger.warning(
            "Desktop bridge skipped: running in %s\\%s (session %s, console %s)",
            env["window_station"],
            env["desktop_name"],
            env["process_session_id"],
            env["active_console_session_id"],
        )
        return None
    with _SERVER_LOCK:
        if _HTTPD is not None:
            return (
                json.loads(_BRIDGE_FILE.read_text(encoding="utf-8"))
                if _BRIDGE_FILE.exists()
                else None
            )
        _TOKEN = secrets.token_hex(32)
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _BridgeHandler)
        port = httpd.server_address[1]
        info = {
            **env,
            "url": f"http://127.0.0.1:{port}",
            "token": _TOKEN,
            "started_at": time.time(),
        }
        _BRIDGE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _BRIDGE_FILE.write_text(json.dumps(info, indent=2), encoding="utf-8")
        t = threading.Thread(
            target=httpd.serve_forever, daemon=True, name="ultron-desktop-bridge"
        )
        t.start()
        _HTTPD, _THREAD = httpd, t
        logger.info(
            "Interactive WinSta0\\Default desktop bridge listening on %s", info["url"]
        )
        return info


def stop_bridge() -> None:
    """Stop the local bridge and remove our descriptor file."""
    global _HTTPD, _THREAD, _TOKEN
    with _SERVER_LOCK:
        if _HTTPD is not None:
            try:
                _HTTPD.shutdown()
                _HTTPD.server_close()
            except Exception:
                pass
            _HTTPD = None
            _THREAD = None
            _TOKEN = ""
        try:
            if _BRIDGE_FILE.exists():
                data = json.loads(_BRIDGE_FILE.read_text(encoding="utf-8"))
                if int(data.get("pid") or 0) == os.getpid():
                    _BRIDGE_FILE.unlink(missing_ok=True)
        except Exception:
            pass


def active_bridge_info() -> dict[str, Any] | None:
    """Return validated live bridge metadata if an interactive WinSta0\\Default bridge is running."""
    if not _BRIDGE_FILE.exists():
        return None
    try:
        info = json.loads(_BRIDGE_FILE.read_text(encoding="utf-8"))
        url = str(info.get("url") or "")
        token = str(info.get("token") or "")
        if not url.startswith("http://127.0.0.1:") or not token:
            return None
        r = httpx.get(f"{url}/health", timeout=2.0)
        if r.status_code != 200:
            return None
        h = r.json()
        if not h.get("is_interactive_default"):
            return None
        return info
    except Exception:
        return None


def maybe_forward(
    module: str,
    name: str,
    args: dict[str, Any],
    said: str = "",
    *,
    op: str = "run",
) -> tuple[bool, Any]:
    """Forward desktop/PC/vision tool call to the live WinSta0\\Default bridge when needed."""
    if getattr(_IN_BRIDGE, "active", False):
        return False, None
    env = session_environment()
    if env["is_interactive_default"]:
        return False, None
    bridge = active_bridge_info()
    if bridge is None:
        return False, None
    try:
        r = httpx.post(
            f"{bridge['url']}/exec",
            headers={"X-Ultron-Bridge-Token": bridge["token"]},
            json={
                "module": module,
                "op": op,
                "name": name,
                "args": args,
                "said": said,
            },
            timeout=25.0,
        )
        r.raise_for_status()
        data = r.json()
        if data.get("ok"):
            return True, data.get("result")
        raise RuntimeError(str(data.get("error") or "Bridge execution error"))
    except Exception as exc:
        logger.warning("Bridge forward failed (%s.%s): %s", module, name, exc)
        return False, None
