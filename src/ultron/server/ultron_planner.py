"""General-purpose autonomous desktop planning, tool-selection, and recovery engine.

Coordinates Ultron's Observe -> Plan -> Act -> Verify -> Recover execution cycle
across browser, Windows desktop UIA/vision, files, web research, documents, and code.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

# Canonical tools prioritized for general autonomous multi-step execution (no duplicate aliases).
CORE_AUTONOMOUS_TOOLS: tuple[str, ...] = (
    "web_search",
    "open_app",
    "close_app",
    "study_read_pdf",
    "study_create_document",
    "study_code_project",
    "study_exam_prep",
    "find_files",
    "list_folder",
    "create_folder",
    "create_file",
    "read_document",
    "open_file",
    "move_file",
    "organize_folder",
    "delete_file",
    "native_open_site",
    "native_browser_search",
    "native_pick_result",
    "native_browser_read",
    "native_browser_action",
    "native_browser_tab",
    "native_browser_scroll",
    "native_play_media",
    "native_media_control",
    "read_screen",
    "observe_screen",
    "find_on_screen",
    "list_windows",
    "desktop_window",
    "desktop_elements",
    "desktop_click",
    "desktop_type",
    "desktop_keys",
)

_PLANNER_INTENT_RE = re.compile(
    r"\b("
    r"research|compare|summarize|prepare|complete|finish|organize|sort|clean up|declutter|"
    r"diagnose|fix|debug|create a word|create a powerpoint|create a presentation|"
    r"create a spreadsheet|word document|pptx|docx|xlsx|slides?|assignment|homework|college\s+work|coursework|"
    r"upload|attach|submit|turn\s+in|hand\s+in|moodle|canvas|"
    r"visit\b.*\bfind|extract|step by step|workflow|multi[- ]step|help me"
    r")\b",
    re.I,
)

_MULTI_CLAUSE_RE = re.compile(
    r"\b(and then|then|after that|followed by|also)\b|,", re.I
)

_REF_FOLLOWUP_RE = re.compile(
    r"\b(it|that|this|those|them|the file|the document|the pdf|the assignment|"
    r"previous file|last file|continue|next step|finish)\b",
    re.I,
)


_ARTIFACT_CREATE_RE = re.compile(
    r"\b(?:create|make|prepare|build|generate|write|draft)\b.*?"
    r"\b(powerpoint|pptx|presentation|slide\s*deck|slides?|word\s+document|word|docx|"
    r"excel(?:\s+sheet)?|spreadsheet|workbook|xlsx|pdf(?:\s+document)?)\b"
    r"|\b\S+\.(?:pptx|docx|xlsx)\b",
    re.I,
)
_CODE_TASK_RE = re.compile(
    r"\b(?:create|write|make|run|debug|fix|test)\b.*\b(python|script|program|code)\b|\b\S+\.py\b",
    re.I,
)
_ORGANIZE_TASK_RE = re.compile(
    r"\b(organize|sort|declutter|clean\s+up)\b.*\b(folder|downloads|desktop|documents|files)\b",
    re.I,
)
_ASSIGNMENT_PREP_RE = re.compile(
    r"\b(?:do|complete|finish|prepare|solve|make|write|create|draft)\b.*?"
    r"\b(?:assignment|homework|college\s+work|coursework|answers?|solutions?|latest\s+task)\b"
    r"|\b(?:assignment|homework|college\s+work|coursework)\b.*\b(?:answers?|solutions?|document|word|docx|pdf|pptx)\b",
    re.I,
)
_BROWSER_OR_SCREEN_RE = re.compile(
    r"\b(chrome|edge|browser|website|websites|classroom|moodle|canvas|portal|upload|attach|submit|turn\s+in|hand\s+in|youtube|google|screen|window|"
    r"button|click|tab|screenshot|vs\s*code|vscode|look\s+at\s+(?:my\s+)?screen|research|web\s+search|from\s+the\s+web)\b",
    re.I,
)
_UI_OR_BROWSER_TOOLS = frozenset(
    {
        "desktop_window",
        "desktop_elements",
        "desktop_click",
        "desktop_type",
        "desktop_keys",
        "desktop_mouse",
        "read_screen",
        "observe_screen",
        "find_on_screen",
        "list_windows",
        "native_open_site",
        "native_browser_search",
        "native_pick_result",
        "native_browser_read",
        "native_browser_action",
        "native_browser_tab",
        "native_browser_scroll",
        "browser_navigate",
        "browser_click",
        "browser_type",
        "browser_search",
        "browser_read",
        "browser_open",
        "focus_window",
        "click_element",
        "inspect_screen",
        "capture_screen",
    }
)


def classify_task_objective(
    user_text: str, ctx: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Classify the user's objective cleanly independent of whichever background app is open."""
    text = (user_text or "").strip()
    low = text.lower()
    active_browser_ctx = bool(
        ctx
        and (
            ctx.get("active_browser") in {"chrome", "msedge"}
            or "classroom.google" in str(ctx.get("current_url") or "").lower()
            or "drive.google" in str(ctx.get("current_url") or "").lower()
        )
        and bool(
            _REF_FOLLOWUP_RE.search(low)
            or re.search(
                r"\b(assignment|classwork|course|page|screen|read this)\b", low
            )
        )
    )
    needs_ui_or_web = bool(_BROWSER_OR_SCREEN_RE.search(low) or active_browser_ctx)
    if _ORGANIZE_TASK_RE.search(low):
        return {
            "kind": "folder_organize",
            "expected_tools": (
                "organize_folder",
                "list_folder",
                "find_files",
                "move_file",
                "create_folder",
            ),
            "isolated": not needs_ui_or_web,
        }
    if _CODE_TASK_RE.search(low):
        return {
            "kind": "code_task",
            "expected_tools": (
                "study_code_project",
                "read_document",
                "create_file",
                "find_files",
                "open_file",
            ),
            "isolated": not needs_ui_or_web,
        }
    if _ARTIFACT_CREATE_RE.search(low):
        return {
            "kind": "artifact_create",
            "expected_tools": (
                "study_create_document",
                "study_read_pdf",
                "read_document",
                "find_files",
                "create_folder",
                "open_file",
            ),
            "isolated": not needs_ui_or_web,
        }
    if _ASSIGNMENT_PREP_RE.search(low):
        return {
            "kind": "assignment_prep",
            "expected_tools": (
                "native_open_site",
                "native_browser_read",
                "native_pick_result",
                "study_read_pdf",
                "study_create_document",
                "read_document",
                "open_file",
            ),
            "isolated": False,
        }
    if (
        re.search(r"\b(pdf|docx|pptx|xlsx)\b|\.(pdf|docx|pptx|xlsx|txt|md)\b", low)
        or (
            re.search(
                r"\b(previous|last)\s+(?:word\s+)?(document|file|pdf|presentation|spreadsheet)\b",
                low,
            )
        )
    ) and not needs_ui_or_web:
        return {
            "kind": "file_read",
            "expected_tools": (
                "study_read_pdf",
                "read_document",
                "find_files",
                "list_folder",
                "study_create_document",
                "open_file",
            ),
            "isolated": True,
        }
    return {
        "kind": "browser_or_desktop" if needs_ui_or_web else "general",
        "expected_tools": (),
        "isolated": False,
    }


