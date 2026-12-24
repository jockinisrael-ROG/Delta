"""Ultron PC control (Windows): open/close apps, system status, temp cleanup,
startup apps.

Safety model (OWASP LLM06 "excessive agency"): read-only and low-risk actions
run directly. Anything that closes, deletes or changes settings is only
*prepared* here and returned as {"confirm": ...}; the brain holds it and runs
``execute()`` only after the user's next message is a clear yes. Websites the
user didn't name themselves also need a yes, so injected text can't use the
browser to leak data to an attacker's URL.
"""

from __future__ import annotations

import os
import shutil
import time
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlparse

import psutil

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": (
                "Open/launch an app on the user's PC by name (e.g. Chrome, Edge, Notepad, "
                "VS Code, Calculator, File Explorer, Settings, Task Manager, Spotify) and "
                "verify its window actually opens visibly. Optionally pass path to open a "
                "folder (like Downloads) in File Explorer or project folder in VS Code."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "path": {
                        "type": "string",
                        "description": "Optional folder, file, or project path (e.g. Downloads, Desktop, ULTRON) to open in the app.",
                    },
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_website",
            "description": (
                "Open a website in the USER'S OWN everyday browser just for them to look at, or search Google when given plain words. "
                "If the user says 'your browser'/'Ultron browser', or you will need to read, click, type or press keys "
                "(like F12) on the site, use browser_open instead."
            ),
            "parameters": {
                "type": "object",
                "properties": {"url_or_search": {"type": "string"}},
                "required": ["url_or_search"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "system_status",
            "description": "Current CPU, RAM and disk usage plus the apps using the most memory/CPU.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_app",
            "description": "Close a running app by name (asks the user to confirm first; unsaved work may be lost).",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clean_temp_files",
            "description": "Free disk space by deleting temporary files older than a day (shows the size and asks the user to confirm first).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "startup_apps",
            "description": "List apps that start automatically with Windows and whether each is enabled.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_startup_app",
            "description": "Enable or disable an app starting with Windows (asks the user to confirm first).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "enabled": {"type": "boolean"},
                },
                "required": ["name", "enabled"],
            },
        },
    },
]
NAMES = {t["function"]["name"] for t in TOOLS}

# Never offered for closing: killing these breaks Windows or Ultron itself.
_PROTECTED = {
    "system",
    "registry",
    "smss",
    "csrss",
    "wininit",
    "winlogon",
    "services",
    "lsass",
    "svchost",
    "dwm",
    "explorer",
    "fontdrvhost",
    "sihost",
    "ctfmon",
    "conhost",
    "audiodg",
    "memory compression",
    "python",
    "pythonw",
    "node",
    "uv",
    "ollama",
    "ollama app",
    "llama-server",
    "ultron",
    "msmpeng",
}

_ALIASES = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "notepad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "paint": "mspaint",
    "file explorer": "explorer",
    "explorer": "explorer",
    "files": "explorer",
    "settings": "ms-settings:",
    "task manager": "taskmgr",
    "terminal": "wt",
    "cmd": "cmd",
    "command prompt": "cmd",
    "powershell": "powershell",
    "vs code": "code",
    "vscode": "code",
    "visual studio code": "code",
    "control panel": "control",
}


# -- helpers -------------------------------------------------------------------


def _start_menu_shortcuts() -> dict[str, Path]:
    roots = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData"))
        / r"Microsoft\Windows\Start Menu\Programs",
        Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
    ]
    found: dict[str, Path] = {}
    for root in roots:
        if root.exists():
            for lnk in root.rglob("*.lnk"):
                found.setdefault(lnk.stem.lower(), lnk)
    return found


def _match_processes(name: str) -> list[psutil.Process]:
    """Running user apps whose exe or friendly name matches *name*."""
    from ultron.server.app_tracker import _NAMES

    want = name.lower().strip().removesuffix(".exe")
    exe_targets = {k for k, v in _NAMES.items() if want in v.lower() or want == k}
    exe_targets.add(_ALIASES.get(want, want))
    procs = []
    for p in psutil.process_iter(["name", "username"]):
        exe = (p.info["name"] or "").lower().removesuffix(".exe")
        if exe in _PROTECTED or not p.info.get("username"):
            continue
        if exe in exe_targets or (len(want) >= 4 and want in exe):
            procs.append(p)
    return procs


