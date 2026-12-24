"""Real-browser autonomy (Chrome & Microsoft Edge) via UI Automation, shortcuts, and optional CDP.

Operates the user's actual visible browser window without silently spawning a
separate hidden Playwright browser. When called from a non-Default desktop,
forwards calls securely over desktop_bridge into WinSta0\\Default.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlparse

import httpx

from ultron.core.paths import get_config_dir
from ultron.server import desktop_bridge, task_context

logger = logging.getLogger(__name__)

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "native_open_site",
            "description": "Open or navigate to a website in the user's real Chrome or Microsoft Edge window (e.g. youtube.com, github.com).",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "browser": {"type": "string", "description": "chrome or msedge"},
                    "new_tab": {"type": "boolean"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "native_browser_search",
            "description": "Search inside the active browser website (e.g. search YouTube for Despacito, or search Google) in real Chrome/Edge.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "site": {
                        "type": "string",
                        "description": "Optional site hint such as youtube.com",
                    },
                    "browser": {"type": "string"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "native_play_media",
            "description": "Click and play the matching (or Nth ordinal, 1-based) search result or song/video in the active real Chrome/Edge tab.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "index": {
                        "type": "integer",
                        "description": "1-based result index (e.g., 3 for third video)",
                    },
                    "browser": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "native_pick_result",
            "description": "Select and open an item by 1-based ordinal (first, second, third, last, next, previous) or exact visible name in the current browser list (search results, account chooser, course list, or video cards).",
            "parameters": {
                "type": "object",
                "properties": {
                    "index": {
                        "type": "integer",
                        "description": "1-based index (e.g. 1, 2, 3, or -1 for last)",
                    },
                    "relative": {
                        "type": "string",
                        "enum": ["next", "previous"],
                        "description": "Relative selection from last chosen item",
                    },
                    "scope": {
                        "type": "string",
                        "enum": [
                            "account",
                            "course",
                            "assignment",
                            "list",
                            "video",
                            "result",
                            "any",
                        ],
                    },
                    "target": {
                        "type": "string",
                        "description": "Exact item, account, or course name (e.g. 'Robotics and Programming')",
                    },
                    "query": {
                        "type": "string",
                        "description": "Optional title/keyword filter",
                    },
                    "kind": {
                        "type": "string",
                        "enum": ["video", "result", "button", "item", "account"],
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "native_browser_action",
            "description": (
                "Perform a real action in the active browser tab: go back, forward, change_account, click comments, "
                "subscribe (with confirmation), click webpage search box ('type_search'), click an element ('click'), "
                "upload a verified assignment file ('upload_file'), inspect submission status ('inspect_submission'), "
                "or prepare confirmed LMS submission ('submit_assignment')."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "back",
                            "forward",
                            "change_account",
                            "comments",
                            "subscribe",
                            "type_search",
                            "click",
                            "upload_file",
                            "inspect_submission",
                            "submit_assignment",
                        ],
                    },
                    "target": {"type": "string"},
                    "text": {
                        "type": "string",
                        "description": "Search query for type_search",
                    },
                    "file_path": {
                        "type": "string",
                        "description": "Full path to verified file for upload_file",
                    },
                    "course": {
                        "type": "string",
                        "description": "Expected destination course name for validation",
                    },
                    "assignment": {
                        "type": "string",
                        "description": "Expected destination assignment title for validation",
                    },
                    "allow_duplicate": {"type": "boolean"},
                    "index": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "native_media_control",
            "description": "Pause or resume video/audio playback in the active real Chrome/Edge tab.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["pause", "play", "resume"]}
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "native_browser_tab",
            "description": "Open a new tab, close the current tab, or switch to the next tab in Chrome/Edge.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["new", "close", "next", "prev", "previous", "switch"],
                    },
                    "url": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "native_browser_scroll",
            "description": "Scroll up or down in the active real Chrome/Edge window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "direction": {"type": "string", "enum": ["up", "down"]},
                    "amount": {"type": "integer"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "native_browser_read",
            "description": "Read the current tab title, live URL, and visible interactive links/buttons in the active Chrome/Edge window.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]
NAMES = {t["function"]["name"] for t in TOOLS}

_HUD_TITLE_RE = re.compile(
    r"^\s*(?:ultron|delta)(?:\s*$|\s*[—–-]\s*autonomous)|\blocalhost[_:]\d*/ultron\b",
    re.I,
)

_NAV_IGNORE = {
    "minimize",
    "maximize",
    "restore",
    "close",
    "back",
    "forward",
    "reload",
    "refresh",
    "home",
    "chrome",
    "tab groups",
    "all bookmarks",
    "bookmarks",
    "extensions",
    "hidden toolbar buttons",
    "new tab",
    "skip navigation",
    "search",
    "search with your voice",
    "sign in",
    "settings",
    "shorts",
    "subscriptions",
    "you",
    "history",
    "guide",
    "filters",
    "menu",
    "create",
    "notifications",
}


def cdp_endpoint() -> str | None:
    """Return an explicitly configured/active Chromium CDP endpoint, if reachable."""
    cand = (
        (os.environ.get("ULTRON_BROWSER_CDP_URL") or "http://127.0.0.1:9222")
        .strip()
        .rstrip("/")
    )
    if not cand:
        return None
    try:
        r = httpx.get(f"{cand}/json/version", timeout=0.35)
        if r.status_code == 200 and r.json().get("webSocketDebuggerUrl"):
            return cand
    except Exception:
        pass
    return None


def _browser_windows(preferred: str = "") -> list[dict[str, Any]]:
    from ultron.server import vision_control

    pref = (preferred or "").lower().strip()
    if pref in {"google chrome"}:
        pref = "chrome"
    elif pref in {"edge", "microsoft edge"}:
        pref = "msedge"

    out: list[dict[str, Any]] = []
    for winfo in vision_control.list_windows():
        app_l = (winfo.get("app") or "").lower()
        title = str(winfo.get("title") or "")
        if app_l not in {"chrome", "msedge"}:
            continue
        if _HUD_TITLE_RE.match(title) or _HUD_TITLE_RE.search(title):
            continue  # Never treat DELTA's own Edge/Chrome HUD window as the user's browser
        score = 0
        tlow = title.lower().strip()
        if "who's using chrome" in tlow or tlow == "google chrome":
            score -= 10
        if any(k in tlow for k in ("classroom", "drive", "youtube", " - ")):
            score += 4
        if pref and app_l == pref:
            score += 4
        elif app_l == "chrome":
            score += 2
        if winfo.get("active"):
            score += 3
        out.append({**winfo, "_score": score})
    out.sort(key=lambda item: -item["_score"])
    return out


def _ensure_browser(
    preferred: str = "", conv_id: str = "voice"
) -> tuple[int | None, str, str]:
    """Focus the user's real Chrome or Edge window, launching Chrome if none is open."""
    from ultron.server import desktop_control, pc_control

    ctx = task_context.get_context(conv_id)
    want = (preferred or ctx.get("active_browser") or "chrome").lower().strip()
    if want == "ultron-edge":
        want = "chrome"
    if want in {"edge", "microsoft edge"}:
        want = "msedge"
    if want in {"google chrome"}:
        want = "chrome"

    wins = _browser_windows(want)
    if not wins:
        launch_name = "Microsoft Edge" if want == "msedge" else "Chrome"
        pc_control.run("open_app", {"name": launch_name}, f"open {launch_name}")
        wins = _browser_windows(want)
    if not wins:
        return None, want, ""

    hit = wins[0]
    hwnd = int(hit["hwnd"])
    ver = desktop_bridge.verify_window(hwnd)
    if ver["exists"] and ver["same_console_session"]:
        import ctypes

        u32 = ctypes.windll.user32
        if u32.IsIconic(hwnd):
            u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        desktop_control.focus(hwnd)
        ver = desktop_bridge.verify_window(hwnd)
        title = ver.get("title") or str(hit.get("title") or "")
        if "who's using chrome" in title.lower():
            # Select first Chrome profile automatically so browser automation can continue.
            desktop_control.press("tab")
            time.sleep(0.08)
            desktop_control.press("enter")
            time.sleep(0.9)
            wins2 = _browser_windows(want)
            if wins2:
                hwnd = int(wins2[0]["hwnd"])
                ver = desktop_bridge.verify_window(hwnd)
                title = ver.get("title") or str(wins2[0].get("title") or "")
                desktop_control.focus(hwnd)
        return hwnd, (hit.get("app") or want).lower(), title
    return None, want, ""


def _read_address_bar(win_ctrl: Any) -> str:
    """Read the live URL from Chrome/Edge's UIA Address bar if available."""
    try:
        import uiautomation as auto

        for c, depth in auto.WalkControl(win_ctrl, maxDepth=10):
            if depth > 9:
                continue
            if (
                c.ControlTypeName == "EditControl"
                and "address" in (c.Name or "").lower()
            ):
                vp = c.GetValuePattern()
                if vp and vp.Value:
                    return str(vp.Value).strip()
    except Exception:
        pass
    return ""


_BROWSER_CHROME_BUTTONS = frozenset(
    {
        "minimize",
        "maximize",
        "restore",
        "close",
        "back",
        "forward",
        "reload",
        "home",
        "view site information",
        "bookmark this tab",
        "extensions",
        "chrome",
        "microsoft edge",
        "tab groups",
        "hidden toolbar buttons",
        "search tabs",
        "side panel",
        "new tab",
        "downloads",
        "settings and more",
        "profile",
    }
)


