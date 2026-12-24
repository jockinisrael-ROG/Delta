"""Short-lived active-task and browser/desktop context memory per conversation.

Tracks the active application, visible HWND, active browser, current website,
active search query, media playback state, and verified action lifecycle status
(requested -> planned -> running -> succeeded | failed | cancelled) across voice
and text turns without letting stale webpage snippets hijack subsequent tasks.
"""

from __future__ import annotations

import threading
import time
from typing import Any

_LOCK = threading.Lock()
_CONTEXTS: dict[str, dict[str, Any]] = {}
_TTL_SECONDS = 1800.0  # 30 minutes


def _empty() -> dict[str, Any]:
    return {
        "active_app": "",
        "active_hwnd": 0,
        "active_browser": "",  # "chrome" | "msedge" | "ultron-edge"
        "browser_mode": "",  # "native_uia" | "cdp" | "isolated"
        "current_tab": "",
        "current_site": "",
        "current_url": "",
        "active_account": "",
        "preferred_account": "",
        "account_verified": False,
        "auth_required": False,
        "current_query": "",
        "last_results": [],
        "last_elements": [],
        "selected_container": "",  # "account_list" | "course_list" | "search_results" | "video_results" | "dialog" | "nav_menu" | ""
        "list_items": [],
        "list_signature": "",
        "last_selected_index": 0,
        "last_target": "",
        "last_action_result": None,
        "raw_transcript": "",
        "last_file": "",
        "last_doc_verified": False,
        "last_pdf": "",
        "last_uploaded_file": "",
        "last_upload_verified": False,
        "last_upload_platform": "",
        "last_upload_course": "",
        "last_upload_assignment": "",
        "open_files": [],
        "media_state": "",  # "playing" | "paused" | ""
        "current_task": "",
        "task_objective": "",
        "task_status": "idle",  # "requested" | "planned" | "running" | "succeeded" | "failed" | "cancelled"
        "plan_steps": [],
        "completed_steps": [],
        "pending_actions": [],
        "screen_elements": [],
        "last_action": None,
        "last_ui_state": "",
        "recent_actions": [],
        "updated_at": time.time(),
    }


def get_context(conv_id: str) -> dict[str, Any]:
    """Return a snapshot copy of the active task context for *conv_id*."""
    cid = (conv_id or "voice").strip() or "voice"
    now = time.time()
    with _LOCK:
        cur = _CONTEXTS.get(cid)
        if cur is None or (now - float(cur.get("updated_at") or 0)) > _TTL_SECONDS:
            cur = _empty()
            _CONTEXTS[cid] = cur
        return dict(cur)


def update_context(conv_id: str, **fields: Any) -> dict[str, Any]:
    """Update active task fields cleanly while preserving unset context."""
    cid = (conv_id or "voice").strip() or "voice"
    with _LOCK:
        cur = _CONTEXTS.get(cid)
        if (
            cur is None
            or (time.time() - float(cur.get("updated_at") or 0)) > _TTL_SECONDS
        ):
            cur = _empty()
            _CONTEXTS[cid] = cur
        for k, v in fields.items():
            if v is not None:
                cur[k] = v
        cur["updated_at"] = time.time()
        return dict(cur)


def record_step(
    conv_id: str,
    *,
    tool: str,
    status: str,
    summary: str,
    verified: bool = False,
    **extra: Any,
) -> dict[str, Any]:
    """Record a structured step transition (requested/planned/running/succeeded/failed/cancelled)."""
    cid = (conv_id or "voice").strip() or "voice"
    entry = {
        "ts": time.time(),
        "tool": tool,
        "status": status,
        "verified": bool(verified),
        "summary": str(summary or "")[:240],
        **extra,
    }
    with _LOCK:
        cur = _CONTEXTS.get(cid)
        if cur is None:
            cur = _empty()
            _CONTEXTS[cid] = cur
        cur["task_status"] = status
        cur["last_action"] = entry
        hist = cur.setdefault("recent_actions", [])
        hist.append(entry)
        if len(hist) > 10:
            del hist[:-10]
        cur["updated_at"] = time.time()
        return dict(cur)


def resolve_target_app(conv_id: str, explicit_app: str = "") -> str:
    """Return *explicit_app* or active context app / browser if implied by follow-up."""
    if explicit_app and explicit_app.strip():
        return explicit_app.strip()
    ctx = get_context(conv_id)
    return str(ctx.get("active_app") or "")