def _dir_size(path: Path, older_than: float) -> tuple[int, int]:
    size = count = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                st = os.stat(os.path.join(root, f))
                if st.st_mtime < older_than:
                    size += st.st_size
                    count += 1
            except OSError:
                pass
    return size, count


def _temp_dirs() -> list[Path]:
    dirs = [Path(os.environ.get("TEMP", "")), Path(r"C:\Windows\Temp")]
    return [d for d in dict.fromkeys(dirs) if str(d) and d.exists()]


_RUN_KEYS = [
    ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run"),
    ("HKLM", r"Software\Microsoft\Windows\CurrentVersion\Run"),
]
_APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"


def _startup_entries() -> list[dict[str, Any]]:
    import winreg

    out = []
    for hive_name, key in _RUN_KEYS:
        hive = (
            winreg.HKEY_CURRENT_USER
            if hive_name == "HKCU"
            else winreg.HKEY_LOCAL_MACHINE
        )
        try:
            with winreg.OpenKey(hive, key) as k:
                i = 0
                while True:
                    try:
                        name, _cmd, _ = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    enabled = True
                    try:  # Task Manager's on/off flag: first byte 0x03 = disabled
                        with winreg.OpenKey(hive, _APPROVED) as a:
                            enabled = winreg.QueryValueEx(a, name)[0][0] != 3
                    except OSError:
                        pass
                    out.append({"name": name, "enabled": enabled, "scope": hive_name})
        except OSError:
            pass
    return out


# -- tools (called by the brain) ------------------------------------------------


_KNOWN_EXES: dict[str, list[Path]] = {
    "code": [
        Path(os.environ.get("LOCALAPPDATA", ""))
        / r"Programs\Microsoft VS Code\Code.exe",
        Path(os.environ.get("ProgramFiles", "")) / r"Microsoft VS Code\Code.exe",
    ],
    "chrome": [
        Path(os.environ.get("ProgramFiles", ""))
        / r"Google\Chrome\Application\chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", ""))
        / r"Google\Chrome\Application\chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", ""))
        / r"Google\Chrome\Application\chrome.exe",
    ],
    "msedge": [
        Path(os.environ.get("ProgramFiles(x86)", ""))
        / r"Microsoft\Edge\Application\msedge.exe",
        Path(os.environ.get("ProgramFiles", ""))
        / r"Microsoft\Edge\Application\msedge.exe",
    ],
    "notepad": [Path(r"C:\Windows\System32\notepad.exe")],
    "calc": [Path(r"C:\Windows\System32\calc.exe")],
    "explorer": [Path(r"C:\Windows\explorer.exe")],
    "taskmgr": [Path(r"C:\Windows\System32\Taskmgr.exe")],
}

_WINDOW_HINTS: dict[str, tuple[str, ...]] = {
    "calc": ("calculator", "calculatorapp"),
    "ms-settings:": ("settings", "systemsettings"),
    "explorer": (
        "explorer",
        "file explorer",
        "home",
        "downloads",
        "documents",
        "desktop",
        "cabinetwclass",
    ),
    "taskmgr": ("task manager", "taskmgr"),
    "code": ("visual studio code", "code"),
    "chrome": ("chrome", "google chrome"),
    "msedge": ("edge", "microsoft edge"),
    "notepad": ("notepad",),
    "wt": ("terminal", "windowsterminal"),
}

_START_APPS_CACHE: dict[str, str] | None = None


def _find_app_path_reg(alias_key: str) -> Path | None:
    """Resolve registered executables via Windows HKCU/HKLM App Paths."""
    import winreg

    stem = alias_key.strip().lower().removesuffix(".exe")
    if not stem or ":" in stem:
        return None
    sub = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{stem}.exe"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, sub) as k:
                val, _ = winreg.QueryValueEx(k, None)
                p = Path(str(val).strip().strip('"'))
                if p.is_file():
                    return p
        except OSError:
            pass
    return None