def detect_wrong_tool(objective: dict[str, Any], tool_name: str) -> str | None:
    """Detect when the model picks an unrelated desktop/browser tool for an isolated task and emit a re-plan hint."""
    if not objective or not objective.get("isolated"):
        return None
    if tool_name not in _UI_OR_BROWSER_TOOLS:
        return None
    expected = objective.get("expected_tools") or ("study_create_document",)
    return (
        f"Tool '{tool_name}' cannot fulfill a '{objective.get('kind')}' request and must NOT inspect background Chrome or desktop windows. "
        f"Re-plan immediately and call {expected[0]} directly to create/read/verify the requested artifact on disk."
    )


_EXPLICIT_WEB_SEARCH_RE = re.compile(
    r"\b(search|look\s*up|google\s+(?:for|about)|web\s+search|search\s+the\s+web|"
    r"search\s+(?:google|youtube|bing)|research|compare|latest\s+(?:\w+\s+)*news|"
    r"headlines?|weather|forecast|temperature|price\s+of|who\s+(?:is|was|won)|"
    r"what\s+is\s+(?:the\s+)?(?:latest|price|news|weather|population|capital))\b",
    re.I,
)
_PURE_OPEN_OR_LOCAL_RE = re.compile(
    r"\b(downloads?|documents?|desktop|folder|directory|notepad|calculator|explorer|vs\s*code|vscode|"
    r"pdf|docx|pptx|xlsx|classroom|classwork|gmail|google\.com|youtube\.com)\b",
    re.I,
)
_URL_ONLY_RE = re.compile(r"^(?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?$", re.I)
_SEARCH_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "about",
        "your",
        "latest",
        "recent",
        "current",
        "currently",
        "new",
        "information",
        "info",
        "provider",
        "details",
        "overview",
        "update",
        "updates",
        "find",
        "search",
        "google",
        "youtube",
        "web",
        "online",
        "please",
        "tell",
        "show",
        "give",
        "what",
        "how",
        "who",
        "when",
        "where",
        "why",
        "open",
        "get",
        "2024",
        "2025",
        "2026",
        "2027",
    }
)


def _content_tokens(text: str) -> set[str]:
    return {
        w.lower()
        for w in re.findall(r"[A-Za-z0-9]{3,}", text or "")
        if w.lower() not in _SEARCH_STOPWORDS
    }