def latest_desktop_context() -> dict[str, Any]:
    """Return the most recently updated context across conversations (for global bridge/window fallback)."""
    with _LOCK:
        if not _CONTEXTS:
            return _empty()
        latest = max(_CONTEXTS.values(), key=lambda c: float(c.get("updated_at") or 0))
        if (time.time() - float(latest.get("updated_at") or 0)) > _TTL_SECONDS:
            return _empty()
        return dict(latest)


def make_action_result(
    *,
    requested_action: str,
    target_description: str,
    target_identification: str = "",
    execution_status: str = "pending",
    verification_status: str = "unverified",
    failure_reason: str = "",
    verified: bool = False,
    before_url: str = "",
    after_url: str = "",
    before_title: str = "",
    after_title: str = "",
) -> dict[str, Any]:
    """Structured action lifecycle record matching Observe->Identify->Validate->Execute->Wait->Verify->Report."""
    return {
        "requested_action": str(requested_action or ""),
        "target_description": str(target_description or ""),
        "target_identification": str(target_identification or ""),
        "execution_status": str(execution_status or ""),
        "verification_status": str(verification_status or ""),
        "failure_reason": str(failure_reason or ""),
        "verified": bool(verified),
        "before_url": str(before_url or ""),
        "after_url": str(after_url or ""),
        "before_title": str(before_title or ""),
        "after_title": str(after_title or ""),
    }


def invalidate_browser_elements(
    conv_id: str, new_url: str = "", new_title: str = ""
) -> bool:
    """Clear stale cached DOM/UIA elements and list contexts when page URL or title changes."""
    cid = (conv_id or "voice").strip() or "voice"
    sig = f"{(new_url or '').strip()}|{(new_title or '').strip()}"
    with _LOCK:
        cur = _CONTEXTS.get(cid)
        if cur is None:
            return False
        old_sig = str(cur.get("list_signature") or "")
        if not old_sig or (sig != "|" and old_sig != sig):
            cur["last_elements"] = []
            cur["last_results"] = []
            cur["list_items"] = []
            cur["selected_container"] = ""
            cur["last_selected_index"] = 0
            cur["list_signature"] = sig if sig != "|" else ""
            cur["updated_at"] = time.time()
            return True
        return False


def set_plan(
    conv_id: str, objective: str, steps: list[dict[str, Any]]
) -> dict[str, Any]:
    """Initialize structured multi-step plan state for *conv_id*."""
    cid = (conv_id or "voice").strip() or "voice"
    normalized: list[dict[str, Any]] = []
    for idx, st in enumerate(steps[:12], 1):
        normalized.append(
            {
                "step": idx,
                "goal": str(st.get("goal") or "").strip()[:160],
                "tool": str(st.get("tool") or "").strip()[:60],
                "status": str(st.get("status") or "pending").strip(),
                "detail": str(st.get("detail") or "").strip()[:160],
            }
        )
    pending = [
        s["goal"]
        for s in normalized
        if s["status"] in {"pending", "in_progress"} and s["goal"]
    ]
    return update_context(
        cid,
        task_objective=str(objective or "").strip()[:240],
        current_task=str(objective or "").strip()[:160],
        plan_steps=normalized,
        completed_steps=[
            s["goal"] for s in normalized if s["status"] == "done" and s["goal"]
        ],
        pending_actions=pending,
        task_status="planned" if normalized else "running",
    )


def update_plan_step(
    conv_id: str, step_num: int, status: str, detail: str = ""
) -> dict[str, Any]:
    """Update one step in ``plan_steps`` and sync completed/pending summaries."""
    cid = (conv_id or "voice").strip() or "voice"
    with _LOCK:
        cur = _CONTEXTS.get(cid)
        if cur is None:
            cur = _empty()
            _CONTEXTS[cid] = cur
        steps = list(cur.get("plan_steps") or [])
        for st in steps:
            if int(st.get("step") or 0) == int(step_num):
                st["status"] = str(status or "").strip()
                if detail:
                    st["detail"] = str(detail).strip()[:160]
                break
        cur["plan_steps"] = steps
        cur["completed_steps"] = [
            s.get("goal", "")
            for s in steps
            if s.get("status") == "done" and s.get("goal")
        ]
        cur["pending_actions"] = [
            s.get("goal", "")
            for s in steps
            if s.get("status") in {"pending", "in_progress"} and s.get("goal")
        ]
        cur["updated_at"] = time.time()
        return dict(cur)