def _start_apps() -> dict[str, str]:
    """Cached map of lowercase Windows Start/UWP app names -> AppUserModelID."""
    global _START_APPS_CACHE
    if _START_APPS_CACHE is not None:
        return _START_APPS_CACHE
    import json
    import subprocess

    out: dict[str, str] = {}
    try:
        r = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            rows = data if isinstance(data, list) else [data]
            for row in rows:
                if isinstance(row, dict) and row.get("Name") and row.get("AppID"):
                    out.setdefault(
                        str(row["Name"]).strip().lower(), str(row["AppID"]).strip()
                    )
    except Exception:
        pass
    _START_APPS_CACHE = out
    return out


def _resolve_target_path(raw_path: str) -> Path | None:
    """Resolve folder shortcuts (Downloads, Desktop, project) or existing filesystem paths."""
    raw = (raw_path or "").strip().strip('"').strip("'")
    if not raw:
        return None
    home = Path.home()
    named = {
        "downloads": home / "Downloads",
        "download": home / "Downloads",
        "documents": home / "Documents",
        "document": home / "Documents",
        "desktop": home / "Desktop",
        "pictures": home / "Pictures",
        "music": home / "Music",
        "videos": home / "Videos",
        "home": home,
        "delta": Path(__file__).resolve().parents[3],
        "ultron": Path(__file__).resolve().parents[3],
        "openultron": Path(__file__).resolve().parents[3],
        "my project": Path(__file__).resolve().parents[3],
        "project": Path(__file__).resolve().parents[3],
    }
    low = raw.lower()
    if low in named and named[low].exists():
        return named[low]
    cand = Path(os.path.expandvars(raw)).expanduser()
    if cand.exists():
        return cand.resolve()
    return None


def _find_known_exe(alias_key: str) -> Path | None:
    for p in _KNOWN_EXES.get(alias_key, []):
        if str(p) and p.is_file():
            return p
    found = shutil.which(alias_key)
    if found:
        return Path(found)
    return _find_app_path_reg(alias_key)


def _find_matching_window(
    target: str,
    alias: str,
    *,
    before_hwnds: set[int],
    path_hint: str = "",
) -> int | None:
    """Find a visible top-level window matching the launched application."""
    import ctypes

    from ultron.server import desktop_bridge, vision_control

    hints = list(_WINDOW_HINTS.get(alias, ()))
    for piece in (target.lower(), alias.lower().removesuffix(":")):
        if piece and piece not in hints:
            hints.append(piece)
    if path_hint:
        hints.append(Path(path_hint).name.lower())

    wins = vision_control.list_windows()
    # Prefer newly created visible windows in the active console session.
    candidates: list[tuple[int, dict[str, Any]]] = []
    for winfo in wins:
        hwnd = int(winfo["hwnd"])
        app_l = (winfo.get("app") or "").lower()
        title_l = (winfo.get("title") or "").lower()
        if any(h and (h in app_l or h in title_l) for h in hints):
            if alias == "explorer" and path_hint:
                # For "open File Explorer and go to Downloads", only match the target folder or new window.
                folder_tok = Path(path_hint).name.lower()
                if folder_tok not in title_l and hwnd in before_hwnds:
                    continue
                score = (
                    (3 if folder_tok in title_l else 0)
                    + (2 if hwnd not in before_hwnds else 0)
                    + (1 if winfo.get("active") else 0)
                )
            else:
                score = (3 if hwnd not in before_hwnds else 0) + (
                    1 if winfo.get("active") else 0
                )
            candidates.append((score, winfo))
    candidates.sort(key=lambda item: -item[0])
    for _score, winfo in candidates:
        hwnd = int(winfo["hwnd"])
        ver = desktop_bridge.verify_window(hwnd)
        if ver["exists"] and ver["same_console_session"]:
            u32 = ctypes.windll.user32
            if u32.IsIconic(hwnd):
                u32.ShowWindow(hwnd, 9)  # SW_RESTORE
            if not ver["visible"]:
                u32.ShowWindow(hwnd, 5)  # SW_SHOW
                ver = desktop_bridge.verify_window(hwnd)
            if ver["visible"]:
                return hwnd
    return None