def validate_tool_call(
    user_text: str,
    objective: dict[str, Any] | None,
    tool_name: str,
    args: dict[str, Any] | None = None,
    ctx: dict[str, Any] | None = None,
) -> tuple[bool, str | None, str | None]:
    """Validate whether *tool_name* and *args* genuinely serve the user's latest request.

    Returns ``(allowed, internal_replan_hint, user_facing_reason)``.
    """
    args = args or {}
    user_raw = (user_text or "").strip()
    low = user_raw.lower()

    wrong_msg = detect_wrong_tool(objective or {}, tool_name)
    if wrong_msg:
        return (
            False,
            wrong_msg,
            "I skipped an unrelated screen/browser action that doesn't fit your request.",
        )

    is_search_tool = tool_name in {
        "web_search",
        "native_browser_search",
        "browser_search",
    }
    if tool_name == "open_website":
        target_u = str(args.get("url_or_search") or "").strip()
        if (
            target_u
            and not _URL_ONLY_RE.match(target_u)
            and target_u.lower()
            not in {
                "google",
                "youtube",
                "gmail",
                "classroom",
                "google classroom",
                "github",
            }
        ):
            is_search_tool = True

    if is_search_tool:
        # Plain site/folder/file requests ("Open Google", "Open YouTube", "Open Downloads",
        # "Read my PDF", "Find the latest assignment in Google Classroom") must NEVER trigger web searches.
        has_explicit_search = bool(_EXPLICIT_WEB_SEARCH_RE.search(low))
        is_classroom_or_local = bool(
            _PURE_OPEN_OR_LOCAL_RE.search(low)
        ) and not re.search(
            r"\b(web\s+search|search\s+(?:for\s+.*|the\s+web|google\s+for|youtube\s+for)|compare|research)\b",
            low,
        )
        pure_open_site = bool(
            re.fullmatch(
                r"(?:(?:hey|ok(?:ay)?|hi)\s+)?(?:(?:delta|ultron)[\s,]+)?(?:please\s+)?"
                r"(?:open|launch|visit|go\s+to)\s+(?:the\s+|my\s+)?(google|youtube|gmail|google\s+classroom|classroom|downloads(?:\s+folder)?|documents(?:\s+folder)?|notepad|calculator)\W*",
                low,
            )
        )
        if (
            pure_open_site
            or (
                tool_name == "web_search"
                and (not has_explicit_search or is_classroom_or_local)
            )
            or (
                tool_name in {"native_browser_search", "browser_search"}
                and not has_explicit_search
                and not re.search(r"\b(?:search|play|look\s*up)\b", low)
            )
        ):
            return (
                False,
                f"Validation failed: user did not ask to search the web or run a search query for {user_raw!r}. "
                "Use the direct navigation, folder/file, or PDF tool that matches the request, or ask for clarification.",
                "That request doesn't call for a web search.",
            )

        q = str(
            args.get("query")
            or args.get("text")
            or args.get("q")
            or args.get("topic")
            or args.get("url_or_search")
            or ""
        ).strip()
        if not q:
            return (
                False,
                "Validation failed: empty search query. Ask the user what they want to search for.",
                "What would you like me to search for?",
            )

        q_tokens = _content_tokens(q)
        u_tokens = _content_tokens(user_raw)
        ctx_tokens = (
            _content_tokens(
                f"{(ctx or {}).get('last_target', '')} {(ctx or {}).get('current_query', '')}"
            )
            if re.search(r"\b(it|that|this|same|again)\b", low)
            else set()
        )
        allowed_tokens = u_tokens | ctx_tokens

        if allowed_tokens and not (q_tokens & allowed_tokens):
            return (
                False,
                f"Validation failed: search query {q!r} is unrelated to the user's request {user_raw!r}. "
                "Derive queries strictly from the user's words or ask for clarification.",
                "I stopped an unrelated search query because it didn't match what you asked.",
            )
        # Reject ungrounded acronyms / invented years (e.g. "2026 CMS", "provider") absent from user words
        q_acronyms = {
            w
            for w in re.findall(r"\b[A-Z]{2,6}\b", q)
            if w not in {"AI", "US", "UK", "EU", "IT", "PC"}
        }
        u_acronyms = {w.upper() for w in re.findall(r"\b[A-Za-z]{2,6}\b", user_raw)}
        ungrounded_acronyms = q_acronyms - u_acronyms
        if ungrounded_acronyms and not (
            q_tokens & allowed_tokens and len(q_tokens - allowed_tokens) <= 1
        ):
            return (
                False,
                f"Validation failed: query {q!r} invented unrequested terms {sorted(ungrounded_acronyms)}. "
                "Use only words grounded in the user's request.",
                "I stopped an unrelated search query because it added unrequested topics.",
            )

    return True, None, None


_CONCEPTUAL_ONLY_RE = re.compile(
    r"^\s*(?:(?:hey|ok(?:ay)?|hi)\s+)?(?:(?:delta|ultron)[\s,]+)?(?:"
    r"why\s+(?:does|do|is|are|did|would|can)|"
    r"what\s+(?:is|are)\s+(?:a|an|the)?\s*(?!time\b|date\b|day\b|weather\b|temperature\b|news\b|price\b|latest\b)|"
    r"explain\s+(?:what|why|how)\b|"
    r"how\s+(?:does|do)\b|"
    r"define\b|"
    r"what\s+is\s+the\s+difference\s+between\b"
    r")",
    re.I,
)
_LOCAL_ACTION_TARGET_RE = re.compile(
    r"\b(?:my\s+(?:screen|pc|computer|laptop|files?|folder|downloads|documents|email|mail|inbox|"
    r"calendar|reminders?|notes?|assignment|homework|window|browser|tab|college)|"
    r"this\s+(?:window|page|screen|tab|error|assignment|file|pdf|document|program)|"
    r"on\s+(?:my\s+)?screen|from\s+(?:the\s+)?(?:web|pdf|file)|"
    r"open\s+|launch\s+|click\s+|type\s+|create\s+|make\s+|write\s+|prepare\s+|complete\s+|finish\s+)\b",
    re.I,
)


def needs_autonomous_planner(user_text: str, ctx: dict[str, Any] | None = None) -> bool:
    """Return True when the request requires multi-step planning, synthesis, or recovery."""
    text = (user_text or "").strip()
    if not text:
        return False
    if _CONCEPTUAL_ONLY_RE.match(text) and not _LOCAL_ACTION_TARGET_RE.search(text):
        return False
    if _PLANNER_INTENT_RE.search(text) or classify_task_objective(text).get("kind") in {
        "artifact_create",
        "code_task",
        "folder_organize",
    }:
        return True
    words = text.split()
    if len(words) >= 8 and _MULTI_CLAUSE_RE.search(text):
        return True
    if ctx:
        has_plan = bool(ctx.get("plan_steps") or ctx.get("pending_actions"))
        if has_plan and _REF_FOLLOWUP_RE.search(text):
            return True
    return False