def _walk_document_items(
    win_ctrl: Any, *, max_items: int = 120
) -> list[dict[str, Any]]:
    """Collect interactive controls inside the visible browser document (depth-safe for modern Chrome/Edge)."""
    import uiautomation as auto

    top_y = 140
    doc_top = 0
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int]] = set()
    ancestors: list[tuple[int, str, str]] = []
    # Single-pass walk from the browser top window so an early hidden/empty DocumentControl
    # (e.g. extension popup or AI sidebar) never hides the actual page document.
    for c, d in auto.WalkControl(win_ctrl, maxDepth=28):
        try:
            ctype = c.ControlTypeName
            raw_name = re.sub(r"\s+", " ", (c.Name or "")).strip()
            while ancestors and ancestors[-1][0] >= d:
                ancestors.pop()
            if ctype in {
                "ListControl",
                "MenuControl",
                "GroupControl",
                "CustomControl",
                "DocumentControl",
                "TableControl",
            }:
                ancestors.append((d, ctype.removesuffix("Control"), raw_name[:80]))
            if ctype == "EditControl" and "address" in raw_name.lower():
                r = c.BoundingRectangle
                if r.bottom > 0:
                    top_y = max(top_y, r.bottom + 12)
                continue
            if ctype == "DocumentControl":
                r = c.BoundingRectangle
                if (
                    doc_top == 0
                    and not c.IsOffscreen
                    and (r.right - r.left) >= 400
                    and (r.bottom - r.top) >= 240
                ):
                    doc_top = r.top
                continue
            if ctype not in {
                "HyperlinkControl",
                "ButtonControl",
                "EditControl",
                "ComboBoxControl",
                "MenuItemControl",
                "ListItemControl",
                "TabItemControl",
                "CheckBoxControl",
            }:
                continue
            name = raw_name
            if not name or c.IsOffscreen:
                continue
            r = c.BoundingRectangle
            if r.right <= r.left or r.bottom <= r.top:
                continue
            cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
            min_y = doc_top if doc_top > 0 else top_y
            if cy < min_y:
                continue
            if (
                ctype == "ButtonControl"
                and name.lower() in _BROWSER_CHROME_BUTTONS
                and cy < min_y + 45
            ):
                continue
            key = (name.lower(), cx // 8, cy // 8)
            if key in seen:
                continue
            seen.add(key)
            href = ""
            if ctype in {"HyperlinkControl", "ListItemControl"}:
                try:
                    vp = c.GetValuePattern()
                    if vp and vp.Value:
                        href = str(vp.Value).strip()[:300]
                except Exception:
                    pass
            parent_label = ""
            for _ad, atype, aname in reversed(ancestors):
                if atype in {"List", "Menu", "Table", "Group", "Custom"}:
                    parent_label = f"{atype}:{aname}" if aname else atype
                    break
            items.append(
                {
                    "name": name[:160],
                    "type": ctype.removesuffix("Control"),
                    "parent_container": parent_label or "Document",
                    "url": href,
                    "enabled": bool(getattr(c, "IsEnabled", True)),
                    "visible": True,
                    "x": cx,
                    "y": cy,
                    "left": r.left,
                    "top": r.top,
                    "w": r.right - r.left,
                    "h": r.bottom - r.top,
                    "password": bool(getattr(c, "IsPassword", False)),
                }
            )
        except Exception:
            continue
        if len(items) >= max_items:
            break
    return items


def _walk_visible_text(win_ctrl: Any, *, max_chars: int = 2400) -> str:
    """Collect readable visible page passages, prioritizing main content over side navigation."""
    import uiautomation as auto

    doc_top = 140
    main_lines: list[str] = []
    side_lines: list[str] = []
    seen: set[str] = set()
    main_chars = 0
    side_chars = 0
    for c, _d in auto.WalkControl(win_ctrl, maxDepth=28):
        try:
            ctype = c.ControlTypeName
            if ctype == "DocumentControl":
                r = c.BoundingRectangle
                if (
                    doc_top == 0
                    and not c.IsOffscreen
                    and (r.right - r.left) >= 400
                    and (r.bottom - r.top) >= 240
                ):
                    doc_top = r.top
                continue
            if ctype not in {
                "TextControl",
                "HeadingControl",
                "HyperlinkControl",
                "ListItemControl",
            }:
                continue
            if c.IsOffscreen:
                continue
            txt = re.sub(r"\s+", " ", (c.Name or "")).strip()
            if len(txt) < 4:
                continue
            r = c.BoundingRectangle
            if r.bottom <= r.top or ((r.top + r.bottom) // 2) < doc_top:
                continue
            low = txt.lower()
            if low in seen or low in _ACCESSIBILITY_SKIP_NAMES:
                continue
            seen.add(low)
            cx = (r.left + r.right) // 2
            line = txt[:280]
            if cx >= 285:
                main_lines.append(line)
                main_chars += len(line) + 1
            else:
                side_lines.append(line)
                side_chars += len(line) + 1
            if main_chars >= max_chars or (len(main_lines) + len(side_lines)) >= 95:
                break
        except Exception:
            continue
    combined = main_lines + ([s for s in side_lines if main_chars < max_chars][:12])
    out: list[str] = []
    total = 0
    for line in combined:
        if total + len(line) + 1 > max_chars and out:
            break
        out.append(line)
        total += len(line) + 1
    return "\n".join(out)


def _detect_auth_state(
    url: str, title: str, visible_text: str, accounts: list[dict[str, Any]]
) -> tuple[bool, str]:
    """Detect whether the current browser page is paused on Google/Microsoft sign-in or account selection."""
    ulow = (url or "").lower()
    tlow = (title or "").lower()
    vlow = (visible_text or "").lower()
    if (
        "accounts.google.com/v3/signin" in ulow
        or "servicelogin" in ulow
        or "sign in - google accounts" in tlow
    ):
        return (
            True,
            "Google sign-in is required on screen. Please complete sign-in in Chrome and tell me to continue.",
        )
    if accounts and (
        "accountchooser" in ulow
        or "choose an account" in tlow
        or "choose an account" in vlow
    ):
        names = ", ".join(a.get("name", "")[:40] for a in accounts[:4])
        return (
            True,
            f"Account selection is required ({names}). Tell me which account to select or click it in Chrome.",
        )
    if "sign in to continue" in vlow or (
        "enter your email" in vlow and "forgot email" in vlow
    ):
        return (
            True,
            "Browser authentication is required on screen. Please sign in and ask me to continue.",
        )
    return False, ""


def _is_stale_search_for_root(target_url: str, live_url: str) -> bool:
    """True if *target_url* is a site homepage/root URL but *live_url* is still on a search/subpage."""
    tp = urlparse(target_url or "")
    if (tp.path or "/").strip("/") or tp.query:
        return False
    lp = urlparse(live_url or "")
    l_low = (live_url or "").lower()
    if lp.query or (lp.path or "/").strip("/"):
        if (
            "search?" in l_low
            or "search_query=" in l_low
            or "results?" in l_low
            or "q=" in lp.query.lower()
        ):
            return True
    return False


def _navigate_address_bar(hwnd: int, url: str) -> tuple[str, str]:
    """Focus browser HWND, clear address bar cleanly, open URL, and verify destination URL."""
    import uiautomation as auto

    from ultron.server import desktop_control

    tp = urlparse(url)
    nav_url = (
        f"{url.rstrip('/')}/"
        if (
            not (tp.path or "").strip("/")
            and not tp.query
            and url.startswith(("http://", "https://"))
        )
        else url
    )

    before_title = (desktop_bridge.verify_window(hwnd).get("title") or "").strip()
    with auto.UIAutomationInitializerInThread():
        wctrl_pre = auto.ControlFromHandle(hwnd)
        before_url = _read_address_bar(wctrl_pre) if wctrl_pre is not None else ""

    desktop_control.focus(hwnd)
    time.sleep(0.12)
    desktop_control.press("ctrl+l")
    time.sleep(0.10)
    desktop_control.press("ctrl+a")
    time.sleep(0.05)
    desktop_control.press("backspace")
    time.sleep(0.05)
    desktop_control.type_text(nav_url)
    time.sleep(0.08)
    # Strip any Chrome/Edge omnibox inline history autocomplete (e.g. previous ?q=... suggestion)
    # without touching typed characters at the cursor.
    desktop_control.press("delete")
    time.sleep(0.05)
    desktop_control.press("enter")
    host = (tp.hostname or "").lower().removeprefix("www.")
    base_name = host.split(".")[0] if host else ""
    target_is_root = not (tp.path or "/").strip("/") and not tp.query
    deadline = time.monotonic() + 6.5
    title = ""
    live_url = ""
    url_ready_at = 0.0
    with auto.UIAutomationInitializerInThread():
        wctrl = auto.ControlFromHandle(hwnd)
        while time.monotonic() < deadline:
            ver = desktop_bridge.verify_window(hwnd)
            title = ver.get("title") or ""
            if wctrl is not None:
                live_url = _read_address_bar(wctrl)
            if live_url and _is_stale_search_for_root(url, live_url):
                time.sleep(0.28)
                continue
            live_host = (
                (urlparse(live_url).hostname or "").lower().removeprefix("www.")
                if live_url
                else ""
            )
            url_changed = (
                (not before_url)
                or (live_url.rstrip("/") != before_url.rstrip("/"))
                or (live_url.rstrip("/") == url.rstrip("/"))
            )
            if live_url and (not host or host in live_host or host in live_url.lower()):
                if (
                    target_is_root
                    and ("search" in title.lower() or " - search" in title.lower())
                    and not url_changed
                ):
                    time.sleep(0.25)
                    continue
                if url_changed and (
                    not base_name or base_name in (title.lower() + live_url.lower())
                ):
                    if not url_ready_at:
                        url_ready_at = time.monotonic()
                    title_changed = (not before_title) or (
                        title.strip() != before_title
                    )
                    title_matches = bool(
                        base_name
                        and base_name in title.lower()
                        and not (target_is_root and "search" in title.lower())
                    )
                    if (
                        (title_changed and "new tab" not in title.lower())
                        or title_matches
                        or (time.monotonic() - url_ready_at >= 2.2)
                    ):
                        break
            elif not target_is_root and base_name and base_name in title.lower():
                if not before_url or live_url != before_url:
                    break
            time.sleep(0.28)
    return live_url or url, title


_INSTITUTIONAL_DOMAINS = ("karunya.edu.in", "karunya.edu")
_PERSONAL_DOMAINS = ("gmail.com", "googlemail.com")


def chrome_user_data_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"


def _classroom_prefs_path() -> Path:
    return get_config_dir() / "classroom-account.json"


def is_institutional_email(
    email: str, domains: tuple[str, ...] = _INSTITUTIONAL_DOMAINS
) -> bool:
    low = (email or "").strip().lower()
    if "@" not in low:
        return False
    dom = low.rsplit("@", 1)[1]
    return any(dom == d or dom.endswith(f".{d}") for d in domains)


def is_personal_email(email: str) -> bool:
    low = (email or "").strip().lower()
    if "@" not in low:
        return False
    dom = low.rsplit("@", 1)[1]
    return dom in _PERSONAL_DOMAINS


def get_preferred_classroom_account() -> dict[str, Any]:
    """Load non-secret persistent institutional account preference (never stores passwords/tokens)."""
    p = _classroom_prefs_path()
    try:
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "preferred_email": str(data.get("preferred_email") or "").strip(),
                    "preferred_domain": str(
                        data.get("preferred_domain") or "karunya.edu.in"
                    ).strip(),
                    "preferred_profile": str(
                        data.get("preferred_profile") or ""
                    ).strip(),
                    "personal_email": str(data.get("personal_email") or "").strip(),
                    "institution": str(
                        data.get("institution") or "Karunya University"
                    ).strip(),
                }
    except Exception:
        logger.warning("Could not read classroom-account.json", exc_info=True)
    return {
        "preferred_email": "",
        "preferred_domain": "karunya.edu.in",
        "preferred_profile": "",
        "personal_email": "",
        "institution": "Karunya University",
    }


def save_preferred_classroom_account(
    *,
    preferred_email: str,
    preferred_profile: str = "",
    personal_email: str = "",
    institution: str = "Karunya University",
) -> dict[str, Any]:
    """Persist ONLY non-secret institutional email, domain, and profile directory metadata."""
    clean_email = (preferred_email or "").strip()
    dom = (
        clean_email.rsplit("@", 1)[1].lower()
        if "@" in clean_email
        else "karunya.edu.in"
    )
    payload = {
        "preferred_email": clean_email,
        "preferred_domain": dom,
        "preferred_profile": (preferred_profile or "").strip(),
        "personal_email": (personal_email or "").strip(),
        "institution": institution,
        "updated_at": time.time(),
    }
    p = _classroom_prefs_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def inspect_chrome_google_accounts(user_data_dir: Path | None = None) -> dict[str, Any]:
    """Inspect non-secret Chrome Local State & Preferences for signed-in Google accounts."""
    ud = user_data_dir if user_data_dir is not None else chrome_user_data_dir()
    if not ud.exists():
        return {
            "chrome_data_found": False,
            "active_profile": "",
            "accounts": [],
            "institutional_accounts": [],
            "personal_accounts": [],
        }
    info_cache: dict[str, Any] = {}
    ls_path = ud / "Local State"
    try:
        if ls_path.exists():
            ls_data = json.loads(ls_path.read_text(encoding="utf-8"))
            info_cache = (ls_data.get("profile") or {}).get("info_cache") or {}
    except Exception:
        logger.warning("Failed reading Chrome Local State", exc_info=True)

    active_profile = "Default"
    if info_cache:
        active_profile = max(
            info_cache.keys(),
            key=lambda k: float((info_cache.get(k) or {}).get("active_time") or 0.0),
        )

    accounts: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    profile_dirs = list(info_cache.keys()) or [
        d.name
        for d in ud.iterdir()
        if d.is_dir() and (d.name == "Default" or d.name.startswith("Profile "))
    ]
    for pdir in profile_dirs:
        pmeta = info_cache.get(pdir) or {}
        is_active = pdir == active_profile
        pref_path = ud / pdir / "Preferences"
        acct_infos: list[dict[str, Any]] = []
        try:
            if pref_path.exists():
                pdata = json.loads(pref_path.read_text(encoding="utf-8"))
                acct_infos = list(pdata.get("account_info") or [])
        except Exception:
            acct_infos = []
        if not acct_infos and pmeta.get("user_name"):
            acct_infos = [
                {
                    "email": pmeta.get("user_name", ""),
                    "full_name": pmeta.get("gaia_name", ""),
                    "hosted_domain": pmeta.get("hosted_domain", ""),
                }
            ]
        for idx, acc in enumerate(acct_infos):
            email = str(acc.get("email") or "").strip()
            if not email:
                continue
            key = (pdir, email.lower())
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            hd = (
                str(acc.get("hosted_domain") or pmeta.get("hosted_domain") or "")
                .strip()
                .lower()
            )
            inst = is_institutional_email(email) or (hd in _INSTITUTIONAL_DOMAINS)
            accounts.append(
                {
                    "profile_dir": pdir,
                    "email": email,
                    "full_name": str(
                        acc.get("full_name") or pmeta.get("gaia_name") or ""
                    ).strip(),
                    "hosted_domain": "" if hd == "no_hosted_domain" else hd,
                    "institutional": inst,
                    "personal": is_personal_email(email),
                    "is_active_profile": is_active,
                    "account_index": idx,
                    "active_time": float(pmeta.get("active_time") or 0.0),
                }
            )
    inst_list = [a for a in accounts if a["institutional"]]
    pers_list = [a for a in accounts if not a["institutional"]]
    return {
        "chrome_data_found": True,
        "active_profile": active_profile,
        "accounts": accounts,
        "institutional_accounts": inst_list,
        "personal_accounts": pers_list,
    }


def resolve_classroom_account(user_data_dir: Path | None = None) -> dict[str, Any]:
    """Identify the signed-in Karunya institutional account, persisting preference safely."""
    inv = inspect_chrome_google_accounts(user_data_dir)
    pref = get_preferred_classroom_account()
    pref_email = pref.get("preferred_email", "").strip().lower()
    inst_accounts = inv["institutional_accounts"]
    active_pers = next(
        (a for a in inv["personal_accounts"] if a["is_active_profile"]),
        inv["personal_accounts"][0] if inv["personal_accounts"] else None,
    )
    pers_email = (active_pers or {}).get("email") or pref.get("personal_email", "")
    owner_local = pers_email.split("@", 1)[0].lower() if "@" in pers_email else ""

    if not inv["chrome_data_found"]:
        return {
            "chrome_data_found": False,
            "signed_in": bool(pref_email),
            "preferred_email": pref.get("preferred_email", ""),
            "preferred_profile": pref.get("preferred_profile", ""),
            "personal_email": pers_email,
            "needs_sign_in": False,
            "same_profile_as_active": True,
            "inventory": inv,
        }

    chosen = None
    if pref_email:
        # Match saved preferred email first in active profile, then any signed-in profile.
        chosen = next(
            (
                a
                for a in inst_accounts
                if a["email"].lower() == pref_email and a["is_active_profile"]
            ),
            next((a for a in inst_accounts if a["email"].lower() == pref_email), None),
        )
        if chosen is None:
            # Explicit preferred institutional account is currently signed out! Never silently switch to personal or another person's account.
            return {
                "chrome_data_found": True,
                "signed_in": False,
                "preferred_email": pref.get("preferred_email", ""),
                "preferred_profile": pref.get("preferred_profile", ""),
                "personal_email": pers_email,
                "needs_sign_in": True,
                "same_profile_as_active": False,
                "inventory": inv,
            }

    if chosen is None and inst_accounts:
        # Prefer Karunya account inside the active profile matching the owner's email handle.
        def _rank(a: dict[str, Any]) -> tuple[int, int, int, float]:
            elocal = a["email"].split("@", 1)[0].lower()
            handle_match = (
                1
                if (owner_local and (owner_local in elocal or elocal in owner_local))
                else 0
            )
            return (
                1 if a["is_active_profile"] else 0,
                handle_match,
                -int(a.get("account_index", 0)),
                float(a.get("active_time", 0.0)),
            )

        chosen = max(inst_accounts, key=_rank)

    if chosen is None:
        return {
            "chrome_data_found": True,
            "signed_in": False,
            "preferred_email": pref.get("preferred_email", ""),
            "preferred_profile": pref.get("preferred_profile", ""),
            "personal_email": pers_email,
            "needs_sign_in": True,
            "same_profile_as_active": False,
            "inventory": inv,
        }

    if not pref_email or pref.get("preferred_profile") != chosen["profile_dir"]:
        try:
            save_preferred_classroom_account(
                preferred_email=chosen["email"],
                preferred_profile=chosen["profile_dir"],
                personal_email=pers_email,
            )
        except Exception:
            logger.warning("Could not persist classroom preference", exc_info=True)

    return {
        "chrome_data_found": True,
        "signed_in": True,
        "preferred_email": chosen["email"],
        "preferred_profile": chosen["profile_dir"],
        "personal_email": pers_email,
        "needs_sign_in": False,
        "same_profile_as_active": bool(chosen["is_active_profile"]),
        "account": chosen,
        "inventory": inv,
    }


def detect_active_google_account(
    docs: list[dict[str, Any]],
    *,
    url: str = "",
    title: str = "",
    visible_text: str = "",
) -> dict[str, Any]:
    """Detect active Google account identity and visible courses on a Classroom/Google page."""
    found_email = ""
    acct_btn = None
    for d in docs or []:
        n = str(d.get("name") or "")
        if re.search(r"google account", n, re.I) or _EMAIL_RE.search(n):
            m = _EMAIL_RE.search(n)
            if m:
                cand = m.group(0).strip()
                if not found_email or re.search(r"google account", n, re.I):
                    found_email = cand
                    acct_btn = d
                if is_institutional_email(cand) and re.search(
                    r"google account", n, re.I
                ):
                    break
            elif re.search(r"google account", n, re.I) and acct_btn is None:
                acct_btn = d
    if not found_email and visible_text:
        m_vt = _EMAIL_RE.search(visible_text)
        if m_vt:
            found_email = m_vt.group(0).strip()

    accounts = extract_account_list(docs or [], url=url, title=title)
    auth_req, auth_msg = _detect_auth_state(url, title, visible_text, accounts)
    course_sel = select_ordinal_from_container(
        docs or [], scope="course", url=url, title=title
    )
    courses = (
        list(course_sel.get("items") or [])
        if "classroom.google.com" in (url or "").lower()
        else []
    )
    return {
        "email": found_email,
        "institutional": is_institutional_email(found_email),
        "personal": is_personal_email(found_email),
        "account_button": acct_btn,
        "accounts_on_page": accounts,
        "auth_required": auth_req,
        "auth_message": auth_msg,
        "courses": courses,
    }


def _normalize_url(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if s.startswith(("http://", "https://")):
        return s
    # Handle plain site names cleanly while keeping canonical root URLs intact.
    site_aliases = {
        "youtube": "https://www.youtube.com",
        "google": "https://www.google.com",
        "gmail": "https://mail.google.com",
        "accounts": "https://accounts.google.com",
        "my accounts": "https://accounts.google.com",
        "google accounts": "https://accounts.google.com",
        "classroom": "https://classroom.google.com",
        "google classroom": "https://classroom.google.com",
        "gcr": "https://classroom.google.com",
        "github": "https://github.com",
        "bing": "https://www.bing.com",
        "chatgpt": "https://chatgpt.com",
        "reddit": "https://www.reddit.com",
        "wikipedia": "https://www.wikipedia.org",
    }
    low = s.lower().removesuffix(".com").strip()
    if "." not in s and low in site_aliases:
        return site_aliases[low]
    if "." in s and " " not in s:
        return f"https://{s}"
    return ""


_OFFICIAL_SKIP_HOSTS = (
    "wikipedia.org",
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "youtube.com",
    "youtu.be",
    "twitter.com",
    "x.com",
    "shiksha.com",
    "collegedunia.com",
    "careers360.com",
    "justdial.com",
    "glassdoor.",
    "indeed.",
    "ambitionbox.",
    "google.com",
    "bing.com",
)


def _resolve_official_site_url(org_name: str) -> str:
    """Resolve an organization's official website URL using web search before navigating."""
    try:
        from ultron.server import ultron_brain

        res = ultron_brain.web_search(f"{org_name} official website")
    except Exception:
        res = []
    urls: list[str] = []
    if isinstance(res, list):
        for item in res:
            if isinstance(item, dict) and item.get("link"):
                urls.append(str(item["link"]))
            elif isinstance(item, str):
                urls.extend(re.findall(r"https?://[^\s\"'<>)\]]+", item))
    elif isinstance(res, str):
        urls = re.findall(r"https?://[^\s\"'<>)\]]+", res)
    tokens = [
        t
        for t in re.findall(r"[a-z0-9]{3,}", org_name.lower())
        if t
        not in {"the", "official", "website", "site", "university", "college", "portal"}
    ]
    best_url = ""
    best_score = -1
    for u in urls:
        u_clean = u.rstrip(".,;:!?")
        host = (urlparse(u_clean).hostname or "").lower()
        if not host or any(bad in host for bad in _OFFICIAL_SKIP_HOSTS):
            continue
        score = 1
        if any(tok in host for tok in tokens):
            score += 5
        if host.endswith((".edu", ".edu.in", ".ac.in", ".org", ".gov", ".gov.in")):
            score += 2
        if (urlparse(u_clean).path or "/").strip("/") == "":
            score += 2
        if score > best_score:
            best_score = score
            parsed = urlparse(u_clean)
            best_url = (
                f"{parsed.scheme}://{parsed.netloc}/"
                if (tokens and any(t in host for t in tokens))
                else u_clean
            )
    return best_url


def _wait_after_search(
    hwnd: int, query: str, timeout: float = 6.0, prev_url: str = ""
) -> tuple[str, str, list[dict[str, Any]]]:
    import uiautomation as auto

    q_low = query.lower()
    q_words = [
        w for w in re.findall(r"[a-z0-9]{2,}", q_low) if w not in {"the", "for", "and"}
    ]
    deadline = time.monotonic() + timeout
    title = ""
    live_url = ""
    docs: list[dict[str, Any]] = []
    with auto.UIAutomationInitializerInThread():
        wctrl = auto.ControlFromHandle(hwnd)
        while time.monotonic() < deadline:
            ver = desktop_bridge.verify_window(hwnd)
            title = ver.get("title") or ""
            if wctrl is not None:
                live_url = _read_address_bar(wctrl)
            hay = (live_url + " " + title).lower()
            q_hit = (not q_words) or any(w in hay for w in q_words[:2])
            url_changed = not prev_url or (live_url and live_url != prev_url)
            is_search_url = (
                "search_query=" in live_url.lower() or "search?q=" in live_url.lower()
            )
            is_watch = "watch?v=" in live_url.lower()
            if (
                q_hit
                and url_changed
                and (is_search_url or (not is_watch and q_low in title.lower()))
            ):
                time.sleep(0.85)
                if wctrl is not None:
                    docs = _walk_document_items(wctrl, max_items=90)
                if docs and _pick_video_result(docs, query, url=live_url) is not None:
                    break
            time.sleep(0.3)
        if not docs and wctrl is not None:
            docs = _walk_document_items(wctrl, max_items=90)
    return live_url, title, docs


_ACCESSIBILITY_SKIP_NAMES = frozenset(
    {
        "skip to main content",
        "skip navigation",
        "accessibility help",
        "accessibility feedback",
        "accessibility links",
    }
)
_SEARCH_MODE_TABS = frozenset(
    {
        "go to google home",
        "ai mode",
        "all",
        "images",
        "videos",
        "news",
        "shopping",
        "forums",
        "short videos",
        "web",
        "books",
        "flights",
        "finance",
        "more",
        "tools",
        "safesearch",
        "sign in",
        "google apps",
        "privacy",
        "terms",
        "feedback",
        "settings",
        "search settings",
    }
)
_KNOWLEDGE_PANEL_NAMES = frozenset(
    {
        "website",
        "directions",
        "wikipedia",
        "address",
        "hours",
        "suggest an edit",
        "save",
        "call",
        "see more",
    }
)


def classify_browser_elements(
    items: list[dict[str, Any]],
    query: str = "",
    url: str = "",
) -> list[dict[str, Any]]:
    """Classify UIA browser controls into semantic roles (search_result, navigation_link, button, search_field, etc.)."""
    url_low = (url or "").lower()
    is_google_search = "google." in url_low and (
        "search?" in url_low or "q=" in url_low
    )
    is_youtube = "youtube.com" in url_low or "youtu.be" in url_low
    q_words = [
        w
        for w in re.findall(r"[a-z0-9]{2,}", (query or "").lower())
        if w
        not in {
            "play",
            "the",
            "song",
            "video",
            "open",
            "find",
            "named",
            "called",
            "first",
            "second",
            "third",
            "result",
            "link",
            "site",
            "website",
            "sites",
        }
    ]

    classified: list[dict[str, Any]] = []
    for item in items:
        name = str(item.get("name") or "").strip()
        low = name.lower()
        ctype = str(item.get("type") or "")
        x, y = int(item.get("x", 0)), int(item.get("y", 0))
        w, _h = int(item.get("w", 0)), int(item.get("h", 0))
        href = str(item.get("url") or "")

        if low in _ACCESSIBILITY_SKIP_NAMES or low.startswith("skip to "):
            role = "accessibility_skip"
            conf = 0.99
        elif ctype in {"Edit", "ComboBox"} and y > 130 and "address" not in low:
            role = "search_field" if "search" in low else "input_field"
            conf = 0.96
        elif ctype == "Button":
            role = "page_control" if y >= 150 else "browser_toolbar"
            conf = 0.90
        elif ctype == "MenuItem" or ctype == "TabItem":
            role = "menu_or_tab"
            conf = 0.90
        elif ctype == "Hyperlink":
            href_low = href.lower()
            if (
                re.search(r"\b(sponsored|why this ad)\b|^ad\s*[·:]", low)
                or "googleadservices.com" in href_low
                or "doubleclick.net" in href_low
                or "/aclk?" in href_low
                or "/pagead/" in href_low
            ):
                role = "sponsored_ad"
                conf = 0.96
            elif low in _NAV_IGNORE or low in _SEARCH_MODE_TABS or y < 235:
                role = "navigation_link"
                conf = 0.95
            elif is_youtube and (
                x < 265
                or "/feed/" in href_low
                or "list=wl" in href_low
                or low.startswith(("go to channel ", "visit advertiser"))
                or ". new content available" in low
                or bool(re.match(r"^https?://(?:www\.)?youtube\.com/@", href_low))
                or re.search(r"\s-\s*youtube$", low)
                or re.match(r"^\(\d+\)\s", low)
            ):
                role = "navigation_link"
                conf = 0.95
            elif (
                is_youtube
                and len(name) < 15
                and "watch?v=" not in href_low
                and "/shorts/" not in href_low
            ):
                role = "navigation_link"
                conf = 0.88
            elif is_youtube and (
                low in {"watch", "visit site", "shop now", "learn more"}
                or (
                    "watch?v=" not in href_low
                    and "/shorts/" not in href_low
                    and not re.search(r"\b\d+\s+(?:second|minute|hour)s?\b", low)
                )
            ):
                role = "navigation_link"
                conf = 0.86
            elif is_google_search and (
                x >= 1060
                or low in _KNOWLEDGE_PANEL_NAMES
                or low.startswith("call phone")
            ):
                role = "knowledge_panel"
                conf = 0.88
            elif is_google_search and (
                y < 325 and len(name) < 22 and "http" not in low
            ):
                role = "navigation_link"
                conf = 0.90
            elif is_google_search and (
                low.startswith("more results from")
                or (
                    len(name) < 40
                    and not re.search(
                        r"https?://|\bhttp\b|›|\.(?:com|edu|org|net|gov|in|io|co|uk)\b",
                        low,
                    )
                )
            ):
                role = "sitelink"
                conf = 0.85
            else:
                hits = sum(1 for kw in q_words if kw in low) if q_words else 0
                has_url_cue = bool(
                    href
                    or "http" in low
                    or "›" in name
                    or re.search(r"\.[a-z]{2,4}\b", low)
                )
                if is_youtube:
                    role = "video_card"
                    conf = min(
                        0.99, round(0.65 + hits * 0.14 + (0.15 if w >= 140 else 0.0), 2)
                    )
                elif is_google_search or has_url_cue or len(name) >= 24:
                    role = "search_result"
                    conf = min(
                        0.99,
                        round(0.65 + hits * 0.12 + (0.18 if has_url_cue else 0.0), 2),
                    )
                else:
                    role = "main_link"
                    conf = min(0.92, round(0.55 + hits * 0.12, 2))
        else:
            role = "page_control"
            conf = 0.70

        classified.append(
            {
                **item,
                "role": role,
                "container": "right_panel"
                if (is_google_search and x >= 1060)
                else ("top_nav" if y < 325 else "main_content"),
                "confidence": conf,
            }
        )
    return classified


def _rank_video_results(
    items: list[dict[str, Any]],
    query: str,
    *,
    url: str = "",
    kind: str = "any",
) -> list[dict[str, Any]]:
    """Return deduplicated, ordered organic search results / video cards (never accessibility skip/nav links)."""
    classified = classify_browser_elements(items, query=query, url=url)
    q_words = [
        w
        for w in re.findall(r"[a-z0-9]{2,}", (query or "").lower())
        if w
        not in {
            "play",
            "the",
            "song",
            "video",
            "open",
            "find",
            "named",
            "called",
            "first",
            "second",
            "third",
            "result",
            "link",
            "site",
            "website",
            "sites",
        }
    ]
    preferred_roles = (
        {"video_card"}
        if kind == "video"
        else (
            {"search_result", "main_link"}
            if kind == "result"
            else {"search_result", "video_card", "main_link"}
        )
    )
    candidates: list[tuple[int, int, dict[str, Any]]] = []
    for item in classified:
        if item["role"] not in preferred_roles:
            continue
        low = item["name"].lower()
        hits = sum(1 for kw in q_words if kw in low) if q_words else 0
        if q_words and hits == 0 and item["role"] == "video_card":
            continue
        candidates.append((item["y"], item["x"], item))

    # Fallback on non-search pages: accept main_link items if strict search_result had none
    if not candidates and kind != "video":
        for item in classified:
            if item["role"] in {"main_link", "search_result", "video_card"}:
                candidates.append((item["y"], item["x"], item))

    candidates.sort(key=lambda t: (t[0] // 30, t[1]))
    deduped: list[dict[str, Any]] = []
    for _y, _x, it in candidates:
        low_title = re.sub(r"\s+", " ", it["name"].lower())[:40]
        same_card = any(
            abs(prev["y"] - it["y"]) < 48
            and (
                abs(prev["x"] - it["x"]) < 260
                or prev["name"].lower()[:20] == low_title[:20]
            )
            for prev in deduped
        )
        if same_card:
            continue
        idx = len(deduped) + 1
        deduped.append(
            {
                "index": idx,
                "uid": f"res_{idx}",
                "type": it["type"],
                "role": it["role"],
                "container": it["container"],
                "url": it.get("url", ""),
                "name": it["name"],
                "text": it["name"],
                "visible": it.get("visible", True),
                "enabled": it.get("enabled", True),
                "x": it["x"],
                "y": it["y"],
                "bbox": [
                    it["x"] - it["w"] // 2,
                    it["y"] - it["h"] // 2,
                    it["w"],
                    it["h"],
                ],
                "w": it["w"],
                "h": it["h"],
                "confidence": it["confidence"],
            }
        )
    return deduped


def _pick_video_result(
    items: list[dict[str, Any]],
    query: str,
    *,
    index: int = 1,
    url: str = "",
    kind: str = "any",
) -> dict[str, Any] | None:
    """Pick the 1-based ordinal matching organic result/video hyperlink from classified UIA items."""
    ranked = _rank_video_results(items, query, url=url, kind=kind)
    if not ranked:
        return None
    want_idx = max(1, int(index or 1))
    if want_idx <= len(ranked):
        return ranked[want_idx - 1]
    return ranked[-1] if index == -1 else None


_ACCOUNT_CONTROL_IGNORE = frozenset(
    {
        "use another account",
        "add account",
        "add another account",
        "remove an account",
        "manage accounts",
        "manage your google account",
        "sign in with another account",
        "sign out",
        "sign out of all accounts",
        "forgot email?",
        "create account",
        "learn more",
        "help",
        "privacy",
        "terms",
        "next",
        "back",
        "cancel",
        "close",
        "english",
        "english (united states)",
        "skip to main content",
        "accessibility help",
    }
)
_EMAIL_RE = re.compile(r"\b[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b", re.I)
_QUALIFIER_RE = re.compile(
    r"\b(?:batch\s*[a-z0-9]+|sem(?:ester)?\s*(?:[0-9]{1,2}|[ivx]{1,4})|sec(?:tion)?\s*[a-z0-9]+|lab(?:oratory)?|honours|honors|elective)\b",
    re.I,
)


def _norm_label(text: str) -> str:
    return re.sub(
        r"\s+", " ", re.sub(r"[^a-z0-9@.+_-]+", " ", (text or "").lower())
    ).strip()


def extract_account_list(
    items: list[dict[str, Any]],
    *,
    url: str = "",
    title: str = "",
) -> list[dict[str, Any]]:
    """Extract ordered visible account entries inside an account chooser (never unrelated buttons)."""
    url_low = (url or "").lower()
    title_low = (title or "").lower()
    looks_like_account_page = (
        "accounts.google.com" in url_low
        or "login.live.com" in url_low
        or "login.microsoftonline.com" in url_low
        or "account" in url_low
        or any(
            k in title_low
            for k in (
                "choose an account",
                "select an account",
                "sign in - google accounts",
                "accounts",
                "switch account",
            )
        )
    )
    visible_enabled = [
        it
        for it in items
        if it.get("visible", True)
        and it.get("enabled", True)
        and str(it.get("type") or "") in {"ListItem", "Button", "Hyperlink", "MenuItem"}
    ]
    email_hits: list[dict[str, Any]] = []
    container_hits: list[dict[str, Any]] = []
    for it in visible_enabled:
        name = str(it.get("name") or "").strip()
        low = name.lower()
        if (
            not name
            or low in _ACCOUNT_CONTROL_IGNORE
            or low in _ACCESSIBILITY_SKIP_NAMES
            or low in _BROWSER_CHROME_BUTTONS
        ):
            continue
        if any(
            p in low
            for p in (
                "google account:",
                "use another account",
                "remove an account",
                "learn more about",
                "create account",
                "help centre",
                "help center",
                "terms of service",
                "privacy policy",
                "(external,",
            )
        ) or ("signed out" in low and not _EMAIL_RE.search(name)):
            continue
        parent = str(it.get("parent_container") or "").lower()
        if _EMAIL_RE.search(name):
            email_hits.append(it)
        elif (
            looks_like_account_page
            and it.get("type") != "Hyperlink"
            and (
                it.get("type") == "ListItem"
                or "list" in parent
                or ("account" in parent and len(name) >= 3)
                or ("@gmail" in low or "signed in" in low)
            )
        ):
            container_hits.append(it)

    pool = email_hits if email_hits else container_hits
    pool.sort(key=lambda d: (int(d.get("y", 0)) // 18, int(d.get("x", 0))))
    deduped: list[dict[str, Any]] = []
    for it in pool:
        name_it = str(it.get("name") or "")
        m_em = _EMAIL_RE.search(name_it)
        email_key = m_em.group(0).lower() if m_em else _norm_label(name_it)
        same_entry = any(
            (
                _EMAIL_RE.search(str(p.get("name") or ""))
                and _EMAIL_RE.search(str(p.get("name") or "")).group(0).lower()
                == email_key
            )  # type: ignore[union-attr]
            or (
                abs(int(p.get("y", 0)) - int(it.get("y", 0))) < 28
                and abs(int(p.get("x", 0)) - int(it.get("x", 0))) < 140
            )
            for p in deduped
        )
        if same_entry:
            continue
        idx = len(deduped) + 1
        deduped.append(
            {
                **it,
                "index": idx,
                "uid": f"acct_{idx}",
                "role": "account_entry",
                "container": "account_list",
                "confidence": 0.96 if m_em else 0.86,
            }
        )
    return deduped


def match_named_target(
    items: list[dict[str, Any]],
    target_name: str,
    *,
    scope: str = "",
) -> dict[str, Any]:
    """Disambiguate exact course, account, or UI item titles without false partial picks."""
    want_raw = (target_name or "").strip()
    want = _norm_label(want_raw)
    want_stripped = re.sub(
        r"\s+(?:class|course|card|tab|link|assignment|item|button)$", "", want
    ).strip()
    if "classwork" in want_stripped and "assignment" not in want_stripped:
        want_stripped = "classwork"
        want = "classwork"
    if not want:
        return {
            "status": "missing",
            "target": None,
            "candidates": [],
            "reason": "Empty target name.",
        }

    want_quals = {q.lower() for q in _QUALIFIER_RE.findall(want)}
    want_words = [
        w
        for w in re.findall(r"[a-z0-9]{2,}", want_stripped or want)
        if w
        not in {
            "the",
            "and",
            "for",
            "open",
            "select",
            "course",
            "account",
            "class",
            "tab",
        }
    ]
    eligible = [
        it
        for it in items
        if it.get("visible", True)
        and it.get("enabled", True)
        and str(it.get("name") or "").strip().lower()
        not in (_ACCESSIBILITY_SKIP_NAMES | _BROWSER_CHROME_BUTTONS)
        and str(it.get("type") or "")
        in {"Hyperlink", "Button", "ListItem", "MenuItem", "TabItem"}
    ]
    if not eligible:
        return {
            "status": "missing",
            "target": None,
            "candidates": [],
            "reason": f"No visible enabled items matching '{want_raw}'.",
        }

    # Handle ordinal/generic Classroom assignment picks like "latest assignment", "first assignment",
    # or course-prefixed phrases such as "Robotics and Programming assignment" (never click top course breadcrumb).
    if re.search(
        r"\b(latest|newest|first|recent)\s+(?:class\s*)?assignment\b", want
    ) or ("assignment" in want and not re.search(r"\bassignment[- ]?\d+\b", want)):
        assign_cands = [
            it
            for it in eligible
            if int(it.get("x", 0)) >= 270
            and int(it.get("y", 0)) >= 220
            and str(it.get("type") or "") in {"Hyperlink", "Button", "ListItem"}
            and any(
                k in str(it.get("name") or "").lower()
                for k in ("assignment", "quiz", "homework", "assessment")
            )
            and "view all work" not in str(it.get("name") or "").lower()
        ]
        if assign_cands:
            assign_cands.sort(key=lambda d: int(d.get("y", 0)))
            return {
                "status": "unique",
                "target": assign_cands[0],
                "candidates": assign_cands[:3],
                "reason": "Latest visible assignment match.",
            }

    # Tier 1: Exact normalized title match (full or stripped trailing UI noun like 'Classwork tab')
    exact = [
        it
        for it in eligible
        if _norm_label(str(it.get("name") or "")) in {want, want_stripped}
    ]
    if len(exact) == 1:
        return {
            "status": "unique",
            "target": exact[0],
            "candidates": exact,
            "reason": "Exact title match.",
        }
    if len(exact) > 1:
        main_exact = [
            it
            for it in exact
            if int(it.get("x", 0)) >= 270 and str(it.get("type") or "") == "Hyperlink"
        ]
        if len(main_exact) == 1:
            return {
                "status": "unique",
                "target": main_exact[0],
                "candidates": main_exact,
                "reason": "Exact main-content link match.",
            }
        if main_exact and all(
            str(m.get("name") or "") == str(main_exact[0].get("name") or "")
            for m in main_exact
        ):
            main_exact.sort(key=lambda d: int(d.get("y", 0)))
            return {
                "status": "unique",
                "target": main_exact[0],
                "candidates": [main_exact[0]],
                "reason": "Exact main-content link match.",
            }
        return {
            "status": "ambiguous",
            "target": None,
            "candidates": exact[:5],
            "reason": f"Multiple exact matches for '{want_raw}'.",
        }

    # Tier 2: Token & qualifier-aware scoring (distinguishes "Robotics and Programming" vs "... Lab" / Batch / Sem)
    scored: list[tuple[float, dict[str, Any]]] = []
    want_match = want_stripped or want
    want_quals = {q.lower() for q in _QUALIFIER_RE.findall(want_match)}
    for it in eligible:
        cname = str(it.get("name") or "").strip()
        clow = _norm_label(cname)
        if not clow:
            continue
        c_quals = {q.lower() for q in _QUALIFIER_RE.findall(clow)}
        c_words = set(re.findall(r"[a-z0-9]{2,}", clow))
        # All requested words must appear when target has multiple distinctive tokens
        overlap = sum(1 for w in want_words if w in c_words)
        if want_words and overlap < max(
            1, len(want_words) - (0 if len(want_words) <= 2 else 1)
        ):
            continue
        if (
            want_words
            and len(want_words) >= 2
            and overlap < len(want_words)
            and want_match not in clow
        ):
            continue
        # Qualifier mismatch penalty (e.g. user asked "Robotics and Programming" without "Lab", candidate has "Lab")
        extra_quals = c_quals - want_quals
        missing_quals = want_quals - c_quals
        if missing_quals:
            continue
        score = 0.0
        # Demote Google Classroom secondary card action links ("Open your work for...", "Open folder for...")
        # so opening a course reliably enters /c/<id> rather than /sp/.../all/default or Drive.
        if (clow.startswith("open your work for ") and "your work" not in want) or (
            clow.startswith("open folder for ")
            and "folder" not in want
            and "drive" not in want
        ):
            score -= 55.0
        if clow.startswith(want_match + " ") or clow.startswith(want_match + "-"):
            score += 60.0
        elif want_match in clow:
            score += 45.0
        score += overlap * 18.0
        if scope == "account" and _EMAIL_RE.search(cname):
            score += 12.0
        # Prefer main-content clickable hyperlinks over collapsed/clamped left-rail MenuItems (e.g. Classroom x<100 drawer)
        if it.get("type") == "Hyperlink" and int(it.get("x", 0)) >= 110:
            score += 22.0
        elif int(it.get("x", 0)) < 100 and it.get("type") == "MenuItem":
            score -= 25.0
        if it.get("url"):
            score += 10.0
        score -= len(extra_quals) * 28.0
        score -= abs(len(clow) - len(want_match)) * 0.25
        scored.append((score, it))

    if not scored:
        return {
            "status": "missing",
            "target": None,
            "candidates": [],
            "reason": f"Could not find '{want_raw}'.",
        }

    scored.sort(key=lambda t: t[0], reverse=True)
    top_score, top_item = scored[0]
    close_ties = [it for sc, it in scored if sc >= top_score - 6.0]
    if len(close_ties) > 1:
        names = [str(it.get("name") or "")[:60] for it in close_ties[:3]]
        return {
            "status": "ambiguous",
            "target": None,
            "candidates": close_ties[:5],
            "reason": f"Multiple matching options: {', '.join(names)}.",
        }
    return {
        "status": "unique",
        "target": top_item,
        "candidates": [top_item],
        "reason": "Best semantic and qualifier match.",
    }


def select_ordinal_from_container(
    items: list[dict[str, Any]],
    *,
    index: int = 1,
    scope: str = "any",
    query: str = "",
    url: str = "",
    title: str = "",
    last_selected_index: int = 0,
    relative: str = "",
) -> dict[str, Any]:
    """Select visible entry #N strictly within the intended list/container (account_list, course_list, results)."""
    s_low = (scope or "any").lower().strip()
    if relative == "next":
        want_idx = max(1, (last_selected_index or 1) + 1)
    elif relative == "previous":
        want_idx = max(1, (last_selected_index or 2) - 1)
    else:
        want_idx = int(index or 1)

    if s_low == "account":
        accounts = extract_account_list(items, url=url, title=title)
        if not accounts:
            return {
                "status": "missing",
                "container": "account_list",
                "items": [],
                "target": None,
                "reason": "No account list is visible on this page.",
            }
        chosen = (
            accounts[-1]
            if want_idx == -1
            else (accounts[want_idx - 1] if 1 <= want_idx <= len(accounts) else None)
        )
        if chosen is None:
            return {
                "status": "missing",
                "container": "account_list",
                "items": accounts,
                "target": None,
                "reason": f"Only {len(accounts)} account(s) visible; cannot open account #{want_idx}.",
            }
        return {
            "status": "unique",
            "container": "account_list",
            "items": accounts,
            "target": chosen,
            "resolved_index": chosen["index"],
            "reason": "Identified inside visible account list.",
        }

    if s_low in {"course", "list", "assignment"}:
        if s_low == "assignment" and "accounts.google.com" in (url or "").lower():
            return {
                "status": "missing",
                "container": "assignment_list",
                "items": [],
                "target": None,
                "reason": "Google account sign-in is required before Classroom assignments are visible.",
            }
        nav_skip = {
            "stream",
            "classwork",
            "people",
            "grades",
            "marks",
            "google apps",
            "main menu",
            "view your work",
            "google calendar",
            "class drive folder",
            "all topics",
            "filters",
            "more options",
            "share with your class",
            "use another account",
            "remove an account",
            "forgot email?",
            "create account",
            "assigned",
            "missing",
            "done",
            "this week",
            "next week",
            "later",
            "collapse all sections",
            "expand all sections",
            "topic filter",
        }
        min_row_y = 230 if s_low == "assignment" else 180
        cand = [
            it
            for it in items
            if it.get("visible", True)
            and it.get("enabled", True)
            and str(it.get("name") or "").strip().lower()
            not in (
                _ACCESSIBILITY_SKIP_NAMES
                | _BROWSER_CHROME_BUTTONS
                | _SEARCH_MODE_TABS
                | nav_skip
            )
            and not re.match(
                r"^(?:no due date|this week|next week|later)\b",
                str(it.get("name") or "").strip(),
                re.I,
            )
            and not _EMAIL_RE.search(str(it.get("name") or ""))
            and (it.get("type") in {"ListItem", "MenuItem", "Hyperlink", "Button"})
            and int(it.get("y", 0)) >= min_row_y
            and (s_low != "assignment" or int(it.get("x", 0)) >= 200)
        ]
        if query:
            q_low = query.lower()
            filtered = [it for it in cand if q_low in str(it.get("name") or "").lower()]
            if filtered:
                cand = filtered
        cand.sort(key=lambda d: (int(d.get("y", 0)) // 24, int(d.get("x", 0))))
        listed = [
            {**it, "index": i, "container": f"{s_low}_list"}
            for i, it in enumerate(cand, 1)
        ]
        if not listed:
            return {
                "status": "missing",
                "container": f"{s_low}_list",
                "items": [],
                "target": None,
                "reason": f"No visible {s_low} items found.",
            }
        chosen = (
            listed[-1]
            if want_idx == -1
            else (listed[want_idx - 1] if 1 <= want_idx <= len(listed) else None)
        )
        if chosen is None:
            return {
                "status": "missing",
                "container": f"{s_low}_list",
                "items": listed,
                "target": None,
                "reason": f"Only {len(listed)} {s_low} item(s) visible; cannot pick #{want_idx}.",
            }
        return {
            "status": "unique",
            "container": f"{s_low}_list",
            "items": listed,
            "target": chosen,
            "resolved_index": chosen["index"],
            "reason": f"Identified inside visible {s_low} list.",
        }

    # Default search/video/result ranking
    kind = "video" if s_low == "video" else ("result" if s_low == "result" else "any")
    ranked = _rank_video_results(items, query, url=url, kind=kind)
    if not ranked:
        return {
            "status": "missing",
            "container": "search_results",
            "items": [],
            "target": None,
            "reason": "No matching results found on the page.",
        }
    chosen = (
        ranked[-1]
        if want_idx == -1
        else (ranked[want_idx - 1] if 1 <= want_idx <= len(ranked) else None)
    )
    if chosen is None:
        return {
            "status": "missing",
            "container": "search_results",
            "items": ranked,
            "target": None,
            "reason": f"Only {len(ranked)} result(s) visible; cannot open #{want_idx}.",
        }
    return {
        "status": "unique",
        "container": "search_results",
        "items": ranked,
        "target": chosen,
        "resolved_index": chosen["index"],
        "reason": "Identified inside main results container.",
    }


def run(name: str, args: dict[str, Any], said: str = "") -> Any:
    """Execute real-browser command, forwarding to WinSta0\\Default bridge if needed."""
    handled, remote = desktop_bridge.maybe_forward("native_browser", name, args, said)
    if handled:
        return remote

    env = desktop_bridge.session_environment()
    if not env["is_interactive_default"]:
        return (
            f"Cannot control your visible browser from isolated desktop '{env['window_station']}\\{env['desktop_name']}' "
            "without an interactive desktop bridge."
        )

    conv_id = str(args.get("conv_id") or "voice")
    ctx = task_context.get_context(conv_id)
    pref_browser = str(args.get("browser") or ctx.get("active_browser") or "")

    import uiautomation as auto

    from ultron.server import desktop_control, vision_control

    if name == "native_open_site":
        raw_url = str(
            args.get("url")
            or args.get("url_or_search")
            or args.get("query")
            or args.get("site")
            or args.get("target")
            or ""
        ).strip()
        is_official = bool(args.get("official_site"))
        url = _normalize_url(raw_url)
        if not url and is_official and raw_url:
            url = _resolve_official_site_url(raw_url)
        if not url and not is_official:
            return f"That doesn't look like a valid website name or URL: {raw_url!r}."
        try:
            hwnd, bname, _ = _ensure_browser(pref_browser, conv_id)
        except Exception:
            time.sleep(0.35)
            hwnd, bname, _ = _ensure_browser(pref_browser, conv_id)
        if not hwnd:
            return "Could not find or open Chrome or Microsoft Edge on your desktop."
        if args.get("new_tab"):
            desktop_control.focus(hwnd)
            desktop_control.press("ctrl+t")
            time.sleep(0.25)

        is_classroom_target = "classroom.google.com" in (url or "").lower()
        cls_res = resolve_classroom_account() if is_classroom_target else None
        if is_classroom_target and cls_res is not None:
            pref_email = str(cls_res.get("preferred_email") or "").strip()
            if cls_res.get("needs_sign_in") or (
                cls_res.get("chrome_data_found") and not cls_res.get("signed_in")
            ):
                acct_hint = f" ({pref_email})" if pref_email else " (@karunya.edu.in)"
                task_context.update_context(
                    conv_id,
                    active_browser=bname,
                    active_hwnd=hwnd,
                    active_account="",
                    preferred_account=pref_email,
                    account_verified=False,
                    auth_required=True,
                    pending_actions=[
                        f"Sign in to Karunya institutional Google account{acct_hint} and resume Google Classroom"
                    ],
                    current_task="Sign in to Karunya Google account for Classroom",
                )
                return (
                    f"Your Karunya University Google account{acct_hint} is not signed in. "
                    "Please sign in manually in Chrome (I won't use your personal Gmail account), then tell me to continue."
                )
            if (
                pref_email
                and urlparse(url).hostname
                and "classroom.google.com" in urlparse(url).hostname.lower()
                and not urlparse(url).query
            ):
                url = f"{url.rstrip('/')}/?authuser={quote_plus(pref_email)}"

        if not url and is_official and raw_url:
            # Fallback when web_search yielded no direct URL: Google search and open top organic site.
            search_q = f"{raw_url} official website"
            s_url = f"https://www.google.com/search?q={quote_plus(search_q)}"
            with auto.UIAutomationInitializerInThread():
                wctrl_s = auto.ControlFromHandle(hwnd)
                prev_u = _read_address_bar(wctrl_s) if wctrl_s is not None else ""
            _navigate_address_bar(hwnd, s_url)
            live_s, title_s, docs_s = _wait_after_search(
                hwnd, search_q, prev_url=prev_u
            )
            ranked = _rank_video_results(
                docs_s, raw_url, url=live_s or s_url, kind="result"
            )
            picked = next(
                (
                    r
                    for r in ranked
                    if not any(
                        bad in str(r.get("url") or "").lower()
                        for bad in _OFFICIAL_SKIP_HOSTS
                    )
                ),
                ranked[0] if ranked else None,
            )
            if picked and str(picked.get("url") or "").startswith(
                ("http://", "https://")
            ):
                url = str(picked["url"])
            elif picked and picked.get("x") and picked.get("y"):
                desktop_control.click_at(int(picked["x"]), int(picked["y"]))
                time.sleep(1.5)
                ver_p = desktop_bridge.verify_window(hwnd)
                title = ver_p.get("title") or ""
                with auto.UIAutomationInitializerInThread():
                    wctrl_p = auto.ControlFromHandle(hwnd)
                    live_url = (
                        _read_address_bar(wctrl_p) if wctrl_p is not None else live_s
                    )
                host_p = (
                    (urlparse(live_url).hostname or "").lower().removeprefix("www.")
                )
                task_context.invalidate_browser_elements(conv_id, live_url, title)
                task_context.update_context(
                    conv_id,
                    active_app="Google Chrome"
                    if bname == "chrome"
                    else "Microsoft Edge",
                    active_hwnd=hwnd,
                    active_browser=bname,
                    browser_mode="native_uia",
                    current_site=host_p,
                    current_url=live_url,
                    current_tab=title,
                    current_query="",
                    last_results=[],
                    last_target="",
                    last_selected_index=0,
                    selected_container="",
                    pending_actions=[],
                    current_task=f"Browsing {host_p or raw_url}",
                )
                return f"Opened {live_url or host_p} ({title}) in {'Chrome' if bname == 'chrome' else 'Microsoft Edge'}."
            else:
                url = s_url

        try:
            live_url, title = _navigate_address_bar(hwnd, url)
        except Exception:
            time.sleep(0.35)
            live_url, title = _navigate_address_bar(hwnd, url)
        # Never accept a stale search query URL when the user asked to open a homepage/website directly.
        if _is_stale_search_for_root(url, live_url):
            time.sleep(0.2)
            live_url, title = _navigate_address_bar(hwnd, url)
        if "classroom.google.com" in (live_url or url).lower() or (
            is_classroom_target and "accounts.google.com" in (live_url or "").lower()
        ):
            # Give Classroom SPA up to 1.5s to render initial course cards / account header
            wait_dl = time.monotonic() + 1.5
            with auto.UIAutomationInitializerInThread():
                wctrl_c = auto.ControlFromHandle(hwnd)
                while time.monotonic() < wait_dl and wctrl_c is not None:
                    docs_c = _walk_document_items(wctrl_c, max_items=35)
                    if len(docs_c) >= 6:
                        break
                    time.sleep(0.35)
            if is_classroom_target and cls_res is not None:
                pref_email = str(cls_res.get("preferred_email") or "").strip()
                with auto.UIAutomationInitializerInThread():
                    wctrl_v = auto.ControlFromHandle(hwnd)
                    docs_v = (
                        _walk_document_items(wctrl_v, max_items=100)
                        if wctrl_v is not None
                        else []
                    )
                    vis_v = (
                        _walk_visible_text(wctrl_v, max_chars=1200)
                        if wctrl_v is not None
                        else ""
                    )
                acct_state = detect_active_google_account(
                    docs_v, url=live_url or url, title=title, visible_text=vis_v
                )
                # Handle AccountChooser page automatically by selecting Karunya account (never personal Gmail)
                if "accounts.google.com" in (live_url or "").lower() and acct_state.get(
                    "accounts_on_page"
                ):
                    kar_entry = next(
                        (
                            a
                            for a in acct_state["accounts_on_page"]
                            if (
                                pref_email
                                and pref_email.lower()
                                in str(a.get("name") or "").lower()
                            )
                            or any(
                                f"@{d}" in str(a.get("name") or "").lower()
                                for d in _INSTITUTIONAL_DOMAINS
                            )
                        ),
                        None,
                    )
                    if kar_entry and kar_entry.get("x") and kar_entry.get("y"):
                        desktop_control.click_at(
                            int(kar_entry["x"]), int(kar_entry["y"])
                        )
                        time.sleep(1.6)
                        ver_sw = desktop_bridge.verify_window(hwnd)
                        title = ver_sw.get("title") or title
                        with auto.UIAutomationInitializerInThread():
                            wctrl_v = auto.ControlFromHandle(hwnd)
                            live_url = (
                                _read_address_bar(wctrl_v)
                                if wctrl_v is not None
                                else live_url
                            )
                            docs_v = (
                                _walk_document_items(wctrl_v, max_items=100)
                                if wctrl_v is not None
                                else []
                            )
                            vis_v = (
                                _walk_visible_text(wctrl_v, max_chars=1200)
                                if wctrl_v is not None
                                else ""
                            )
                        acct_state = detect_active_google_account(
                            docs_v, url=live_url or url, title=title, visible_text=vis_v
                        )
                # If Classroom still loaded under personal Gmail or a non-institutional email, switch via AccountChooser -> Karunya!
                if acct_state.get("personal") or (
                    acct_state.get("email") and not acct_state.get("institutional")
                ):
                    if pref_email:
                        sw_url = (
                            "https://accounts.google.com/AccountChooser?continue="
                            + quote_plus("https://classroom.google.com/")
                            + f"&Email={quote_plus(pref_email)}"
                        )
                        live_url, title = _navigate_address_bar(hwnd, sw_url)
                        time.sleep(1.4)
                        with auto.UIAutomationInitializerInThread():
                            wctrl_v = auto.ControlFromHandle(hwnd)
                            docs_v = (
                                _walk_document_items(wctrl_v, max_items=100)
                                if wctrl_v is not None
                                else []
                            )
                            vis_v = (
                                _walk_visible_text(wctrl_v, max_chars=1200)
                                if wctrl_v is not None
                                else ""
                            )
                        acct_state = detect_active_google_account(
                            docs_v, url=live_url or url, title=title, visible_text=vis_v
                        )
                        if "accounts.google.com" in (
                            live_url or ""
                        ).lower() and acct_state.get("accounts_on_page"):
                            kar_entry = next(
                                (
                                    a
                                    for a in acct_state["accounts_on_page"]
                                    if pref_email.lower()
                                    in str(a.get("name") or "").lower()
                                    or any(
                                        f"@{d}" in str(a.get("name") or "").lower()
                                        for d in _INSTITUTIONAL_DOMAINS
                                    )
                                ),
                                None,
                            )
                            if kar_entry and kar_entry.get("x") and kar_entry.get("y"):
                                desktop_control.click_at(
                                    int(kar_entry["x"]), int(kar_entry["y"])
                                )
                                time.sleep(1.6)
                                ver_sw2 = desktop_bridge.verify_window(hwnd)
                                title = ver_sw2.get("title") or title
                                with auto.UIAutomationInitializerInThread():
                                    wctrl_v = auto.ControlFromHandle(hwnd)
                                    live_url = (
                                        _read_address_bar(wctrl_v)
                                        if wctrl_v is not None
                                        else live_url
                                    )
                                    docs_v = (
                                        _walk_document_items(wctrl_v, max_items=100)
                                        if wctrl_v is not None
                                        else []
                                    )
                                    vis_v = (
                                        _walk_visible_text(wctrl_v, max_chars=1200)
                                        if wctrl_v is not None
                                        else ""
                                    )
                                acct_state = detect_active_google_account(
                                    docs_v,
                                    url=live_url or url,
                                    title=title,
                                    visible_text=vis_v,
                                )
                if (
                    acct_state.get("auth_required")
                    or "accounts.google.com" in (live_url or "").lower()
                ):
                    task_context.update_context(
                        conv_id,
                        active_browser=bname,
                        active_hwnd=hwnd,
                        current_url=live_url,
                        current_tab=title,
                        active_account="",
                        preferred_account=pref_email,
                        account_verified=False,
                        auth_required=True,
                        pending_actions=[
                            "Complete Karunya Google sign-in and resume Classroom"
                        ],
                    )
                    return (
                        f"Your Karunya University Google account{f' ({pref_email})' if pref_email else ''} needs authentication in Chrome. "
                        "Please complete Google sign-in manually, then tell me to continue."
                    )
                if acct_state.get("personal") or (
                    acct_state.get("email") and not acct_state.get("institutional")
                ):
                    task_context.update_context(
                        conv_id,
                        active_browser=bname,
                        active_hwnd=hwnd,
                        current_url=live_url,
                        current_tab=title,
                        active_account=acct_state.get("email", ""),
                        preferred_account=pref_email,
                        account_verified=False,
                        auth_required=True,
                        pending_actions=[
                            f"Switch Chrome to Karunya account ({pref_email}) and resume Classroom"
                        ],
                    )
                    return (
                        f"Classroom opened under your personal Google account ({acct_state.get('email')}) instead of your Karunya account"
                        f"{f' ({pref_email})' if pref_email else ''}. Please sign in to or select your Karunya account in Chrome, then tell me to continue."
                    )
                verified_email = acct_state.get("email") or pref_email
                courses_cls = list(acct_state.get("courses") or [])
                if verified_email and is_institutional_email(verified_email):
                    try:
                        save_preferred_classroom_account(
                            preferred_email=verified_email,
                            preferred_profile=str(
                                cls_res.get("preferred_profile") or ""
                            ),
                            personal_email=str(cls_res.get("personal_email") or ""),
                        )
                    except Exception:
                        pass
                task_context.invalidate_browser_elements(conv_id, live_url, title)
                task_context.update_context(
                    conv_id,
                    active_app="Google Chrome"
                    if bname == "chrome"
                    else "Microsoft Edge",
                    active_hwnd=hwnd,
                    active_browser=bname,
                    browser_mode="native_uia",
                    current_site="classroom.google.com",
                    current_url=live_url,
                    current_tab=title,
                    active_account=verified_email,
                    preferred_account=pref_email or verified_email,
                    account_verified=bool(
                        verified_email and is_institutional_email(verified_email)
                    )
                    or "classroom.google.com" in (live_url or "").lower(),
                    auth_required=False,
                    selected_container="course_list" if courses_cls else "",
                    list_items=courses_cls[:15],
                    list_signature=f"{live_url}|{title}",
                    current_query="",
                    last_results=[],
                    last_target="",
                    pending_actions=[],
                    current_task="Browsing Karunya Google Classroom",
                )
                acct_tag = f" ({verified_email})" if verified_email else ""
                cls_note = (
                    f" with {len(courses_cls)} classes visible" if courses_cls else ""
                )
                b_label_c = "Chrome" if bname == "chrome" else "Microsoft Edge"
                return f"Opened {live_url or 'https://classroom.google.com'} (Google Classroom) under your Karunya account{acct_tag}{cls_note} in {b_label_c}."
        host = (urlparse(live_url or url).hostname or "").lower().removeprefix("www.")
        target_host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        nav_verified = (
            bool(live_url or title)
            and not _is_stale_search_for_root(url, live_url)
            and (
                not target_host
                or target_host in (live_url or "").lower()
                or target_host.split(".")[0] in (title or "").lower()
            )
        )
        task_context.invalidate_browser_elements(conv_id, live_url, title)
        accounts: list[dict[str, Any]] = []
        if "account" in (live_url or url).lower() or "account" in (title or "").lower():
            time.sleep(0.5)
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                docs = (
                    _walk_document_items(wctrl, max_items=90)
                    if wctrl is not None
                    else []
                )
            accounts = extract_account_list(docs, url=live_url or url, title=title)
        sig = f"{live_url}|{title}"
        action_res = task_context.make_action_result(
            requested_action="open_site",
            target_description=raw_url,
            target_identification=live_url or title or url,
            execution_status="executed",
            verification_status="verified" if nav_verified else "failed",
            failure_reason=""
            if nav_verified
            else f"Browser ended on {live_url or title} instead of {url}.",
            verified=nav_verified,
            after_url=live_url,
            after_title=title,
        )
        task_context.update_context(
            conv_id,
            active_app="Google Chrome" if bname == "chrome" else "Microsoft Edge",
            active_hwnd=hwnd,
            active_browser=bname,
            browser_mode="native_uia",
            current_site=host,
            current_url=live_url,
            current_tab=title,
            current_query="",
            last_results=[],
            last_target="",
            last_selected_index=0,
            selected_container="account_list" if accounts else "",
            list_items=accounts[:15],
            list_signature=sig,
            pending_actions=[],
            last_action_result=action_res,
            current_task=f"Browsing {host or url}",
        )
        b_label = "Chrome" if bname == "chrome" else "Microsoft Edge"
        if not nav_verified:
            return f"Failed to verify {url} in {b_label}: current page is {live_url or title}."
        if accounts:
            return f"Opened accounts ({len(accounts)} found) in {b_label}."
        return (
            f"Opened {live_url or host or url} ({title}) in {b_label}."
            if title
            else f"Opened {live_url or host or url} in {b_label}."
        )

    if name == "native_browser_tab":
        if not args.get("action") and args.get("target"):
            return run(
                "native_pick_result",
                {"target": args["target"], "conv_id": conv_id},
                said,
            )
        act = str(args.get("action") or "new").lower().strip()
        hwnd, bname, title = _ensure_browser(pref_browser, conv_id)
        if not hwnd:
            return "No visible Chrome or Edge window found."
        desktop_control.focus(hwnd)
        time.sleep(0.1)
        b_label = "Chrome" if bname == "chrome" else "Microsoft Edge"
        if act == "new":
            desktop_control.press("ctrl+t")
            time.sleep(0.2)
            url_arg = _normalize_url(str(args.get("url") or ""))
            if url_arg:
                live_url, title = _navigate_address_bar(hwnd, url_arg)
                if _is_stale_search_for_root(url_arg, live_url):
                    live_url, title = _navigate_address_bar(hwnd, url_arg)
                host = (
                    (urlparse(live_url or url_arg).hostname or "")
                    .lower()
                    .removeprefix("www.")
                )
                task_context.invalidate_browser_elements(conv_id, live_url, title)
                task_context.update_context(
                    conv_id,
                    current_site=host,
                    current_url=live_url,
                    current_tab=title,
                    current_query="",
                    last_results=[],
                    last_target="",
                    selected_container="",
                )
                return (
                    f"Opened a new tab at {live_url or host} ({title}) in {b_label}."
                    if title
                    else f"Opened a new tab at {host} in {b_label}."
                )
            task_context.update_context(
                conv_id,
                current_site="",
                current_url="",
                current_query="",
                last_results=[],
                last_target="",
                selected_container="",
            )
            return f"Opened a new tab in {b_label}."
        if act == "close":
            desktop_control.press("ctrl+w")
            time.sleep(0.35)
            ver = desktop_bridge.verify_window(hwnd)
            new_title = ver.get("title") or ""
            task_context.update_context(conv_id, current_tab=new_title)
            return f"Closed the tab in {b_label}." + (
                f" Active tab: {new_title}." if new_title else ""
            )
        if act in {"next", "switch", "prev", "previous"}:
            desktop_control.press(
                "ctrl+shift+tab" if act in {"prev", "previous"} else "ctrl+tab"
            )
            time.sleep(0.25)
            ver = desktop_bridge.verify_window(hwnd)
            new_title = ver.get("title") or ""
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                new_url = _read_address_bar(wctrl) if wctrl is not None else ""
            task_context.invalidate_browser_elements(conv_id, new_url, new_title)
            task_context.update_context(
                conv_id, current_tab=new_title, current_url=new_url
            )
            dir_lbl = "previous" if act in {"prev", "previous"} else "next"
            return (
                f"Switched to {dir_lbl} tab in {b_label} ({new_title or 'active tab'})."
            )
        return f"Unsupported tab action: {act}."

    if name == "native_browser_search":
        query = str(
            args.get("query")
            or args.get("text")
            or args.get("q")
            or args.get("topic")
            or ""
        ).strip()
        if not query:
            return "What should I search for?"
        site = str(args.get("site") or "").lower().strip()
        hwnd, bname, title = _ensure_browser(pref_browser, conv_id)
        if not hwnd:
            return "Could not open Chrome or Microsoft Edge."
        b_label = "Chrome" if bname == "chrome" else "Microsoft Edge"
        with auto.UIAutomationInitializerInThread():
            wctrl = auto.ControlFromHandle(hwnd)
            prev_url = _read_address_bar(wctrl) if wctrl is not None else ""

        use_youtube = "youtube" in site or (not site and "youtube" in said.lower())
        target_url = (
            f"https://www.youtube.com/results?search_query={quote_plus(query)}"
            if use_youtube
            else f"https://www.google.com/search?q={quote_plus(query)}"
        )

        # If YouTube is already active in this tab, prefer typing cleanly into YouTube's search input!
        typed_via_dom = False
        if use_youtube and "youtube" in title.lower():
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                if wctrl is not None:
                    items = _walk_document_items(wctrl, max_items=60)
                    sbox = next(
                        (
                            it
                            for it in items
                            if it["type"] in {"Edit", "ComboBox"}
                            and "search" in it["name"].lower()
                            and "address" not in it["name"].lower()
                            and "voice" not in it["name"].lower()
                        ),
                        None,
                    )
                    if sbox is not None:
                        desktop_control.focus(hwnd)
                        desktop_control.click_at(sbox["x"], sbox["y"])
                        time.sleep(0.1)
                        desktop_control.press("ctrl+a")
                        desktop_control.type_text(query)
                        desktop_control.press("enter")
                        typed_via_dom = True

        if not typed_via_dom:
            live_url, title = _navigate_address_bar(hwnd, target_url)
        else:
            live_url, title = "", desktop_bridge.verify_window(hwnd).get("title") or ""

        live_url, title, docs = _wait_after_search(hwnd, query, prev_url=prev_url)
        site_name = "youtube.com" if use_youtube else "google.com"
        ranked_hits = _rank_video_results(
            docs,
            query,
            url=live_url or target_url,
            kind="video" if use_youtube else "result",
        )
        top_hit = ranked_hits[0] if ranked_hits else None
        task_context.update_context(
            conv_id,
            active_app="Google Chrome" if bname == "chrome" else "Microsoft Edge",
            active_hwnd=hwnd,
            active_browser=bname,
            browser_mode="native_uia",
            current_site=site_name,
            current_url=live_url or target_url,
            current_query=query,
            last_results=ranked_hits[:10],
            current_tab=title,
            current_task=f"Searched {site_name} for {query}",
        )
        top_note = f" First result: {top_hit['name'][:90]}." if top_hit else ""
        return f"Search results for '{query}' on {site_name} are open in {b_label}.{top_note}"

    if name in {"native_play_media", "native_pick_result"}:
        kind = str(
            args.get("kind") or ("video" if name == "native_play_media" else "any")
        ).lower()
        target_name = str(args.get("target") or "").strip()
        relative = str(args.get("relative") or "").strip().lower()
        explicit_scope = str(args.get("scope") or "").strip().lower()
        query = str(
            args.get("query")
            or (
                ""
                if name == "native_pick_result" and not args.get("query")
                else ctx.get("current_query")
            )
            or ""
        ).strip()
        if (
            name == "native_pick_result"
            and not target_name
            and not query
            and args.get("index") is None
            and not relative
            and not explicit_scope
        ):
            return "Missing target for native_pick_result. Pass target='<item name>' or index=1."
        try:
            ordinal = int(args.get("index") or 1)
        except (TypeError, ValueError):
            ordinal = 1
        hwnd, bname, title = _ensure_browser(pref_browser, conv_id)
        if not hwnd:
            action_res = task_context.make_action_result(
                requested_action=name,
                target_description=target_name or query or f"#{ordinal}",
                execution_status="failed",
                verification_status="failed",
                failure_reason="Browser window unavailable.",
                verified=False,
            )
            task_context.update_context(conv_id, last_action_result=action_res)
            return "Could not find Chrome or Microsoft Edge."
        b_label = "Chrome" if bname == "chrome" else "Microsoft Edge"
        desktop_control.focus(hwnd)

        # 1. OBSERVE freshly before selecting (and invalidate cached refs if URL/title drifted)
        with auto.UIAutomationInitializerInThread():
            wctrl = auto.ControlFromHandle(hwnd)
            live_url = _read_address_bar(wctrl) if wctrl is not None else ""
            docs = (
                _walk_document_items(wctrl, max_items=150) if wctrl is not None else []
            )
        task_context.invalidate_browser_elements(conv_id, live_url, title)
        ctx = task_context.get_context(conv_id)

        # Case 1: Already on a watch page with no ordinal pick -> play/resume
        play_btn = next(
            (
                d
                for d in docs
                if d["type"] == "Button"
                and re.match(r"^play(\b|\s*\()", d["name"], re.I)
            ),
            None,
        )
        pause_btn = next(
            (
                d
                for d in docs
                if d["type"] == "Button"
                and re.match(r"^pause(\b|\s*\()", d["name"], re.I)
            ),
            None,
        )
        if (
            name == "native_play_media"
            and ordinal == 1
            and not target_name
            and "watch?v=" in live_url.lower()
            and (pause_btn or play_btn)
        ):
            if pause_btn:
                res = task_context.make_action_result(
                    requested_action="play_media",
                    target_description="active video",
                    target_identification=title,
                    execution_status="already_active",
                    verification_status="verified",
                    verified=True,
                    before_url=live_url,
                    after_url=live_url,
                    before_title=title,
                    after_title=title,
                )
                task_context.update_context(
                    conv_id,
                    media_state="playing",
                    current_url=live_url,
                    current_tab=title,
                    last_action_result=res,
                )
                return f"Playback is active in {b_label}."
            desktop_control.click_at(play_btn["x"], play_btn["y"])
            time.sleep(0.5)
            res = task_context.make_action_result(
                requested_action="play_media",
                target_description="play button",
                target_identification=play_btn["name"],
                execution_status="executed",
                verification_status="verified",
                verified=True,
                before_url=live_url,
                after_url=live_url,
                before_title=title,
                after_title=title,
            )
            task_context.update_context(
                conv_id,
                media_state="playing",
                current_url=live_url,
                current_tab=title,
                last_action_result=res,
            )
            return "Playing."

        # Infer active container scope cleanly (explicit video/result kind never gets hijacked by an account badge)
        inferred_scope = explicit_scope or ("account" if kind == "account" else "")
        if not inferred_scope:
            if kind == "video" or "youtube.com" in (live_url or "").lower():
                inferred_scope = "video"
            elif kind == "result":
                inferred_scope = "result"
            else:
                prev_c = str(ctx.get("selected_container") or "")
                if prev_c == "account_list" or extract_account_list(
                    docs, url=live_url, title=title
                ):
                    inferred_scope = "account"
                elif prev_c == "course_list":
                    inferred_scope = "course"
                else:
                    inferred_scope = "any"

        # 2. IDENTIFY target deterministically
        target: dict[str, Any] | None = None
        ranked: list[dict[str, Any]] = []
        id_reason = ""
        named_query = target_name or (
            query
            if query
            and re.search(
                r"\b(assignment|classwork|view\s+instructions|course|account|notes|\.pdf)\b",
                query,
                re.I,
            )
            else ""
        )
        if named_query:
            mres = match_named_target(docs, named_query, scope=inferred_scope)
            if mres["status"] == "ambiguous":
                cands = mres["candidates"]
                opts = ", ".join(str(c.get("name") or "")[:50] for c in cands[:3])
                action_res = task_context.make_action_result(
                    requested_action=name,
                    target_description=named_query,
                    execution_status="clarification_needed",
                    verification_status="unverified",
                    failure_reason=mres["reason"],
                    verified=False,
                    before_url=live_url,
                    before_title=title,
                )
                task_context.update_context(conv_id, last_action_result=action_res)
                return f"Multiple matches found: {opts}. Which one do you want?"
            if mres["status"] == "unique":
                target = mres["target"]
                id_reason = mres["reason"]
            else:
                id_reason = mres["reason"]
        if target is None and not target_name and not named_query:
            sel = select_ordinal_from_container(
                docs,
                index=ordinal,
                scope=inferred_scope,
                query=query,
                url=live_url or ctx.get("current_url", ""),
                title=title,
                last_selected_index=int(ctx.get("last_selected_index") or 0),
                relative=relative,
            )
            ranked = sel.get("items") or []
            target = sel.get("target")
            id_reason = sel.get("reason") or ""

        # If YouTube search was implied by query, run it first
        if (
            target is None
            and not target_name
            and query
            and (
                "youtube.com" in (live_url or "").lower() or "youtube" in title.lower()
            )
        ):
            if (
                "results?search_query=" not in (live_url or "").lower()
                or query.lower() not in (live_url or "").lower()
            ):
                run(
                    "native_browser_search",
                    {"query": query, "site": "youtube.com", "conv_id": conv_id},
                    said,
                )
                with auto.UIAutomationInitializerInThread():
                    wctrl = auto.ControlFromHandle(hwnd)
                    live_url = _read_address_bar(wctrl) if wctrl is not None else ""
                    docs = (
                        _walk_document_items(wctrl, max_items=150)
                        if wctrl is not None
                        else []
                    )
                sel = select_ordinal_from_container(
                    docs, index=ordinal, scope=inferred_scope, query=query, url=live_url
                )
                ranked = sel.get("items") or []
                target = sel.get("target")

        # Scroll & re-observe if below the fold (only for non-account lists or multi-item lists)
        scroll_tries = 0
        while target is None and scroll_tries < 3 and inferred_scope != "account":
            if not ranked and scroll_tries == 0:
                time.sleep(0.7)
            else:
                desktop_control.scroll_mouse("down", 8)
                time.sleep(0.6)
            scroll_tries += 1
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                live_url = _read_address_bar(wctrl) if wctrl is not None else live_url
                docs = (
                    _walk_document_items(wctrl, max_items=150)
                    if wctrl is not None
                    else []
                )
            if target_name:
                mres = match_named_target(docs, target_name, scope=inferred_scope)
                if mres["status"] == "unique":
                    target = mres["target"]
                    id_reason = mres["reason"]
                    break
            else:
                sel = select_ordinal_from_container(
                    docs,
                    index=ordinal,
                    scope=inferred_scope,
                    query=query,
                    url=live_url or ctx.get("current_url", ""),
                    title=title,
                    last_selected_index=int(ctx.get("last_selected_index") or 0),
                    relative=relative,
                )
                ranked = sel.get("items") or []
                target = sel.get("target")
                id_reason = sel.get("reason") or ""

        # Priority 4: Screenshot/OCR fallback for styled SPA cards (e.g. Google Classroom course titles)
        if target is None and target_name:
            clean_ocr = re.sub(
                r"\s+(?:class|course|card|tab|link|assignment|item|button)$",
                "",
                target_name,
                flags=re.I,
            ).strip()
            for candidate_q in (
                [target_name, clean_ocr]
                if clean_ocr and clean_ocr != target_name
                else [target_name]
            ):
                hit = vision_control.find_on_screen(candidate_q, mode="active_window")
                if hit.get("found") and int(hit.get("y", 0)) >= 140:
                    hname = str(hit.get("name") or candidate_q)
                    if hname.lower() not in (
                        _ACCESSIBILITY_SKIP_NAMES | _BROWSER_CHROME_BUTTONS
                    ):
                        target = {
                            "name": hname,
                            "type": hit.get("type", "Text"),
                            "x": int(hit["x"]),
                            "y": int(hit["y"]),
                            "w": 120,
                            "h": 30,
                            "visible": True,
                            "enabled": True,
                        }
                        id_reason = (
                            f"Found via {hit.get('source', 'ocr')} visual grounding."
                        )
                        break

        # 3. VALIDATE before clicking (visible + enabled; never guess if missing)
        if (
            target is None
            or not target.get("visible", True)
            or not target.get("enabled", True)
        ):
            fail_msg = (
                "I couldn't find that account."
                if inferred_scope == "account" and not target_name
                else (
                    id_reason
                    or f"Couldn't find '{target_name or query or f'item #{ordinal}'}'."
                )
            )
            action_res = task_context.make_action_result(
                requested_action=name,
                target_description=target_name
                or query
                or f"{inferred_scope} #{ordinal}",
                execution_status="not_found",
                verification_status="failed",
                failure_reason=id_reason or fail_msg,
                verified=False,
                before_url=live_url,
                before_title=title,
            )
            task_context.update_context(
                conv_id,
                selected_container=f"{inferred_scope}_list"
                if inferred_scope in {"account", "course"} and ranked
                else (
                    "search_results" if ranked else ctx.get("selected_container", "")
                ),
                list_items=ranked[:15],
                list_signature=f"{live_url}|{title}",
                last_action_result=action_res,
            )
            return fail_msg

        # 4. EXECUTE click on validated target coordinates
        # If target sits inside a collapsed left rail (e.g. Classroom Main Menu x < 100 sharing To-do's clipped rect),
        # expand the drawer first and re-measure its actual unclipped position.
        if (
            target_name
            and target.get("type") == "MenuItem"
            and int(target.get("x", 0)) < 100
        ):
            menu_btn = next(
                (
                    d
                    for d in docs
                    if str(d.get("name") or "").strip().lower() == "main menu"
                ),
                None,
            )
            if menu_btn is not None:
                desktop_control.click_at(int(menu_btn["x"]), int(menu_btn["y"]))
                time.sleep(0.45)
                with auto.UIAutomationInitializerInThread():
                    wctrl = auto.ControlFromHandle(hwnd)
                    exp_docs = (
                        _walk_document_items(wctrl, max_items=150)
                        if wctrl is not None
                        else []
                    )
                m_exp = match_named_target(exp_docs, target_name, scope=inferred_scope)
                if m_exp["status"] == "unique" and m_exp["target"] is not None:
                    target = m_exp["target"]
                    docs = exp_docs

        clicked_label = str(target.get("name") or "")
        if re.search(
            r"\b(turn\s+in|submit|hand\s+in|mark\s+as\s+done)\b",
            f"{clicked_label} {target_name}",
            re.I,
        ) and not args.get("confirmed"):
            click_x_cf = (
                int(target["left"]) + min(95, max(24, int(target.get("w", 0)) // 3))
                if target.get("left") and int(target.get("w", 0)) >= 280
                else int(target["x"])
            )
            click_y_cf = (
                int(target["top"])
                + min(int(target["h"]) - 10, max(14, (int(target["h"]) * 2) // 3))
                if target.get("top") and int(target.get("h", 0)) >= 55
                else int(target["y"])
            )
            return {
                "confirm": f"I'm about to click '{clicked_label or target_name}' in {b_label} to submit. Say yes to submit, or cancel.",
                "action": "native_submit_click",
                "args": {
                    "x": click_x_cf,
                    "y": click_y_cf,
                    "label": clicked_label or target_name,
                    "conv_id": conv_id,
                    "hwnd": hwnd,
                },
            }
        click_x = (
            int(target["left"]) + min(95, max(24, int(target.get("w", 0)) // 3))
            if target.get("left") and int(target.get("w", 0)) >= 280
            else int(target["x"])
        )
        click_y = (
            int(target["top"])
            + min(int(target["h"]) - 10, max(14, (int(target["h"]) * 2) // 3))
            if target.get("top") and int(target.get("h", 0)) >= 55
            else int(target["y"])
        )
        desktop_control.click_at(click_x, click_y)

        # 5. WAIT & 6. VERIFY actual UI/URL/title/container transition
        deadline = time.monotonic() + 5.0
        new_url = live_url
        new_title = title
        watch_docs: list[dict[str, Any]] = []
        navigated = False
        state_changed = False
        with auto.UIAutomationInitializerInThread():
            wctrl = auto.ControlFromHandle(hwnd)
            while time.monotonic() < deadline:
                ver = desktop_bridge.verify_window(hwnd)
                new_title = ver.get("title") or ""
                if wctrl is not None:
                    new_url = _read_address_bar(wctrl)
                url_changed = bool(new_url and live_url and new_url != live_url)
                title_changed = bool(new_title and title and new_title != title)
                if "watch?v=" in new_url.lower() or url_changed or title_changed:
                    navigated = True
                    state_changed = True
                    time.sleep(0.6)
                    if wctrl is not None:
                        watch_docs = _walk_document_items(wctrl, max_items=90)
                    break
                time.sleep(0.3)

        if not navigated and str(target.get("url") or "").startswith(
            ("http://", "https://")
        ):
            new_url, new_title = _navigate_address_bar(hwnd, str(target["url"]))
            navigated = bool(
                (new_url and new_url != live_url) or (new_title and new_title != title)
            )
            state_changed = navigated
            if navigated:
                time.sleep(0.6)
                with auto.UIAutomationInitializerInThread():
                    wctrl = auto.ControlFromHandle(hwnd)
                    if wctrl is not None:
                        watch_docs = _walk_document_items(wctrl, max_items=90)

        if not state_changed:
            # Check DOM-level transition (e.g. account chooser dismissed or Classroom accordion expanded)
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                post_docs = (
                    _walk_document_items(wctrl, max_items=90)
                    if wctrl is not None
                    else []
                )
            prev_names = {str(d.get("name") or "") for d in docs[:60]}
            if inferred_scope == "account":
                post_accts = extract_account_list(
                    post_docs, url=new_url, title=new_title
                )
                has_pw = any(
                    d.get("password")
                    or (
                        d.get("type") == "Edit"
                        and "password" in str(d.get("name") or "").lower()
                    )
                    for d in post_docs
                )
                if has_pw or (len(post_accts) < len(ranked)):
                    state_changed = True
            elif post_docs and (
                len(post_docs) != len(docs)
                or any(
                    str(d.get("name") or "") not in prev_names for d in post_docs[:60]
                )
            ):
                state_changed = True
            watch_docs = watch_docs or post_docs

        # YouTube video playback check
        if (
            name == "native_play_media"
            or "youtube.com" in (new_url or live_url).lower()
        ):
            pause_after = next(
                (
                    d
                    for d in watch_docs
                    if d["type"] == "Button"
                    and re.match(r"^pause(\b|\s*\()", d["name"], re.I)
                ),
                None,
            )
            play_after = next(
                (
                    d
                    for d in watch_docs
                    if d["type"] == "Button"
                    and re.match(r"^play(\b|\s*\()", d["name"], re.I)
                ),
                None,
            )
            if play_after and not pause_after:
                desktop_control.click_at(play_after["x"], play_after["y"])
                time.sleep(0.4)
                with auto.UIAutomationInitializerInThread():
                    wctrl = auto.ControlFromHandle(hwnd)
                    watch_docs = (
                        _walk_document_items(wctrl, max_items=80)
                        if wctrl is not None
                        else []
                    )
                pause_after = next(
                    (
                        d
                        for d in watch_docs
                        if d["type"] == "Button"
                        and re.match(r"^pause(\b|\s*\()", d["name"], re.I)
                    ),
                    None,
                )
            yt_verified = "watch?v=" in (new_url or "").lower() or (
                navigated and "youtube" in (new_title or "").lower()
            )
            action_res = task_context.make_action_result(
                requested_action=name,
                target_description=target_name or query or f"video #{ordinal}",
                target_identification=clicked_label[:120],
                execution_status="executed",
                verification_status="verified" if yt_verified else "failed",
                failure_reason=""
                if yt_verified
                else "Watch page did not load after click.",
                verified=yt_verified,
                before_url=live_url,
                after_url=new_url or live_url,
                before_title=title,
                after_title=new_title or title,
            )
            if yt_verified:
                task_context.invalidate_browser_elements(
                    conv_id, new_url or live_url, new_title or title
                )
            task_context.update_context(
                conv_id,
                current_url=new_url or live_url,
                current_tab=new_title or title,
                media_state="playing"
                if pause_after
                else ("paused" if play_after else ("playing" if yt_verified else "")),
                last_action_result=action_res,
                current_task=f"Playing {new_title or clicked_label}"
                if yt_verified
                else ctx.get("current_task", ""),
            )
            if yt_verified:
                return f"Playing {clicked_label[:60]}." if pause_after else "Opened."
            return f"Click not verified: '{clicked_label[:50]}' did not open a video."

        # 7. REPORT strictly from verification state (never claim success on unverified click)
        host_after = (
            (urlparse(new_url).hostname or "").lower().removeprefix("www.")
            if new_url
            else ""
        )
        action_res = task_context.make_action_result(
            requested_action=name,
            target_description=target_name or query or f"{inferred_scope} #{ordinal}",
            target_identification=clicked_label[:120],
            execution_status="executed",
            verification_status="verified" if state_changed else "failed",
            failure_reason=""
            if state_changed
            else "Page title, URL, and UI state did not change after click.",
            verified=state_changed,
            before_url=live_url,
            after_url=new_url or live_url,
            before_title=title,
            after_title=new_title or title,
        )
        if navigated:
            task_context.invalidate_browser_elements(
                conv_id, new_url or live_url, new_title or title
            )
        task_context.update_context(
            conv_id,
            current_url=new_url or live_url,
            current_tab=new_title or title,
            current_site=host_after or ctx.get("current_site", ""),
            last_selected_index=int(target.get("index") or ordinal or 0)
            if state_changed and not navigated
            else 0,
            last_action_result=action_res,
            current_task=f"Viewing {new_title or clicked_label}"
            if state_changed
            else ctx.get("current_task", ""),
        )
        if state_changed:
            return "Opened."
        return (
            f"Verification failed: clicked '{clicked_label[:60]}', but nothing changed."
        )

    if name == "native_media_control":
        act = str(args.get("action") or "pause").lower().strip()
        hwnd, bname, title = _ensure_browser(pref_browser, conv_id)
        if not hwnd:
            return "Could not find Chrome or Microsoft Edge."
        b_label = "Chrome" if bname == "chrome" else "Microsoft Edge"
        desktop_control.focus(hwnd)

        with auto.UIAutomationInitializerInThread():
            wctrl = auto.ControlFromHandle(hwnd)
            docs = (
                _walk_document_items(wctrl, max_items=80) if wctrl is not None else []
            )

        pause_btn = next(
            (
                d
                for d in docs
                if d["type"] == "Button"
                and re.match(r"^pause(\b|\s*\()", d["name"], re.I)
            ),
            None,
        )
        play_btn = next(
            (
                d
                for d in docs
                if d["type"] == "Button"
                and re.match(r"^play(\b|\s*\()", d["name"], re.I)
            ),
            None,
        )

        if act == "pause":
            if play_btn and not pause_btn:
                task_context.update_context(conv_id, media_state="paused")
                return f"Playback is already paused in {b_label}."
            if pause_btn:
                desktop_control.click_at(pause_btn["x"], pause_btn["y"])
            else:
                desktop_control.press("k")
            time.sleep(0.35)
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                after = (
                    _walk_document_items(wctrl, max_items=80)
                    if wctrl is not None
                    else []
                )
            now_play = any(
                d["type"] == "Button" and re.match(r"^play(\b|\s*\()", d["name"], re.I)
                for d in after
            )
            task_context.update_context(conv_id, media_state="paused")
            return (
                f"Paused playback in {b_label}."
                if (now_play or pause_btn is not None)
                else f"Sent pause shortcut to {b_label} ({title})."
            )

        if act in {"play", "resume"}:
            if pause_btn and not play_btn:
                task_context.update_context(conv_id, media_state="playing")
                return f"Playback is already running in {b_label}."
            if play_btn:
                desktop_control.click_at(play_btn["x"], play_btn["y"])
            else:
                desktop_control.press("k")
            time.sleep(0.35)
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                after = (
                    _walk_document_items(wctrl, max_items=80)
                    if wctrl is not None
                    else []
                )
            now_pause = any(
                d["type"] == "Button" and re.match(r"^pause(\b|\s*\()", d["name"], re.I)
                for d in after
            )
            task_context.update_context(conv_id, media_state="playing")
            return (
                f"Resumed playback in {b_label}."
                if (now_pause or play_btn is not None)
                else f"Sent play shortcut to {b_label} ({title})."
            )

        return f"Unsupported browser media action: {act}"

    if name == "native_browser_scroll":
        hwnd, bname, _ = _ensure_browser(pref_browser, conv_id)
        if not hwnd:
            return "Could not find Chrome or Microsoft Edge."
        desktop_control.focus(hwnd)
        direction = str(args.get("direction") or "down")
        amount = int(args.get("amount") or 5)
        desktop_control.scroll_mouse(direction, amount)
        return f"Scrolled {direction} in {'Chrome' if bname == 'chrome' else 'Microsoft Edge'}."

    if name == "native_browser_read":
        hwnd, bname, title = _ensure_browser(pref_browser, conv_id)
        if not hwnd:
            return "Could not find Chrome or Microsoft Edge."
        with auto.UIAutomationInitializerInThread():
            wctrl = auto.ControlFromHandle(hwnd)
            live_url = _read_address_bar(wctrl) if wctrl is not None else ""
            docs = (
                _walk_document_items(wctrl, max_items=160) if wctrl is not None else []
            )
            visible_text = (
                _walk_visible_text(wctrl, max_chars=2400) if wctrl is not None else ""
            )
        classified = classify_browser_elements(docs, url=live_url)
        accounts = extract_account_list(docs, url=live_url, title=title)
        ranked = _rank_video_results(docs, "", url=live_url)
        auth_req, auth_msg = _detect_auth_state(live_url, title, visible_text, accounts)
        if "who's using chrome" in (visible_text or "").lower():
            auth_req = True
            auth_msg = (
                auth_msg
                or "Chrome is asking which profile to use. Please select your profile or sign in."
            )
        ordered_cls = [
            *[
                d
                for d in classified
                if d["role"]
                not in {"accessibility_skip", "navigation_link", "browser_toolbar"}
                and int(d.get("x", 0)) >= 270
            ],
            *[
                d
                for d in classified
                if d["role"] != "accessibility_skip"
                and (
                    d["role"] in {"navigation_link", "browser_toolbar"}
                    or int(d.get("x", 0)) < 270
                )
            ],
        ]
        structured = [
            {
                "index": i,
                "uid": f"el_{i}",
                "role": d["role"],
                "container": d["container"],
                "parent_container": d.get("parent_container", "Document"),
                "name": d["name"],
                "text": d["name"],
                "url": d.get("url", ""),
                "type": d["type"],
                "visible": d.get("visible", True),
                "enabled": d.get("enabled", True),
                "x": d["x"],
                "y": d["y"],
                "bbox": [d["x"] - d["w"] // 2, d["y"] - d["h"] // 2, d["w"], d["h"]],
                "confidence": d["confidence"],
            }
            for i, d in enumerate(ordered_cls[:60], 1)
        ]
        sel_container = (
            "account_list" if accounts else ("search_results" if ranked else "")
        )
        sel_items = accounts[:15] if accounts else ranked[:15]
        task_context.invalidate_browser_elements(conv_id, live_url, title)
        task_context.update_context(
            conv_id,
            last_elements=structured,
            last_results=ranked[:10],
            selected_container=sel_container,
            list_items=sel_items,
            list_signature=f"{live_url}|{title}",
            current_url=live_url,
            current_tab=title,
        )
        main_c = [
            c
            for c in structured
            if c.get("role") not in {"navigation_link", "browser_toolbar"}
            and int(c.get("x", 0)) >= 270
        ]
        nav_c = [c for c in structured if c not in main_c]
        compact_controls = [
            {
                "uid": c["uid"],
                "index": c["index"],
                "type": c["type"],
                "name": str(c["name"])[:90],
            }
            for c in (main_c + nav_c)[:40]
        ]
        return {
            "browser_page": {
                "browser": bname,
                "title": title,
                "url": live_url,
                **(
                    {"auth_required": True, "auth_message": auth_msg}
                    if auth_req
                    else {}
                ),
                "selected_container": sel_container,
                **(
                    {
                        "accounts": [
                            {"index": a["index"], "name": a["name"]}
                            for a in accounts[:8]
                        ]
                    }
                    if accounts
                    else {}
                ),
                **({"visible_text": visible_text[:1800]} if visible_text else {}),
                "controls": compact_controls,
                "search_results": [
                    {
                        "index": r["index"],
                        "name": r["name"][:90],
                        "url": r.get("url", "")[:120],
                    }
                    for r in ranked[:8]
                ],
            }
        }

    if name == "native_browser_action":
        act = str(args.get("action") or "").lower().strip()
        hwnd, bname, title = _ensure_browser(pref_browser, conv_id)
        if not hwnd:
            return "Could not find Chrome or Microsoft Edge."
        b_label = "Chrome" if bname == "chrome" else "Microsoft Edge"
        desktop_control.focus(hwnd)

        if act == "change_account":
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                live_url = _read_address_bar(wctrl) if wctrl is not None else ""
                docs = (
                    _walk_document_items(wctrl, max_items=120)
                    if wctrl is not None
                    else []
                )
            accounts = extract_account_list(docs, url=live_url, title=title)
            if not accounts:
                # Try clicking Google / Classroom profile / Switch account button on active page
                acct_btn = next(
                    (
                        d
                        for d in docs
                        if re.search(
                            r"google account|switch account|choose an account|change account",
                            d["name"],
                            re.I,
                        )
                    ),
                    None,
                )
                if acct_btn is None:
                    hit = vision_control.find_on_screen(
                        "Google Account", mode="active_window"
                    )
                    if hit.get("found"):
                        acct_btn = {
                            "name": hit.get("name", "Google Account"),
                            "x": int(hit["x"]),
                            "y": int(hit["y"]),
                        }
                if acct_btn is not None:
                    desktop_control.click_at(acct_btn["x"], acct_btn["y"])
                    time.sleep(0.9)
                    with auto.UIAutomationInitializerInThread():
                        wctrl = auto.ControlFromHandle(hwnd)
                        live_url = (
                            _read_address_bar(wctrl) if wctrl is not None else live_url
                        )
                        docs = (
                            _walk_document_items(wctrl, max_items=120)
                            if wctrl is not None
                            else []
                        )
                    accounts = extract_account_list(docs, url=live_url, title=title)
            if not accounts:
                live_url, title = _navigate_address_bar(
                    hwnd, "https://accounts.google.com/AccountChooser"
                )
                time.sleep(0.7)
                with auto.UIAutomationInitializerInThread():
                    wctrl = auto.ControlFromHandle(hwnd)
                    docs = (
                        _walk_document_items(wctrl, max_items=120)
                        if wctrl is not None
                        else []
                    )
                accounts = extract_account_list(docs, url=live_url, title=title)
            task_context.update_context(
                conv_id,
                active_browser=bname,
                current_url=live_url,
                current_tab=title,
                selected_container="account_list" if accounts else "",
                list_items=accounts[:15],
                list_signature=f"{live_url}|{title}",
            )
            if len(accounts) > 1:
                opts = "; ".join(
                    f"{a['index']}: {a['name'][:45]}" for a in accounts[:5]
                )
                return f"Found {len(accounts)} accounts ({opts}). Which account should I use?"
            if len(accounts) == 1:
                return f"Account switcher opened ({accounts[0]['name'][:55]}). Which account would you like to use?"
            return "Opened account chooser, but no signed-in account entries were visible yet."

        if act in {"back", "forward"}:
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                old_url = _read_address_bar(wctrl) if wctrl is not None else ""
            desktop_control.press("alt+left" if act == "back" else "alt+right")
            deadline = time.monotonic() + 4.0
            new_title = title
            new_url = old_url
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                while time.monotonic() < deadline:
                    ver = desktop_bridge.verify_window(hwnd)
                    new_title = ver.get("title") or ""
                    if wctrl is not None:
                        new_url = _read_address_bar(wctrl)
                    if (new_url and old_url and new_url != old_url) or (
                        new_title and new_title != title
                    ):
                        time.sleep(0.5)
                        break
                    time.sleep(0.25)
                docs = (
                    _walk_document_items(wctrl, max_items=120)
                    if wctrl is not None
                    else []
                )
            ranked = _rank_video_results(
                docs, ctx.get("current_query", ""), url=new_url
            )
            host_back = (
                (urlparse(new_url).hostname or "").lower().removeprefix("www.")
                if new_url
                else ""
            )
            back_qs = parse_qs(urlparse(new_url).query) if new_url else {}
            back_query = (back_qs.get("q") or back_qs.get("search_query") or [""])[0]
            task_context.invalidate_browser_elements(conv_id, new_url, new_title)
            task_context.update_context(
                conv_id,
                current_url=new_url,
                current_tab=new_title,
                current_site=host_back or ctx.get("current_site", ""),
                current_query=back_query,
                last_results=ranked[:10] if back_query else [],
            )
            verb = "Went back." if act == "back" else "Went forward."
            return (
                f"{verb} ({new_title or new_url or b_label})"
                if (new_url != old_url or new_title != title)
                else f"Could not go {act} in {b_label}."
            )

        if act == "type_search":
            text = str(args.get("text") or args.get("query") or "").strip()
            if not text:
                return "What query should I type into the search box?"
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                live_url = _read_address_bar(wctrl) if wctrl is not None else ""
                docs = (
                    _walk_document_items(wctrl, max_items=120)
                    if wctrl is not None
                    else []
                )
            classified = classify_browser_elements(docs, url=live_url)
            sbox = next((d for d in classified if d["role"] == "search_field"), None)
            if sbox is None:
                # Fallback OCR lookup for "Search" before falling back to Address bar
                hit = vision_control.find_on_screen("Search", mode="active_window")
                if hit.get("found") and int(hit.get("y", 0)) > 140:
                    sbox = {
                        "name": hit.get("name", "Search"),
                        "x": int(hit["x"]),
                        "y": int(hit["y"]),
                    }
            if sbox is not None:
                desktop_control.click_at(sbox["x"], sbox["y"])
                time.sleep(0.15)
                desktop_control.press("ctrl+a")
                time.sleep(0.05)
                desktop_control.type_text(text)
                time.sleep(0.05)
                desktop_control.press("enter")
            else:
                return f"I couldn't find an in-page search box on {title or 'this page'} in {b_label}."
            live_url, title, docs = _wait_after_search(hwnd, text, prev_url=live_url)
            ranked = _rank_video_results(docs, text, url=live_url)
            host_s = (
                (urlparse(live_url).hostname or "").lower().removeprefix("www.")
                if live_url
                else ctx.get("current_site", "")
            )
            task_context.update_context(
                conv_id,
                current_url=live_url,
                current_tab=title,
                current_site=host_s,
                current_query=text,
                last_results=ranked[:10],
            )
            top_note = f" First result: {ranked[0]['name'][:90]}." if ranked else ""
            return f"Typed '{text}' into the {sbox['name']} box and verified results in {b_label} ({title}).{top_note}"

        if act == "comments":
            for _ in range(4):
                desktop_control.scroll_mouse("down", 6)
                time.sleep(0.35)
                with auto.UIAutomationInitializerInThread():
                    wctrl = auto.ControlFromHandle(hwnd)
                    docs = (
                        _walk_document_items(wctrl, max_items=90)
                        if wctrl is not None
                        else []
                    )
                hit = next(
                    (
                        d
                        for d in docs
                        if "comment" in d["name"].lower()
                        and d["type"] in {"Button", "Edit", "Hyperlink"}
                    ),
                    None,
                )
                if hit is not None:
                    return f"Scrolled to comments in {b_label} (visible control: {hit['name']})."
            return f"Scrolled down toward the comments section in {b_label} ({title})."

        if act == "subscribe":
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                docs = (
                    _walk_document_items(wctrl, max_items=100)
                    if wctrl is not None
                    else []
                )
            sub_btn = next(
                (
                    d
                    for d in docs
                    if d["type"] == "Button"
                    and re.match(r"^subscribe\b", d["name"], re.I)
                ),
                None,
            )
            already = next(
                (
                    d
                    for d in docs
                    if d["type"] == "Button"
                    and re.match(r"^subscribed\b", d["name"], re.I)
                ),
                None,
            )
            if already is not None:
                return f"This channel is already subscribed in {b_label} ({already['name']})."
            if sub_btn is None:
                return f"I couldn't find a Subscribe button on the current page in {b_label}."
            if not args.get("confirmed"):
                return {
                    "confirm": f"I'm about to click '{sub_btn['name']}' in {b_label}. Say yes to subscribe, or cancel.",
                    "action": "native_subscribe",
                    "args": {
                        "x": sub_btn["x"],
                        "y": sub_btn["y"],
                        "label": sub_btn["name"],
                        "conv_id": conv_id,
                    },
                }
            desktop_control.click_at(
                int(args.get("x") or sub_btn["x"]), int(args.get("y") or sub_btn["y"])
            )
            time.sleep(0.5)
            return f"Clicked '{sub_btn['name']}' in {b_label}."

        if act == "click":
            raw_target = str(
                args.get("target")
                or args.get("element")
                or args.get("name")
                or args.get("label")
                or args.get("text")
                or ""
            ).strip()
            target = raw_target.lower()
            if target in {
                "selected link",
                "focused link",
                "selected",
                "this link",
                "it",
            }:
                with auto.UIAutomationInitializerInThread():
                    wctrl = auto.ControlFromHandle(hwnd)
                    old_url = _read_address_bar(wctrl) if wctrl is not None else ""
                desktop_control.press("enter")
                time.sleep(0.5)
                ver = desktop_bridge.verify_window(hwnd)
                new_title = ver.get("title") or title
                with auto.UIAutomationInitializerInThread():
                    wctrl = auto.ControlFromHandle(hwnd)
                    new_url = _read_address_bar(wctrl) if wctrl is not None else old_url
                if (new_url and old_url and new_url != old_url) or (
                    new_title and new_title != title
                ):
                    task_context.update_context(
                        conv_id, current_url=new_url, current_tab=new_title
                    )
                    return f"Opened the selected link -> {new_title or new_url} in {b_label}."
                return f"Pressed Enter on the focused item in {b_label}, but no link navigation occurred. Tell me which link name or result number to open."
            ord_n = int(args.get("index") or 0)
            if not raw_target and ord_n <= 0:
                return f"Please specify which element or link in {b_label} to click."
            if raw_target and ord_n <= 0:
                return run(
                    "native_pick_result",
                    {"target": raw_target, "conv_id": conv_id},
                    said,
                )
            with auto.UIAutomationInitializerInThread():
                wctrl = auto.ControlFromHandle(hwnd)
                docs = (
                    _walk_document_items(wctrl, max_items=120)
                    if wctrl is not None
                    else []
                )
            matches = [d for d in docs if not target or target in d["name"].lower()]
            if ord_n >= 1 and ord_n <= len(matches):
                chosen = matches[ord_n - 1]
            elif matches:
                chosen = matches[0]
            else:
                return f"I couldn't find '{target or 'that element'}' in {b_label}."
            if re.search(
                r"\b(turn\s+in|submit|hand\s+in|mark\s+as\s+done)\b",
                str(chosen.get("name") or ""),
                re.I,
            ) and not args.get("confirmed"):
                return {
                    "confirm": f"I'm about to click '{chosen['name']}' in {b_label} to submit. Say yes to submit, or cancel.",
                    "action": "native_submit_click",
                    "args": {
                        "x": chosen["x"],
                        "y": chosen["y"],
                        "label": chosen["name"],
                        "conv_id": conv_id,
                        "hwnd": hwnd,
                    },
                }
            desktop_control.click_at(chosen["x"], chosen["y"])
            time.sleep(0.35)
            return f"Clicked '{chosen['name']}' in {b_label}."

        if act == "upload_file":
            from ultron.server import lms_submission

            fpath = str(
                args.get("file_path")
                or args.get("path")
                or task_context.get_context(conv_id).get("last_file")
                or ""
            ).strip()

            def _read_lms_for_upload() -> dict[str, Any]:
                with auto.UIAutomationInitializerInThread():
                    wc = auto.ControlFromHandle(hwnd)
                    live_u = _read_address_bar(wc) if wc is not None else ""
                    docs_u = (
                        _walk_document_items(wc, max_items=240)
                        if wc is not None
                        else []
                    )
                    vtxt_u = (
                        _walk_visible_text(wc, max_chars=3600) if wc is not None else ""
                    )
                ver_u = desktop_bridge.verify_window(hwnd)
                cur_t = ver_u.get("title") or title
                st = lms_submission.detect_lms_platform(live_u, cur_t, vtxt_u, docs_u)
                st["_controls"] = docs_u
                st["_visible_text"] = vtxt_u
                return st

            return lms_submission.upload_to_lms(
                hwnd,
                bname,
                conv_id,
                fpath,
                read_state_fn=_read_lms_for_upload,
                expected_course=str(args.get("course") or ""),
                expected_assignment=str(args.get("assignment") or ""),
                allow_duplicate=bool(args.get("allow_duplicate")),
                timeout_s=float(args.get("timeout_s") or 35.0),
            )

        if act == "inspect_submission":
            from ultron.server import lms_submission

            with auto.UIAutomationInitializerInThread():
                wc = auto.ControlFromHandle(hwnd)
                live_u = _read_address_bar(wc) if wc is not None else ""
                docs_u = (
                    _walk_document_items(wc, max_items=240) if wc is not None else []
                )
                vtxt_u = (
                    _walk_visible_text(wc, max_chars=3600) if wc is not None else ""
                )
            ver_u = desktop_bridge.verify_window(hwnd)
            cur_t = ver_u.get("title") or title
            st = lms_submission.detect_lms_platform(live_u, cur_t, vtxt_u, docs_u)
            task_context.update_context(
                conv_id,
                current_url=live_u,
                current_tab=cur_t,
                last_upload_platform=st["platform_label"],
                last_upload_course=st.get("course")
                or ctx.get("last_upload_course", ""),
                last_upload_assignment=st.get("assignment")
                or ctx.get("last_upload_assignment", ""),
            )
            return json.dumps(
                {
                    "platform": st["platform"],
                    "platform_label": st["platform_label"],
                    "course": st["course"],
                    "assignment": st["assignment"],
                    "status": st["status"],
                    "attachments": st["attachments"],
                    "has_submit_button": st["has_submit_button"],
                    "auth_required": st["auth_required"],
                    "is_assignment_page": st["is_assignment_page"],
                },
                ensure_ascii=False,
            )

        if act == "submit_assignment":
            from ultron.server import lms_submission

            def _read_lms_for_sub() -> dict[str, Any]:
                with auto.UIAutomationInitializerInThread():
                    wc = auto.ControlFromHandle(hwnd)
                    live_u = _read_address_bar(wc) if wc is not None else ""
                    docs_u = (
                        _walk_document_items(wc, max_items=240)
                        if wc is not None
                        else []
                    )
                    vtxt_u = (
                        _walk_visible_text(wc, max_chars=3600) if wc is not None else ""
                    )
                ver_u = desktop_bridge.verify_window(hwnd)
                cur_t = ver_u.get("title") or title
                st = lms_submission.detect_lms_platform(live_u, cur_t, vtxt_u, docs_u)
                st["_controls"] = docs_u
                st["_visible_text"] = vtxt_u
                return st

            if args.get("confirmed"):
                return lms_submission.execute_lms_submission(
                    hwnd, {"conv_id": conv_id, **args}, _read_lms_for_sub
                )
            ok_prep, prep_res = lms_submission.prepare_submission_confirmation(
                hwnd,
                bname,
                conv_id,
                _read_lms_for_sub,
                expected_file=str(args.get("file_path") or ""),
            )
            return prep_res

        return f"Unsupported browser action: {act}."

    return f"Unknown native_browser tool: {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    """Execute confirmed native browser actions such as YouTube subscription or assignment submission."""
    if action == "native_subscribe":
        res = run(
            "native_browser_action",
            {"action": "subscribe", "confirmed": True, **args},
            "",
        )
        return res if isinstance(res, str) else str(res)
    if action == "native_submit_click":
        from ultron.server import desktop_control, lms_submission

        conv_id = str(args.get("conv_id") or "voice")
        label = str(args.get("label") or "Turn in").strip()
        x = int(args.get("x") or 0)
        y = int(args.get("y") or 0)
        hwnd = int(args.get("hwnd") or 0)
        if not hwnd and not args.get("platform"):
            if x <= 0 and y <= 0:
                res = run(
                    "native_pick_result",
                    {"target": label, "confirmed": True, "conv_id": conv_id},
                    "",
                )
                return res if isinstance(res, str) else str(res)
            desktop_control.click_at(x, y)
            return f"Confirmed and clicked '{label}'."
        if not hwnd:
            hwnd, _bname, _title = _ensure_browser("", conv_id)
        if not hwnd or not desktop_bridge.verify_window(hwnd).get("exists"):
            if x <= 0 and y <= 0:
                res = run(
                    "native_pick_result",
                    {"target": label, "confirmed": True, "conv_id": conv_id},
                    "",
                )
                return res if isinstance(res, str) else str(res)
            desktop_control.click_at(x, y)
            return f"Confirmed and clicked '{label}'."
        import uiautomation as auto

        def _read_lms_exec() -> dict[str, Any]:
            with auto.UIAutomationInitializerInThread():
                wc = auto.ControlFromHandle(hwnd)
                live_u = _read_address_bar(wc) if wc is not None else ""
                docs_u = (
                    _walk_document_items(wc, max_items=240) if wc is not None else []
                )
                vtxt_u = (
                    _walk_visible_text(wc, max_chars=3600) if wc is not None else ""
                )
            ver_u = desktop_bridge.verify_window(hwnd)
            cur_t = ver_u.get("title") or ""
            st = lms_submission.detect_lms_platform(live_u, cur_t, vtxt_u, docs_u)
            st["_controls"] = docs_u
            st["_visible_text"] = vtxt_u
            return st

        return lms_submission.execute_lms_submission(hwnd, args, _read_lms_exec)
    return f"Unknown confirmed browser action: {action}"