def _wait_and_verify_app(
    target: str,
    alias: str,
    *,
    before_hwnds: set[int] | None = None,
    path_hint: str = "",
    timeout: float = 4.5,
) -> tuple[bool, dict[str, Any]]:
    """Wait until *target* has a real, visible window in the interactive console session."""
    from ultron.server import desktop_bridge, desktop_control, ultron_brain

    seen = before_hwnds if before_hwnds is not None else set()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        hwnd = _find_matching_window(
            target, alias, before_hwnds=seen, path_hint=path_hint
        )
        if hwnd:
            ver = desktop_bridge.verify_window(hwnd)
            if ver["visible"] and ver["same_console_session"]:
                if ultron_brain.desktop_control_enabled():
                    desktop_control.focus(hwnd)
                return True, ver
        time.sleep(0.25)
    env = desktop_bridge.session_environment()
    return False, env


def run(name: str, args: dict[str, Any], said: str) -> Any:
    """Run a tool. Returns a result, or {"confirm": text, "action": ..., "args": ...}."""
    from ultron.server import desktop_bridge

    if name in {"open_app", "open_website", "close_app"}:
        # Preserve local URL security prompt logic without needing bridge round-trip first.
        if name == "open_website":
            raw_check = str(args.get("url_or_search", "")).strip()[:300]
            looks_url = (
                "." in raw_check.split()[0] and " " not in raw_check
                if raw_check
                else False
            )
            if raw_check and looks_url:
                url_c = (
                    raw_check
                    if raw_check.startswith(("http://", "https://"))
                    else f"https://{raw_check}"
                )
                host_c = (urlparse(url_c).hostname or "").lower()
                if urlparse(url_c).scheme in ("http", "https") and host_c:
                    base_c = host_c.removeprefix("www.")
                    if (
                        base_c.split(".")[0] not in said.lower()
                        and base_c not in said.lower()
                    ):
                        return {
                            "confirm": f"I'd like to open {host_c}. Say yes to open it, or cancel.",
                            "action": "open_url",
                            "args": {"url": url_c},
                        }
        handled, remote = desktop_bridge.maybe_forward("pc_control", name, args, said)
        if handled:
            return remote

    if name == "open_app":
        import subprocess

        from ultron.server import vision_control

        target = str(args.get("name", "")).strip()
        raw_path = str(args.get("path", "") or "").strip()
        if not target:
            return "Which app should I open?"
        env = desktop_bridge.session_environment()
        if not env["is_interactive_default"]:
            return (
                f"Cannot open {target} on your visible desktop because this Ultron server is running in "
                f"isolated desktop '{env['window_station']}\\{env['desktop_name']}' "
                f"(session {env['process_session_id']}, active console session {env['active_console_session_id']}) "
                "without an interactive WinSta0\\Default bridge connected. Launch Ultron directly in your Windows "
                "session using Start Ultron.cmd or Start-Ultron-Full.cmd."
            )

        key = target.lower()
        alias = _ALIASES.get(key, key)
        resolved_path = _resolve_target_path(raw_path) if raw_path else None
        if raw_path and resolved_path is None:
            return f"I couldn't find the folder or project path '{raw_path}'."

        before_hwnds = {int(w["hwnd"]) for w in vision_control.list_windows()}
        launched = False
        label = target

        # 1. Explicit folder / project launch for Explorer & VS Code
        if resolved_path is not None and alias in {"explorer", "code"}:
            exe_path = _find_known_exe(alias)
            if exe_path is not None:
                subprocess.Popen(
                    [str(exe_path), str(resolved_path)],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )  # nosemgrep
                launched = True
            elif alias == "explorer":
                os.startfile(str(resolved_path))  # noqa: S606 -- resolved existing directory
                launched = True

        # 2. Aliases, Registry App Paths, KNOWN_EXES, or Windows shell URIs (calc, ms-settings:, etc.)
        if not launched:
            exe_path = _find_known_exe(alias)
            if exe_path is not None:
                try:
                    os.startfile(str(exe_path))  # noqa: S606 -- resolved executable
                    launched = True
                except OSError:
                    subprocess.Popen([str(exe_path)])  # nosemgrep
                    launched = True
            elif key in _ALIASES:
                try:
                    os.startfile(alias)  # noqa: S606 -- fixed allow-list alias / protocol
                    launched = True
                except OSError:
                    launched = False

        # 3. Windows Start Menu shortcuts (.lnk)
        if not launched:
            lnks = _start_menu_shortcuts()
            hit = lnks.get(key) or next((p for n, p in lnks.items() if key in n), None)
            if hit:
                os.startfile(str(hit))  # noqa: S606 -- a Start Menu shortcut
                label = hit.stem
                launched = True

        # 4. Registered UWP / Store applications (shell:AppsFolder\<AppID>)
        if not launched:
            apps = _start_apps()
            app_id = apps.get(key) or next(
                (aid for n, aid in apps.items() if key in n), None
            )
            if app_id:
                subprocess.Popen(
                    ["explorer.exe", f"shell:AppsFolder\\{app_id}"],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )  # nosemgrep
                launched = True

        if not launched:
            return (
                f"I couldn't find an installed application named '{target}' on this PC."
            )

        ok, ver = _wait_and_verify_app(
            label,
            alias,
            before_hwnds=before_hwnds,
            path_hint=str(resolved_path) if resolved_path else "",
            timeout=5.0,
        )
        if ok:
            win_title = ver.get("title") or label
            return f"{label} is open and visible ({win_title[:80]})."
        return (
            f"Started {label}, but no visible window appeared in interactive session "
            f"{ver.get('active_console_session_id')} ({ver.get('window_station')}\\{ver.get('desktop_name')})."
        )

    if name == "open_website":
        raw = str(args.get("url_or_search", "")).strip()[:300]
        if not raw:
            return "Nothing to open."
        env = desktop_bridge.session_environment()
        if not env["is_interactive_default"]:
            return (
                f"Cannot open browser on your visible desktop from isolated desktop "
                f"'{env['window_station']}\\{env['desktop_name']}' without an interactive desktop bridge."
            )
        looks_url = "." in raw.split()[0] and " " not in raw
        if not looks_url:
            search_url = f"https://www.google.com/search?q={quote_plus(raw)}"
            before_hwnds = set()
            try:
                from ultron.server import vision_control

                before_hwnds = {int(w["hwnd"]) for w in vision_control.list_windows()}
            except Exception:
                pass
            chrome_procs = _match_processes("chrome")
            chrome_exe = _find_known_exe("chrome")
            if chrome_procs and chrome_exe is not None:
                import subprocess

                subprocess.Popen([str(chrome_exe), search_url])  # nosemgrep
                ok, _ver = _wait_and_verify_app(
                    "chrome", "chrome", before_hwnds=before_hwnds, timeout=3.0
                )
                return (
                    f"Opened Google search for {raw} in Chrome."
                    if ok
                    else f"Sent search for {raw} to Chrome, but couldn't verify its window."
                )
            webbrowser.open(search_url)
            ok, _ver = _wait_and_verify_app(
                "browser", "chrome", before_hwnds=before_hwnds, timeout=3.0
            )
            if not ok:
                ok, _ver = _wait_and_verify_app(
                    "edge", "msedge", before_hwnds=before_hwnds, timeout=2.0
                )
            return (
                f"Opened Google search for {raw}."
                if ok
                else f"Launched search for {raw}, but could not verify a visible browser window."
            )
        url = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
        host = (urlparse(url).hostname or "").lower()
        if urlparse(url).scheme not in ("http", "https") or not host:
            return "That isn't a web address I can open."
        base = host.removeprefix("www.")
        if base.split(".")[0] in said.lower() or base in said.lower():
            webbrowser.open(url)
            return f"Opened {host}."
        # Not named by the user: could be injected (data exfiltration via URL).
        return {
            "confirm": f"I'd like to open {host}. Say yes to open it, or cancel.",
            "action": "open_url",
            "args": {"url": url},
        }

    if name == "system_status":
        disk = shutil.disk_usage("C:\\")
        mem = psutil.virtual_memory()
        # ponytail: rank by memory only; timing CPU per process took ~10 s on
        # this laptop. Overall CPU % is still reported.
        heavy: dict[str, float] = {}
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                n = (p.info["name"] or "?").removesuffix(".exe")
                heavy[n] = heavy.get(n, 0.0) + p.info["memory_info"].rss / 2**20
            except (psutil.Error, AttributeError):
                pass
        top = sorted(heavy.items(), key=lambda kv: -kv[1])[:6]
        return {
            "cpu_pct": psutil.cpu_percent(0.3),
            "ram_used_pct": mem.percent,
            "ram_free_gb": round(mem.available / 2**30, 1),
            "disk_c_free_gb": round(disk.free / 2**30, 1),
            "disk_c_used_pct": round(disk.used / disk.total * 100),
            "top_apps_by_memory": [{"app": n, "ram_mb": round(m)} for n, m in top],
        }

    if name == "close_app":
        target = str(args.get("name", "")).strip()
        procs = _match_processes(target)
        if not procs:
            return f"{target} isn't running (or it's a protected system app I won't close)."
        exe = procs[0].info["name"].removesuffix(".exe")
        return {
            "confirm": f"I'm about to close {exe} ({len(procs)} process{'es' if len(procs) > 1 else ''}). "
            "Unsaved work there may be lost. Say yes to close it, or cancel.",
            "action": "close_app",
            "args": {"name": target},
        }

    if name == "clean_temp_files":
        cutoff = time.time() - 86400
        total = count = 0
        for d in _temp_dirs():
            s, c = _dir_size(d, cutoff)
            total, count = total + s, count + c
        if not count:
            return "There are no old temp files to clean."
        return {
            "confirm": f"I can delete {count} temp files older than a day, freeing about {total / 2**20:.0f} MB. "
            "Say yes to clean them, or cancel.",
            "action": "clean_temp",
            "args": {},
        }

    if name == "startup_apps":
        return {"startup_apps": _startup_entries()}

    if name == "set_startup_app":
        target = str(args.get("name", "")).strip().lower()
        enable = bool(args.get("enabled"))
        hit = next(
            (e for e in _startup_entries() if target and target in e["name"].lower()),
            None,
        )
        if hit is None:
            return f"No startup app matches {target}."
        if hit["scope"] == "HKLM":
            return f"{hit['name']} is set for all users; changing it needs administrator rights, so use Task Manager > Startup apps."
        verb = "enable" if enable else "disable"
        return {
            "confirm": f"I'm about to {verb} {hit['name']} starting with Windows. Say yes to confirm, or cancel.",
            "action": "set_startup",
            "args": {"name": hit["name"], "enabled": enable},
        }

    return f"Unknown PC tool {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    """Run a user-approved action prepared by run()."""
    from ultron.server import desktop_bridge

    handled, remote = desktop_bridge.maybe_forward(
        "pc_control", action, args, op="execute"
    )
    if handled:
        return str(remote)

    if action == "open_url":
        webbrowser.open(args["url"])
        return f"Opened {urlparse(args['url']).hostname}."

    if action == "close_app":
        procs = _match_processes(args["name"])
        for p in procs:
            try:
                p.terminate()
            except psutil.Error:
                pass
        _gone, alive = psutil.wait_procs(procs, timeout=5)
        return (
            f"Closed {args['name']}."
            if not alive
            else f"Asked {args['name']} to close; {len(alive)} process(es) are still running."
        )

    if action == "clean_temp":
        cutoff = time.time() - 86400
        freed = deleted = 0
        for d in _temp_dirs():
            for root, _dirs, files in os.walk(d):
                for f in files:
                    path = os.path.join(root, f)
                    try:
                        st = os.stat(path)
                        if st.st_mtime < cutoff:
                            os.remove(path)
                            freed += st.st_size
                            deleted += 1
                    except OSError:
                        pass  # in use or protected: skip
        return f"Done. Deleted {deleted} temp files and freed about {freed / 2**20:.0f} MB. Files in use were skipped."

    if action == "set_startup":
        import winreg

        flag = (b"\x02" if args["enabled"] else b"\x03") + b"\x00" * 11
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _APPROVED) as k:
            winreg.SetValueEx(k, args["name"], 0, winreg.REG_BINARY, flag)
        return f"{args['name']} will {'now' if args['enabled'] else 'no longer'} start with Windows."

    return f"Unknown action {action}"


if __name__ == "__main__":  # read-only self-check
    import json

    print(json.dumps(run("system_status", {}, ""), indent=1)[:600])
    print(run("startup_apps", {}, ""))
    print(
        "chrome procs:",
        len(_match_processes("chrome")),
        "| explorer protected:",
        _match_processes("explorer") == [],
    )
    print(
        "unnamed site:",
        run(
            "open_website", {"url_or_search": "evil.example/steal?x=1"}, "open my mail"
        )["action"],
    )