def select_planner_tools(
    all_tools: list[dict[str, Any]],
    user_text: str,
    ctx: dict[str, Any] | None = None,
    *,
    max_tools: int = 28,
) -> list[dict[str, Any]]:
    """Select an ordered, non-overlapping tool subset capped cleanly within *max_tools*.

    Routes cleanly from the user's objective so background Chrome/desktop windows never
    distract document, presentation, spreadsheet, or code creation requests.
    """
    by_name = {
        t["function"]["name"]: t for t in all_tools if t.get("function", {}).get("name")
    }
    low = (user_text or "").lower()
    ordered: list[str] = []

    def _add(*names: str) -> None:
        for n in names:
            if n in by_name and n not in ordered:
                ordered.append(n)

    obj = classify_task_objective(user_text, ctx=ctx)
    if obj["expected_tools"]:
        _add(*obj["expected_tools"])

    if obj["isolated"]:
        local_pool = (
            *obj["expected_tools"],
            "study_create_document",
            "study_code_project",
            "study_read_pdf",
            "read_document",
            "find_files",
            "list_folder",
            "organize_folder",
            "create_folder",
            "create_file",
            "open_file",
        )
        _add(*local_pool)
        return [by_name[n] for n in ordered[: min(max_tools, 8)]]

    if re.search(
        r"\b(look\s+at\s+(?:my\s+)?screen|on\s+(?:my\s+)?screen|active\s+page|capture\s+screen)\b",
        low,
    ):
        _add("read_screen", "observe_screen", "native_browser_read", "find_on_screen")

    ctx_url_low = str((ctx or {}).get("current_url") or "").lower()
    in_classroom_ctx = (
        "classroom" in low
        or "classroom.google" in ctx_url_low
        or "drive.google" in ctx_url_low
        or obj.get("kind") == "assignment_prep"
    )
    if in_classroom_ctx and not re.search(
        r"\b(tab|new tab|close tab|desktop|mouse|keyboard|type|notepad|calculator|vs ?code)\b",
        low,
    ):
        _add(
            "native_open_site",
            "native_browser_read",
            "native_pick_result",
            "native_browser_action",
            "native_browser_scroll",
            "study_read_pdf",
            "study_create_document",
            "read_document",
            "find_files",
            "list_folder",
            "open_file",
            "read_screen",
        )
        return [by_name[n] for n in ordered[: min(max_tools, 12)]]

    if any(
        k in low
        for k in (
            "pdf",
            "assignment",
            "homework",
            "college work",
            "coursework",
            "study",
            "exam",
            "quiz",
        )
    ) or re.search(r"\.(pdf|docx|pptx|xlsx|txt|md)\b", low):
        _add(
            "study_read_pdf", "read_document", "find_files", "list_folder", "open_file"
        )
        if any(
            k in low
            for k in (
                "word",
                "docx",
                "pptx",
                "xlsx",
                "presentation",
                "slide",
                "spreadsheet",
                "answers",
                "create",
                "make",
                "prepare",
                "complete",
                "finish",
                "write",
                "draft",
            )
        ):
            _add("study_create_document", "create_folder")
        if any(k in low for k in ("exam", "quiz", "revision")):
            _add("study_exam_prep")

    if re.search(
        r"\b(python|code|program|script|vs\s*code|vscode|debug|error|traceback|fix)\b",
        low,
    ) or re.search(r"\.py\b", low):
        _add(
            "study_code_project",
            "read_document",
            "create_file",
            "find_files",
            "open_app",
        )

    if (
        any(k in low for k in ("research", "compare"))
        and not obj.get("kind") == "assignment_prep"
    ):
        _add(
            "web_search",
            "native_open_site",
            "native_browser_search",
            "native_browser_read",
            "native_pick_result",
        )
    elif _EXPLICIT_WEB_SEARCH_RE.search(low) and not (
        obj.get("kind") in {"file_read", "folder_organize", "assignment_prep"}
        or _PURE_OPEN_OR_LOCAL_RE.search(low)
    ):
        _add(
            "web_search",
            "native_browser_search",
            "native_open_site",
            "native_browser_read",
            "native_pick_result",
        )

    if any(k in low for k in ("email", "e-mail", "mail", "inbox", "gmail")):
        _add("check_email", "draft_email")

    if any(k in low for k in ("organize", "sort", "declutter", "clean up")):
        _add(
            "organize_folder", "list_folder", "find_files", "move_file", "create_folder"
        )

    if any(
        k in low
        for k in (
            "file",
            "files",
            "folder",
            "download",
            "downloads",
            "organize",
            "sort",
            "declutter",
            "move",
            "delete",
            "document",
        )
    ):
        _add(
            "list_folder",
            "find_files",
            "organize_folder",
            "create_folder",
            "create_file",
            "read_document",
            "open_file",
            "move_file",
            "delete_file",
        )

    if any(
        k in low
        for k in (
            "chrome",
            "edge",
            "browser",
            "youtube",
            "classroom",
            "google",
            "tab",
            "link",
            "result",
            "click",
            "video",
            "song",
            "account",
            "classwork",
            "scroll",
        )
    ):
        _add(
            "native_open_site",
            "native_browser_read",
            "native_pick_result",
            "native_browser_action",
            "native_browser_search",
            "native_browser_scroll",
        )
        if re.search(r"\btabs?\b", low):
            _add("native_browser_tab")
        if re.search(r"\b(app|chrome|edge|notepad|vs ?code|calculator)\b", low):
            _add("open_app")
        if re.search(r"\b(youtube|video|song|music|play|pause|subscribe|media)\b", low):
            _add("native_play_media", "native_media_control")

    if re.search(
        r"\b(screen|window|button|type\s+(?:text|this|into)|press|mouse|click|screenshot|focus|calculator|notepad)\b",
        low,
    ):
        has_browser_ctx = bool(
            ctx and ctx.get("active_browser") in {"chrome", "msedge"}
        )
        if (
            has_browser_ctx
            or any(
                b in low
                for b in (
                    "classroom",
                    "youtube",
                    "chrome",
                    "edge",
                    "google",
                    "assignment",
                    "classwork",
                    "course",
                )
            )
        ) and not re.search(r"\b(window|calculator|notepad|desktop)\b", low):
            _add(
                "native_pick_result",
                "native_browser_read",
                "desktop_click",
                "desktop_type",
                "observe_screen",
            )
        else:
            _add(
                "read_screen",
                "observe_screen",
                "find_on_screen",
                "list_windows",
                "desktop_window",
                "desktop_elements",
                "desktop_click",
                "desktop_type",
                "desktop_keys",
                "desktop_mouse",
                "desktop_calc",
            )

    wants_doc_create = bool(
        re.search(
            r"\b(word|docx|pptx|xlsx|presentation|slides?|spreadsheet|create|make|prepare|complete|finish|write|draft)\b",
            low,
        )
    ) or obj.get("kind") in {"artifact_create", "assignment_prep"}
    if ctx:
        if ctx.get("last_pdf") or ctx.get("last_file"):
            _add("study_read_pdf", "read_document")
            if wants_doc_create:
                _add("study_create_document", "study_code_project")
        if ctx.get("active_browser") in {"chrome", "msedge"}:
            _add(
                "native_browser_read",
                "native_pick_result",
                "native_browser_action",
                "native_browser_search",
                "native_open_site",
            )

    # Cap general autonomous selection cleanly to reduce per-round JSON schema tokens
    # while always keeping all matched domain tools intact.
    effective_cap = min(max_tools, max(len(ordered), 12))
    wants_media = bool(
        re.search(r"\b(youtube|video|song|music|play|pause|subscribe|media)\b", low)
    ) or ("youtube" in str((ctx or {}).get("current_site") or "").lower())
    for n in CORE_AUTONOMOUS_TOOLS:
        if len(ordered) >= effective_cap:
            break
        if n == "web_search" and not (
            _EXPLICIT_WEB_SEARCH_RE.search(low)
            and not _PURE_OPEN_OR_LOCAL_RE.search(low)
            and obj.get("kind")
            not in {"assignment_prep", "file_read", "folder_organize"}
        ):
            continue
        if n in {"native_play_media", "native_media_control"} and not wants_media:
            continue
        if (
            n in {"study_create_document", "study_code_project"}
            and not wants_doc_create
        ):
            continue
        _add(n)

    return [by_name[n] for n in ordered[:max_tools]]