def advance_plan_progress(
    conv_id: str,
    tool_name: str,
    result: str,
    *,
    verified: bool = True,
) -> str:
    """Advance matching pending plan step cleanly from actual tool execution; returns progress label or ''."""
    cid = (conv_id or "voice").strip() or "voice"
    tlow = (tool_name or "").lower()
    rlow = (result or "").lower()
    if (
        not verified
        or any(k in rlow for k in ("who's using chrome", '"auth_required": true'))
        or rlow.startswith(
            (
                "multiple matches",
                "couldn't find",
                "could not find",
                "verification failed",
                "click not verified",
            )
        )
    ):
        return ""
    with _LOCK:
        cur = _CONTEXTS.get(cid)
        if not cur or not cur.get("plan_steps"):
            return ""
        steps = list(cur["plan_steps"])
        url_low = str(cur.get("current_url") or "").lower()
        tab_low = str(cur.get("current_tab") or "").lower()
        sig_read = f"read:{url_low}"
        matched_goal = ""
        for idx, st in enumerate(steps):
            if st.get("status") in {"done", "skipped"}:
                continue
            goal_low = str(st.get("goal") or "").lower()
            st_tool = str(st.get("tool") or "").lower()
            if "confirm final" in goal_low and (
                tlow != "study_create_document"
                and any(p.get("status") not in {"done", "skipped"} for p in steps[:idx])
            ):
                continue
            if tlow in {
                "native_browser_read",
                "browser_read",
                "observe_screen",
                "read_screen",
            }:
                # Never mark a read step done multiple times on the exact same unchanged URL,
                # and never skip over an earlier pending pick/navigation step to complete assignment reading.
                if cur.get("_last_read_sig") == sig_read and any(
                    str(p.get("status")) == "done"
                    and str(p.get("tool") or "").lower() == "native_browser_read"
                    for p in steps[:idx]
                ):
                    break
                prior_pending_pick = any(
                    p.get("status") in {"pending", "in_progress"}
                    and str(p.get("tool") or "").lower()
                    in {"native_open_site", "native_pick_result"}
                    for p in steps[:idx]
                )
                if prior_pending_pick:
                    break
                if "assignment" in goal_low or "instruction" in goal_low:
                    if (
                        "/a/" not in url_low
                        and "drive.google.com/file/" not in url_low
                        and "view instructions" not in rlow
                        and "automation_iot" not in rlow
                    ):
                        break
            if tlow in {
                "native_pick_result",
                "browser_click",
                "native_browser_click",
                "click_element",
                "native_browser_action",
            }:
                if "classwork" in goal_low:
                    if (
                        "/w/" not in url_low
                        and "/a/" not in url_low
                        and "classwork" not in tab_low
                    ):
                        break
                if "classroom course" in goal_low:
                    if not any(seg in url_low for seg in ("/c/", "/w/", "/a/")):
                        break
                if "target website" in goal_low and not url_low:
                    break
            hit = (
                (st_tool and st_tool == tlow)
                or (
                    tlow
                    in {
                        "native_open_site",
                        "browser_navigate",
                        "native_browser_navigate",
                        "open_app",
                        "open_website",
                    }
                    and any(
                        k in goal_low
                        for k in ("open", "navigate", "visit", "classroom")
                    )
                )
                or (
                    tlow
                    in {
                        "native_browser_read",
                        "browser_read",
                        "observe_screen",
                        "read_screen",
                    }
                    and any(
                        k in goal_low
                        for k in ("inspect", "read", "check account", "wait", "load")
                    )
                )
                or (
                    tlow
                    in {
                        "native_pick_result",
                        "browser_click",
                        "native_browser_click",
                        "click_element",
                        "native_browser_action",
                    }
                    and any(
                        k in goal_low
                        for k in (
                            "find",
                            "open",
                            "class",
                            "classwork",
                            "assignment",
                            "tab",
                            "click",
                            "select",
                        )
                    )
                )
                or (
                    tlow in {"study_read_pdf", "read_document", "find_files"}
                    and any(
                        k in goal_low
                        for k in (
                            "read",
                            "locate",
                            "pdf",
                            "assignment",
                            "instruction",
                            "file",
                        )
                    )
                )
                or (
                    tlow == "study_create_document"
                    and any(
                        k in goal_low
                        for k in (
                            "word",
                            "document",
                            "presentation",
                            "spreadsheet",
                            "verify",
                            "generate",
                            "prepare",
                            "create",
                        )
                    )
                )
                or (
                    tlow == "study_code_project"
                    and any(
                        k in goal_low
                        for k in ("code", "python", "program", "run", "fix")
                    )
                )
                or (
                    tlow in {"organize_folder", "list_folder", "find_files"}
                    and any(
                        k in goal_low for k in ("inspect folder", "organize", "folder")
                    )
                )
            )
            if hit:
                # Special: study_create_document verifies on disk AND may open the file
                st["status"] = "done"
                st["detail"] = str(result or "")[:140]
                matched_goal = str(st.get("goal") or "")
                break
        if tlow in {"native_browser_read", "browser_read"}:
            cur["_last_read_sig"] = sig_read
        elif tlow in {
            "native_open_site",
            "native_pick_result",
            "browser_navigate",
            "browser_click",
            "native_browser_action",
        }:
            cur.pop("_last_read_sig", None)
        cur["plan_steps"] = steps
        cur["completed_steps"] = [
            s.get("goal", "")
            for s in steps
            if s.get("status") == "done" and s.get("goal")
        ]
        cur["pending_actions"] = [
            s.get("goal", "")
            for s in steps
            if s.get("status") in {"pending", "in_progress"} and s.get("goal")
        ]
        if not cur["pending_actions"] and not rlow.startswith(
            ("tool failed", "unknown tool", "couldn't find")
        ):
            cur["task_status"] = "succeeded"
        else:
            cur["task_status"] = "running"
        cur["updated_at"] = time.time()
        if not matched_goal:
            return ""
        done_n = len(cur["completed_steps"])
        total_n = len(steps)
        return f"Step {done_n}/{total_n}: {matched_goal}"