def parse_plan_json(raw_text: str) -> list[dict[str, str]]:
    """Extract normalized ``[{step, goal, tool}]`` list from planner JSON output."""
    cleaned = re.sub(r"(?is)<think>.*?</think>", "", raw_text or "").strip()
    m = re.search(r"\[[\s\S]*\]", cleaned)
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    if not isinstance(arr, list):
        return []
    out: list[dict[str, str]] = []
    for idx, item in enumerate(arr[:10], 1):
        if isinstance(item, str) and item.strip():
            out.append({"step": str(idx), "goal": item.strip()[:160], "tool": ""})
        elif isinstance(item, dict) and (
            item.get("goal") or item.get("action") or item.get("step_desc")
        ):
            out.append(
                {
                    "step": str(idx),
                    "goal": str(
                        item.get("goal") or item.get("action") or item.get("step_desc")
                    ).strip()[:160],
                    "tool": str(item.get("tool") or "").strip()[:60],
                }
            )
    return out


def heuristic_plan_steps(objective: str) -> list[dict[str, str]]:
    """Build ordered, concrete plan milestones matching browser/study/code/file execution order."""
    low = (objective or "").lower()
    steps: list[dict[str, str]] = []
    has_browser = any(
        k in low
        for k in (
            "chrome",
            "edge",
            "classroom",
            "youtube",
            "website",
            "college",
            "portal",
        )
    )
    is_assign_prep = bool(_ASSIGNMENT_PREP_RE.search(low))
    if has_browser:
        steps.append(
            {"goal": "Open target website in browser", "tool": "native_open_site"}
        )
        if not re.search(r"https?://\S+", low):
            steps.append(
                {
                    "goal": "Inspect loaded page, account state, and visible items",
                    "tool": "native_browser_read",
                }
            )
        if "classroom" in low and not re.search(r"https?://\S+", low):
            if any(
                k in low
                for k in ("class", "course", "robotics", "programming", "go to ")
            ):
                steps.append(
                    {
                        "goal": "Find and open the requested Classroom course",
                        "tool": "native_pick_result",
                    }
                )
            if (
                any(k in low for k in ("classwork", "assignment", "latest", "task"))
                or is_assign_prep
            ):
                steps.append(
                    {
                        "goal": "Open Classwork tab and locate the latest assignment",
                        "tool": "native_pick_result",
                    }
                )
                steps.append(
                    {
                        "goal": "Open assignment and read complete instructions and attachments",
                        "tool": "native_browser_read",
                    }
                )
        elif any(
            k in low
            for k in (
                "click",
                "open",
                "result",
                "admissions",
                "video",
                "first",
                "second",
                "third",
                "find",
            )
        ) and not re.search(r"https?://\S+", low):
            steps.append(
                {
                    "goal": "Navigate to or select the requested page element",
                    "tool": "native_pick_result",
                }
            )
        elif is_assign_prep and not re.search(r"https?://\S+", low):
            steps.append(
                {
                    "goal": "Locate and read the assignment instructions and attachments",
                    "tool": "native_browser_read",
                }
            )
    elif (
        any(k in low for k in ("pdf", "assignment", "homework", "coursework"))
        or is_assign_prep
    ) and not has_browser:
        steps.append(
            {"goal": "Locate and read the assignment or PDF", "tool": "study_read_pdf"}
        )
    if "research" in low or "compare" in low:
        steps.append(
            {"goal": "Search and gather reliable web sources", "tool": "web_search"}
        )
    if (
        any(
            k in low
            for k in (
                "word",
                "docx",
                "powerpoint",
                "pptx",
                "pdf document",
                "spreadsheet",
                "xlsx",
                "excel",
                "presentation",
            )
        )
        or re.search(r"\bprepare\b.*\b(answers|document)\b", low)
        or (
            is_assign_prep
            and not any(k in low for k in ("upload", "turn in", "submit"))
        )
    ):
        steps.append(
            {
                "goal": "Generate and verify the requested document on disk",
                "tool": "study_create_document",
            }
        )
    if any(k in low for k in ("upload", "attach")):
        steps.append(
            {
                "goal": "Upload verified deliverable to the LMS assignment and verify attachment",
                "tool": "native_browser_action",
            }
        )
    if re.search(r"\b(turn\s+in|submit|hand\s+in)\b", low):
        steps.append(
            {
                "goal": "Inspect submission summary and request confirmation before submitting",
                "tool": "native_browser_action",
            }
        )
    if re.search(
        r"\b(python|program|script|vs\s*code|vscode|debug)\b", low
    ) or re.search(r"\.py\b", low):
        steps.append(
            {
                "goal": "Create or run code and verify stdout/exit status",
                "tool": "study_code_project",
            }
        )
    if any(k in low for k in ("organize", "sort", "declutter", "clean up")):
        steps.append(
            {
                "goal": "Inspect folder and prepare safe file organization",
                "tool": "organize_folder",
            }
        )
    if not steps:
        steps.append({"goal": f"Execute and verify: {objective[:100]}", "tool": ""})
    steps.append({"goal": "Confirm final verified result and file path", "tool": ""})
    return steps


_BLOCKER_REPLY_RE = re.compile(
    r"\b(sign\s*in|log\s*in|login|authentication|choose\s+an\s+account|which\s+account|"
    r"select\s+an\s+account|requires?\s+(?:sign[- ]?in|login|permission|auth)|"
    r"couldn'?t\s+find|could\s+not\s+find|no\s+(?:matching\s+)?(?:class|assignment|courses?)|"
    r"not\s+found|not\s+signed\s+in|not\s+available)\b",
    re.I,
)


def incomplete_plan_nudge(
    objective: str,
    ctx: dict[str, Any] | None,
    rounds: int,
    max_rounds: int,
    reply_text: str,
    executed_tools: list[str],
) -> str | None:
    """Return a continuation directive when multi-step work remains incomplete, else None."""
    if rounds >= max_rounds - 1:
        return None
    ctx = ctx or {}
    if (
        _BLOCKER_REPLY_RE.search(reply_text or "")
        or ctx.get("selected_container") == "account_list"
    ):
        # Preserve pending plan cleanly while user completes login / account selection or clarifies.
        return None
    done_tools = {t.lower() for t in (executed_tools or [])}
    obj_info = classify_task_objective(objective, ctx=ctx)
    needs_doc = bool(
        _ARTIFACT_CREATE_RE.search(objective or "")
        or obj_info.get("kind") == "assignment_prep"
    )
    needs_code = obj_info.get("kind") == "code_task"
    needs_upload = bool(re.search(r"\b(upload|attach)\b", objective or "", re.I))
    needs_submit = bool(
        re.search(r"\b(turn\s+in|submit|hand\s+in)\b", objective or "", re.I)
    )
    doc_verified = bool(ctx.get("last_doc_verified"))
    upload_verified = bool(ctx.get("last_upload_verified"))
    # Avoid endless file-discovery loops when no browser page or PDF was found across multiple attempts.
    if (
        rounds >= 4
        and not ctx.get("current_url")
        and not ctx.get("last_pdf")
        and not ctx.get("last_file")
        and bool(done_tools)
        and done_tools <= {"find_files", "list_folder", "read_document"}
    ):
        return None
    multi_browser = (
        len(ctx.get("plan_steps") or []) >= 3
        and bool(done_tools)
        and done_tools
        <= {"native_open_site", "browser_navigate", "open_app", "open_website"}
    )
    missing_doc = needs_doc and not doc_verified
    missing_code = needs_code and "study_code_project" not in done_tools
    if (
        needs_doc
        and doc_verified
        and not missing_code
        and not (needs_upload and not upload_verified)
        and not needs_submit
    ):
        return None
    if needs_upload and not upload_verified and doc_verified:
        return (
            "INCOMPLETE TASK: The assignment file is verified on disk, but NOT uploaded to the LMS yet. "
            "Call native_browser_action(action='upload_file') on the active assignment page now."
        )
    if needs_submit and upload_verified:
        return (
            "The assignment file is uploaded and verified. Call native_browser_action(action='submit_assignment') "
            "right now to prepare the final submission confirmation prompt for the user."
        )
    if missing_doc and "study_create_document" in done_tools:
        tail_txt = str(ctx.get("last_pdf_tail") or "")[:900]
        return (
            "REPAIR & REGENERATE: Your previous study_create_document failed QC or verification. "
            "Fix every missing question/answer and diagram/chart, ensure NO placeholders remain, and call study_create_document right now."
            + (
                f"\nSource questions to cover completely:\n{tail_txt}"
                if tail_txt
                else ""
            )
        )
    pending = [
        p
        for p in (ctx.get("pending_actions") or [])
        if not str(p).lower().startswith("confirm final verified")
    ]
    if not (
        multi_browser
        or missing_doc
        or missing_code
        or len(pending) >= 2
        or (pending and rounds <= 5)
    ):
        return None
    done_steps = list(ctx.get("completed_steps") or []) or list(done_tools)
    rem_txt = (
        "; ".join(str(x) for x in pending[:5]) or "complete the remaining user steps"
    )
    if missing_doc and not pending:
        rem_txt = "read the content and create the requested document with study_create_document"
    cur_url = str(ctx.get("current_url") or "").lower()
    cur_tab = str(ctx.get("current_tab") or "").lower()
    last_els = ctx.get("last_elements") or []
    has_view_inst = any(
        "view instructions" in str(el.get("name") or "").lower() for el in last_els
    )
    next_hint = "Inspect the updated browser page via native_browser_read (or call the next required tool) and continue immediately."
    if ("/c/" not in cur_url and "/w/" not in cur_url and "/a/" not in cur_url) and (
        "classroom.google.com/h" in cur_url or "home - classroom" in cur_tab
    ):
        cand_course = next(
            (
                str(el.get("name") or "")
                for el in last_els
                if any(
                    w in str(el.get("name") or "").lower()
                    for w in re.findall(r"[a-z]{4,}", (objective or "").lower())
                    if w
                    not in {
                        "open",
                        "google",
                        "classroom",
                        "find",
                        "latest",
                        "assignment",
                        "read",
                        "instructions",
                        "prepare",
                        "word",
                        "document",
                        "answers",
                    }
                )
                and "open your work" not in str(el.get("name") or "").lower()
                and "open folder" not in str(el.get("name") or "").lower()
                and "class options" not in str(el.get("name") or "").lower()
            ),
            "",
        )
        course_hint = f"'{cand_course}'" if cand_course else "'<requested course name>'"
        next_hint = f"You are on Google Classroom Home. Call native_pick_result(target={course_hint}, scope='course') right now to open the course."
    elif (
        "classroom.google.com/c/" in cur_url
        and "/w/" not in cur_url
        and "/a/" not in cur_url
    ):
        next_hint = "You are inside the course page. Call native_pick_result(target='Classwork') right now to open the Classwork tab."
    elif has_view_inst and "/a/" not in cur_url:
        next_hint = (
            "The assignment card is expanded and 'View instructions' is visible. "
            "Call native_pick_result(target='View instructions') right now to open the full assignment details page."
        )
    elif "classroom.google.com/w/" in cur_url and "/a/" not in cur_url:
        cand_assign = next(
            (
                str(el.get("name") or "")
                for el in last_els
                if "assignment" in str(el.get("name") or "").lower()
                and "view all work" not in str(el.get("name") or "").lower()
                and not str(el.get("name") or "")
                .lower()
                .startswith(("topic options", "assignment options"))
            ),
            "",
        )
        assign_hint = (
            f"'{cand_assign}'" if cand_assign else "'<requested assignment title>'"
        )
        next_hint = (
            f"You are on the Classwork tab. Call native_pick_result(target={assign_hint}) once to expand it, "
            "then call native_pick_result(target='View instructions') when visible, before reading instructions and preparing the document."
        )
    elif "/a/" in cur_url and "classroom.google.com" in cur_url:
        att_pdf = next(
            (
                str(el.get("name") or "")
                for el in last_els
                if ".pdf" in str(el.get("name") or "").lower()
            ),
            "",
        )
        if att_pdf and missing_doc:
            clean_att = att_pdf.replace("Attachment: PDF: ", "").strip()
            next_hint = (
                f"You are on the assignment details page with attached PDF '{clean_att}'. "
                f"Click '{clean_att}' via native_pick_result(target='{clean_att}') now (do NOT call read_screen), "
                "then Download and read it via study_read_pdf before creating the Word (.docx) document."
            )
        else:
            next_hint = (
                "You are on the assignment details page. Call read_screen if needed to inspect all instructions, "
                "then call study_create_document to create and verify the Word (.docx) answers."
            )
    elif "drive.google.com/file/" in cur_url and missing_doc:
        saved_pdf = str(ctx.get("last_pdf") or "").strip()
        if saved_pdf and "study_read_pdf" not in done_tools:
            from pathlib import Path

            pdf_name = Path(saved_pdf).name
            next_hint = (
                f"PDF '{pdf_name}' is downloaded on disk. Call study_read_pdf(target='{pdf_name}') right now "
                "to extract all pages cleanly, then call study_create_document(format='docx', open_after=True, ...)."
            )
        elif "study_read_pdf" in done_tools:
            next_hint = (
                "You already extracted all pages of the assignment PDF. Call study_create_document(format='docx', "
                "open_after=True, ...) RIGHT NOW with complete, verified answers from the PDF instructions."
            )
        else:
            has_dl = any(
                "download" == str(el.get("name") or "").strip().lower()
                for el in last_els
            )
            if has_dl:
                next_hint = (
                    "An assignment PDF is open in Google Drive. Call native_pick_result(target='Download') right now (do NOT call read_screen or native_browser_read), "
                    "then call study_read_pdf and study_create_document(format='docx', open_after=True, ...)."
                )
            else:
                next_hint = (
                    "An assignment PDF is open on screen. Call native_pick_result(target='Download') if available, or native_browser_scroll(direction='down', amount=8) to view all pages, "
                    "then call study_create_document(format='docx', open_after=True, ...)."
                )
    elif missing_doc:
        next_hint = (
            "If you have already read all source instructions/content, call study_create_document right now "
            "to generate, verify, and open the requested document on disk."
        )
    return (
        f"INCOMPLETE TASK: You completed only {done_steps}, which is NOT the full request. "
        f"Remaining steps: [{rem_txt}]. Do NOT stop or tell the user it is finished. "
        f"{next_hint} "
        "Only pause if sign-in / account selection is required on screen or the item does not exist."
    )