def record_open_file(conv_id: str, path: str) -> dict[str, Any]:
    """Record *path* in ``open_files`` (latest first, deduplicated) and ``last_file``."""
    cid = (conv_id or "voice").strip() or "voice"
    clean = str(path or "").strip()
    if not clean:
        return get_context(cid)
    with _LOCK:
        cur = _CONTEXTS.get(cid)
        if cur is None:
            cur = _empty()
            _CONTEXTS[cid] = cur
        files = [f for f in (cur.get("open_files") or []) if f != clean]
        files.insert(0, clean)
        cur["open_files"] = files[:12]
        cur["last_file"] = clean
        if clean.lower().endswith(".pdf"):
            cur["last_pdf"] = clean
        cur["updated_at"] = time.time()
        return dict(cur)


def clear_context(conv_id: str | None = None) -> None:
    with _LOCK:
        if conv_id is None:
            _CONTEXTS.clear()
        else:
            _CONTEXTS.pop(conv_id, None)


def prompt_summary(conv_id: str, *, include_browser: bool = True) -> str:
    """Concise single-line active-task note for system context (never leaks raw web snippets)."""
    ctx = get_context(conv_id)
    parts: list[str] = []
    if include_browser:
        if ctx.get("active_app"):
            parts.append(f"active_app={ctx['active_app']}")
        if ctx.get("active_browser"):
            parts.append(
                f"browser={ctx['active_browser']} ({ctx.get('browser_mode') or 'native'})"
            )
        if ctx.get("current_site"):
            parts.append(f"site={ctx['current_site']}")
        if ctx.get("current_query"):
            parts.append(f"search_query={ctx['current_query']!r}")
        if ctx.get("media_state"):
            parts.append(f"media={ctx['media_state']}")
    if ctx.get("last_file"):
        parts.append(f"last_file={ctx['last_file']!r}")
    if ctx.get("last_pdf"):
        parts.append(f"last_pdf={ctx['last_pdf']!r}")
    if ctx.get("open_files"):
        parts.append(f"open_files={len(ctx['open_files'])}")
    if include_browser and ctx.get("selected_container"):
        parts.append(
            f"container={ctx['selected_container']}({len(ctx.get('list_items') or [])})"
        )
    if include_browser and ctx.get("last_target"):
        parts.append(f"last_target={ctx['last_target']!r}")
    if ctx.get("task_objective"):
        parts.append(f"objective={ctx['task_objective']!r}")
    elif ctx.get("current_task"):
        parts.append(f"task={ctx['current_task']!r}")
    if ctx.get("plan_steps"):
        steps = ctx["plan_steps"]
        done_n = sum(1 for s in steps if s.get("status") == "done")
        parts.append(f"plan={done_n}/{len(steps)}")
    if ctx.get("pending_actions"):
        parts.append(f"next={ctx['pending_actions'][0]!r}")
    last = ctx.get("last_action")
    if isinstance(last, dict) and last.get("tool"):
        parts.append(f"last={last['tool']}:{last['status']}")
    if not parts:
        return ""
    return "Active desktop context: " + ", ".join(parts) + "."