def auto_observe_after_browser_tool(
    conv: str,
    tool_name: str,
    result: str,
    run_tool_fn: Callable[[str, str, dict[str, Any], str], str],
    said: str,
) -> str:
    """After a browser navigation/click tool runs during planning, auto-observe the updated page."""
    low_res = (result or "").lower()
    if tool_name == "desktop_mouse" and low_res.startswith("performed"):
        return result
    if tool_name == "native_browser_tab" and "opened" not in low_res:
        return result
    if tool_name not in {
        "native_open_site",
        "native_pick_result",
        "native_browser_action",
        "native_browser_click",
        "native_browser_navigate",
        "native_browser_tab",
        "click_element",
        "desktop_mouse",
        "browser_navigate",
        "browser_click",
    }:
        return result
    if any(
        k in low_res
        for k in (
            "tool failed",
            "couldn't find",
            "could not find",
            "no visible",
            "opened accounts",
            "multiple matches",
        )
    ):
        return result
    try:
        obs = run_tool_fn(conv, "native_browser_read", {}, said)
        auth_note = ""
        if '"auth_required": true' in obs.lower():
            auth_note = "\nAUTHENTICATION REQUIRED: Ask the user to complete sign-in / account choice in Chrome and keep the plan paused to resume."
        cls_note = ""
        if (
            "classroom.google.com" in obs.lower()
            or "drive.google.com/file/" in obs.lower()
        ):
            if "view instructions" in obs.lower() and "/a/" not in obs.lower():
                cls_note = "\nClassroom tip: 'View instructions' is now visible — call native_pick_result(target='View instructions') next."
            elif "drive.google.com/file/" in obs.lower():
                from ultron.server import task_context

                saved_pdf = str(
                    task_context.get_context(conv).get("last_pdf") or ""
                ).strip()
                if saved_pdf:
                    from pathlib import Path

                    cls_note = (
                        f"\nPDF ready on disk: '{Path(saved_pdf).name}'. "
                        f"Call study_read_pdf(target='{Path(saved_pdf).name}') now to extract all pages, "
                        "then call study_create_document(format='docx', open_after=True, ...)."
                    )
                else:
                    cls_note = (
                        "\nPDF tip: Call native_pick_result(target='Download') right now to save all pages cleanly, "
                        "then call study_read_pdf and study_create_document(format='docx', open_after=True, ...)."
                    )
            else:
                cls_note = (
                    "\nClassroom tip: page is ALREADY observed above — do NOT repeat native_browser_read immediately. "
                    "Call native_pick_result(target='<exact course, Classwork, or assignment title>') now."
                )
        return f"{result}\nUpdated page state (auto-observed):\n{obs[:3600]}{auth_note}{cls_note}"
    except Exception:
        return result


def planner_system_addendum(ctx: dict[str, Any] | None = None) -> str:
    """Concise planning protocol injected only when handling complex autonomous tasks."""
    plan = (ctx or {}).get("plan_steps") or []
    plan_txt = ""
    if plan:
        lines = [
            f"{s.get('step')}. [{s.get('status')}] {s.get('goal')}" for s in plan[:8]
        ]
        plan_txt = " Active plan: " + " | ".join(lines) + "."
    return (
        " AUTONOMOUS EXECUTION PROTOCOL: Follow Observe -> Plan -> Act -> Verify -> Recover. "
        "NEVER stop after step 1 on a multi-step request: keep calling tools across steps until ALL parts of the user's objective are completed and verified on disk, in stdout, or in the visible UI. "
        "Assignment preparation (reading instructions, extracting questions, solving problems, drafting answers, and creating Word/PDF/PPTX files locally) is fully permitted — NEVER refuse with 'I cannot complete your assignments' or 'I can only help you understand'. "
        "Only final submission actions (Turn in, Submit, Hand in, Mark as done, sending emails/messages) require explicit user confirmation. "
        "If sign-in or account choice appears on screen, ask the user to authenticate cleanly and wait to resume. "
        "If an element is missing or fails, re-observe via native_browser_read / desktop_elements and try an alternative locator."
        + plan_txt
    )


def recovery_observation(
    conv: str,
    tool_name: str,
    args: dict[str, Any],
    result: str,
    run_tool_fn: Callable[[str, str, dict[str, Any], str], str],
    said: str,
) -> str:
    """Enrich failed tool outputs with fresh UI, filesystem, or diagnostic observations."""
    low_res = (result or "").lower()
    is_click_fail = tool_name in {
        "desktop_click",
        "desktop_type",
        "click_element",
        "type_text",
    } and any(
        p in low_res
        for p in ("couldn't find", "no longer there", "wouldn't let me focus", "failed")
    )
    if is_click_fail:
        try:
            obs = run_tool_fn(
                conv, "desktop_elements", {"app": args.get("app", "")}, said
            )
            return f"{result}\nFresh UI observation:\n{obs[:1200]}"
        except Exception:
            return result

    is_browser_fail = tool_name in {
        "native_pick_result",
        "native_browser_action",
        "browser_click",
        "native_play_media",
    } and any(
        p in low_res
        for p in (
            "couldn't find",
            "could not find",
            "no matching",
            "not open",
            "failed",
            "not found",
        )
    )
    if is_browser_fail:
        try:
            obs = run_tool_fn(conv, "native_browser_read", {}, said)
            return f"{result}\nFresh browser page observation:\n{obs[:1500]}"
        except Exception:
            return result

    is_file_fail = tool_name in {
        "study_read_pdf",
        "read_document",
        "open_file",
    } and any(p in low_res for p in ("couldn't find", "not found", "search first"))
    if is_file_fail:
        try:
            folder = str(args.get("folder") or "Downloads").strip() or "Downloads"
            obs = run_tool_fn(conv, "list_folder", {"folder": folder}, said)
            return f"{result}\nAvailable files in {folder}:\n{obs[:1000]}"
        except Exception:
            return result

    if tool_name == "study_code_project" and "program exited with code" in low_res:
        return (
            f"{result}\nDiagnostic hint: Inspect the traceback/error above, fix the bug in the source code, "
            "and call study_code_project again with run_program=true to verify exit code 0."
        )

    if tool_name == "observe_screen" and "classroom" in low_res:
        return (
            f"{result}\nAction hint: Call native_pick_result(target='<exact course, Classwork, or assignment title>') "
            "to open items in Chrome instead of repeating observe_screen."
        )

    if tool_name == "read_screen" and "only look at the screen" in low_res:
        return (
            f"{result} Recovery hint: Do NOT call read_screen for files or documents. "
            "Call read_document (supports .docx, .pptx, .pdf, .txt, .py) or study_read_pdf or find_files instead."
        )

    if tool_name == "open_app" and "google classroom" in low_res:
        return f"{result} Hint: Google Classroom is a website in Chrome — call native_open_site(url='classroom.google.com') instead."

    if "unknown tool" in low_res:
        return (
            f"{result} Recovery hint: Use exact registered tool names directly "
            "(for files: find_files, list_folder, organize_folder, read_document, study_read_pdf, create_folder, create_file; "
            "for Python scripts: study_code_project)."
        )

    return result
