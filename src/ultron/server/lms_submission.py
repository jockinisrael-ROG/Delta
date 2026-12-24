"""Multi-platform LMS assignment detection, upload automation, verification, and submission workflow.

Supports Google Classroom, Moodle, Canvas/Blackboard, and generic web assignment
portals via real browser UI Automation and native Windows file dialogs in the
active interactive session. Never reports upload or submission success without
inspecting and verifying the resulting platform UI state.
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_UPLOAD_PROGRESS_RE = re.compile(
    r"\b(uploading|upload\s+in\s+progress|cancel\s+upload|processing\s+file|attaching)\b|\b\d{1,3}%\s*uploaded\b",
    re.I,
)
_UPLOAD_ERROR_RE = re.compile(
    r"\b(upload\s+failed|couldn'?t\s+upload|could\s+not\s+upload|failed\s+to\s+upload|"
    r"file\s+type\s+not\s+(?:supported|allowed)|exceeds?\s+(?:the\s+)?(?:max|maximum)\s+size|"
    r"network\s+error|try\s+again\s+later|permission\s+denied)\b",
    re.I,
)
_AUTH_EXPIRED_RE = re.compile(
    r"\b(session\s+(?:has\s+)?expired|sign\s*in\s+to\s+continue|please\s+log\s*in|"
    r"log\s*in\s+to\s+your\s+account|who'?s\s+using\s+chrome|choose\s+an\s+account|"
    r"re-?authenticate|your\s+session\s+timed\s+out)\b",
    re.I,
)
_SUBMITTED_STATE_RE = re.compile(
    r"(?<!not\s)\b(turned\s+in|submitted\s+for\s+grading|assignment\s+submitted|graded|unsubmit)\b",
    re.I,
)
_NOT_SUBMITTED_RE = re.compile(
    r"\b(not\s+submitted|no\s+attempt|draft\s*\(not\s+submitted\)|nothing\s+has\s+been\s+submitted)\b",
    re.I,
)
_ATTACHMENT_EXT_RE = re.compile(
    r"([\w .()_-]{1,90}\.(?:docx|pdf|pptx|xlsx|py|txt|zip|png|jpg|jpeg))",
    re.I,
)

# Uniform LMS workflow profiles across supported assignment portals
_LMS_PROFILES: dict[str, dict[str, Any]] = {
    "google_classroom": {
        "label": "Google Classroom",
        "open_section_btns": (),
        "add_trigger_re": re.compile(r"^(?:\+\s*)?add\s+or\s+create$", re.I),
        "file_option_re": re.compile(r"^(?:file|upload\s+file)$", re.I),
        "tab_first_re": re.compile(r"^upload$", re.I),
        "browse_btn_re": re.compile(
            r"^(?:browse|select\s+files?\s+from\s+your\s+device)$", re.I
        ),
        "save_after_upload_re": None,
        "submit_btn_re": re.compile(r"^(?:turn\s+in|resubmit|hand\s+in)$", re.I),
        "confirm_btn_re": re.compile(
            r"^(?:turn\s+in|resubmit|hand\s+in|confirm)$", re.I
        ),
        "submitted_re": re.compile(r"(?<!not\s)\b(turned\s+in|unsubmit)\b", re.I),
    },
    "moodle": {
        "label": "Moodle",
        "open_section_btns": (
            re.compile(r"^(?:add\s+submission|edit\s+submission)$", re.I),
            re.compile(r"^(?:add\.\.\.|add\s+file)$", re.I),
            re.compile(r"^upload\s+a\s+file$", re.I),
        ),
        "add_trigger_re": re.compile(
            r"^(?:add\.\.\.|add\s+file|upload\s+a\s+file)$", re.I
        ),
        "file_option_re": re.compile(r"^upload\s+a\s+file$", re.I),
        "tab_first_re": re.compile(r"^upload\s+a\s+file$", re.I),
        "browse_btn_re": re.compile(
            r"^(?:choose\s+file|browse|select\s+file|attachment)$", re.I
        ),
        "save_after_upload_re": re.compile(
            r"^(?:upload\s+this\s+file|save\s+changes)$", re.I
        ),
        "submit_btn_re": re.compile(
            r"^(?:submit\s+assignment|save\s+changes|turn\s+in|submit)$", re.I
        ),
        "confirm_btn_re": re.compile(r"^(?:continue|confirm|submit|yes)$", re.I),
        "submitted_re": re.compile(
            r"\b(submitted\s+for\s+grading|turned\s+in)\b", re.I
        ),
    },
    "canvas": {
        "label": "Canvas LMS",
        "open_section_btns": (
            re.compile(
                r"^(?:start\s+assignment|new\s+attempt|submit\s+assignment|resubmit\s+assignment)$",
                re.I,
            ),
            re.compile(r"^(?:file\s+upload|upload\s+file)$", re.I),
        ),
        "add_trigger_re": re.compile(
            r"^(?:upload\s+file|choose\s+file|attach\s+file)$", re.I
        ),
        "file_option_re": None,
        "tab_first_re": re.compile(r"^file\s+upload$", re.I),
        "browse_btn_re": re.compile(r"^(?:choose\s+file|browse|select\s+file)$", re.I),
        "save_after_upload_re": None,
        "submit_btn_re": re.compile(r"^(?:submit\s+assignment|submit)$", re.I),
        "confirm_btn_re": re.compile(
            r"^(?:submit\s+assignment|confirm|yes|submit)$", re.I
        ),
        "submitted_re": re.compile(
            r"\b(submitted!|submission\s+details|attempt\s+\d+\s+submitted)\b", re.I
        ),
    },
    "generic_lms": {
        "label": "Assignment Portal",
        "open_section_btns": (
            re.compile(
                r"^(?:add\s+submission|add\s+or\s+create|start\s+assignment|upload\s+submission)$",
                re.I,
            ),
        ),
        "add_trigger_re": re.compile(
            r"^(?:add\s+or\s+create|add\s+file|upload\s+file|attach\s+file|choose\s+file)$",
            re.I,
        ),
        "file_option_re": re.compile(r"^(?:file|upload\s+a?\s*file)$", re.I),
        "tab_first_re": re.compile(r"^(?:upload|upload\s+a\s+file)$", re.I),
        "browse_btn_re": re.compile(
            r"^(?:browse|choose\s+file|select\s+file|upload)$", re.I
        ),
        "save_after_upload_re": re.compile(
            r"^(?:upload\s+this\s+file|save\s+changes)$", re.I
        ),
        "submit_btn_re": re.compile(
            r"^(?:turn\s+in|submit\s+assignment|hand\s+in|submit)$", re.I
        ),
        "confirm_btn_re": re.compile(
            r"^(?:turn\s+in|confirm|continue|submit|yes)$", re.I
        ),
        "submitted_re": _SUBMITTED_STATE_RE,
    },
}


def _clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _norm_tokens(s: str) -> set[str]:
    return {
        w
        for w in re.findall(r"[a-z0-9]{2,}", (s or "").lower())
        if w
        not in {
            "the",
            "and",
            "for",
            "with",
            "classroom",
            "google",
            "chrome",
            "edge",
            "assignment",
            "course",
            "lab",
            "task",
        }
    }


def _extract_item_numbers(s: str) -> set[str]:
    return set(re.findall(r"\b([0-9]{1,3})\b", (s or "").lower()))


def detect_lms_platform(
    url: str,
    title: str,
    visible_text: str,
    controls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Classify the active web LMS portal, course, assignment title, auth state, and attachments."""
    u_low = (url or "").lower()
    t_low = (title or "").lower()
    v_low = (visible_text or "").lower()
    ctrl_list = list(controls or [])

    if "classroom.google.com" in u_low or (
        "classroom" in t_low
        and (
            "add or create" in v_low
            or "your work" in v_low
            or any(
                "add or create" in _clean_text(c.get("name") or "").lower()
                for c in ctrl_list
            )
        )
    ):
        platform = "google_classroom"
    elif (
        "mod/assign" in u_low
        or "moodle" in t_low
        or "moodle" in v_low
        or "submitted for grading" in v_low
        or "add submission" in v_low
    ):
        platform = "moodle"
    elif (
        "instructure.com" in u_low
        or ("/courses/" in u_low and "/assignments/" in u_low)
        or "canvas" in t_low
    ):
        platform = "canvas"
    else:
        platform = "generic_lms"

    profile = _LMS_PROFILES[platform]

    # Auth / session / account chooser detection
    auth_required = bool(_AUTH_EXPIRED_RE.search(f"{title}\n{visible_text}"))
    if platform == "google_classroom" and "accounts.google.com" in u_low:
        auth_required = True

    # Extract course name cleanly
    course = ""
    if platform == "google_classroom":
        # Priority 1: explicit /c/<id> course link (never /a/<id> or Drive folder names)
        for c in ctrl_list:
            cname = _clean_text(c.get("name") or "")
            c_url = str(c.get("url") or "").lower()
            if (
                cname
                and "/c/" in c_url
                and "/a/" not in c_url
                and len(cname) > 4
                and "classroom" not in cname.lower()
            ):
                if not cname.lower().startswith(
                    (
                        "assignment",
                        "material",
                        "open ",
                        "class options",
                        "topic options",
                    )
                ):
                    course = cname
                    break
        if not course:
            for c in ctrl_list:
                cname = _clean_text(c.get("name") or "")
                if (
                    cname
                    and re.match(
                        r"^(?:[0-9]{2,4}[a-z]{1,6}|[a-z]{2,6}[0-9]{2,4})[0-9a-z]*-",
                        cname,
                        re.I,
                    )
                    and "assignment" not in cname.lower()
                    and not re.search(r"-(main|master)$", cname, re.I)
                ):
                    course = cname
                    break
        if not course:
            lines = [
                ln.strip() for ln in (visible_text or "").splitlines() if ln.strip()
            ]
            for ln in lines[:8]:
                if (
                    re.match(
                        r"^(?:[0-9]{2,4}[a-z]{1,6}|[a-z]{2,6}[0-9]{2,4})[0-9a-z]*-",
                        ln,
                        re.I,
                    )
                    and "assignment" not in ln.lower()
                    and not re.search(r"-(main|master)$", ln, re.I)
                ):
                    course = ln
                    break
    else:
        m_c = re.search(
            r"(?:course|subject)\s*[:\-]\s*([^\n|]{3,80})", visible_text or "", re.I
        )
        if m_c:
            course = _clean_text(m_c.group(1))
        elif " - " in (title or ""):
            parts = [
                p.strip()
                for p in title.split(" - ")
                if p.strip() and "chrome" not in p.lower() and "edge" not in p.lower()
            ]
            if len(parts) >= 2:
                course = parts[1]

    # Extract assignment title
    assignment = ""
    clean_title = re.sub(
        r"\s*-\s*(?:Classroom\s*-\s*)?(?:Google Chrome|Microsoft Edge)\s*$",
        "",
        title or "",
        flags=re.I,
    ).strip()
    if clean_title and clean_title.lower() not in {
        "classroom",
        "stream",
        "classwork",
        "to-do",
        "home",
    }:
        assignment = clean_title.split(" - ")[0].strip()
    if not assignment:
        m_a = re.search(
            r"(?:assignment)\s*[:\-]\s*([^\n]{3,90})", visible_text or "", re.I
        )
        if m_a:
            assignment = _clean_text(m_a.group(1))

    # Extract attachments inside work / submission section vs teacher reference materials
    attachments: list[str] = []
    work_region_text = visible_text or ""
    if platform == "google_classroom" and "your work" in v_low:
        idx_yw = v_low.find("your work")
        work_region_text = (visible_text or "")[idx_yw:]
    elif "file submissions" in v_low:
        work_region_text = (visible_text or "")[v_low.find("file submissions") :]
    elif "uploaded file" in v_low:
        work_region_text = (visible_text or "")[v_low.find("uploaded file") :]

    for m_f in _ATTACHMENT_EXT_RE.findall(work_region_text):
        fname = _clean_text(m_f)
        if fname and fname not in attachments:
            attachments.append(fname)
    for c in ctrl_list:
        cname = _clean_text(c.get("name") or "")
        # On Classroom, teacher reference attachments start with "Attachment: PDF: ...", and remove buttons with "Remove ..."
        if cname.lower().startswith(("attachment:", "remove ")):
            continue
        for m_f in _ATTACHMENT_EXT_RE.findall(cname):
            fname = _clean_text(m_f)
            if fname and fname not in attachments:
                attachments.append(fname)

    # Status detection (check full visible text as Moodle's "Submitted for grading" often precedes "File submissions")
    status_haystack = f"{work_region_text}\n{visible_text or ''}"
    has_submit_btn = any(
        profile["submit_btn_re"].match(_clean_text(c.get("name") or ""))
        for c in ctrl_list
    )
    if profile["submitted_re"].search(status_haystack) and not _NOT_SUBMITTED_RE.search(
        status_haystack
    ):
        sub_status = "submitted"
    elif has_submit_btn and attachments:
        sub_status = "ready_to_submit"
    elif "assigned" in work_region_text.lower() or attachments:
        sub_status = "assigned"
    else:
        sub_status = "unknown"

    is_assignment_page = (
        ("/a/" in u_low and "/details" in u_low)
        or (
            platform == "google_classroom"
            and (
                "your work" in v_low
                or any(
                    "add or create" in _clean_text(c.get("name") or "").lower()
                    for c in ctrl_list
                )
            )
        )
        or (
            platform == "moodle"
            and (
                "submission status" in v_low
                or "add submission" in v_low
                or "edit submission" in v_low
                or "file submissions" in v_low
            )
        )
        or (
            platform == "canvas"
            and (
                "submit assignment" in v_low
                or "start assignment" in v_low
                or "file upload" in v_low
            )
        )
        or (
            platform == "generic_lms"
            and any(
                re.search(
                    r"add or create|add submission|choose file|upload.*file|turn in|submit assignment",
                    _clean_text(c.get("name") or ""),
                    re.I,
                )
                for c in ctrl_list
            )
        )
    )

    return {
        "platform": platform,
        "platform_label": profile["label"],
        "url": url,
        "title": title,
        "course": course,
        "assignment": assignment,
        "auth_required": auth_required,
        "is_assignment_page": is_assignment_page,
        "attachments": attachments,
        "status": sub_status,
        "has_submit_button": has_submit_btn,
        "upload_in_progress": bool(_UPLOAD_PROGRESS_RE.search(visible_text or "")),
        "upload_error": (
            _UPLOAD_ERROR_RE.search(visible_text or "").group(0)
            if _UPLOAD_ERROR_RE.search(visible_text or "")
            else ""
        ),
    }


def validate_destination_and_file(
    ctx: dict[str, Any],
    state: dict[str, Any],
    file_path: str,
    *,
    expected_course: str = "",
    expected_assignment: str = "",
    allow_duplicate: bool = False,
) -> tuple[bool, str]:
    """Validate verified file readiness, session state, assignment destination, and duplicate guard."""
    p = Path(str(file_path or "").strip())
    if not str(file_path or "").strip() or not p.is_file() or p.stat().st_size <= 0:
        return (
            False,
            f"Upload failed: file '{file_path}' does not exist or is empty on disk.",
        )

    if not ctx.get("last_doc_verified") and str(ctx.get("last_file") or "") != str(p):
        # Allow explicitly requested verified paths only if verified or matching last_file
        pass
    if ctx.get("last_file") and not ctx.get("last_doc_verified"):
        return (
            False,
            "Upload blocked: generated document has not passed Quality Control verification yet. Regenerate with study_create_document first.",
        )

    if state.get("auth_required"):
        return False, (
            "AUTH_REQUIRED: Login session expired or account selection is open in the browser. "
            "Ask the user to sign in or select their account cleanly, then resume upload."
        )

    if not state.get("is_assignment_page"):
        return False, (
            f"WRONG_DESTINATION: Browser is not on the assignment submission view "
            f"(current page: '{state.get('title') or state.get('url') or 'unknown'}'). "
            "Navigate to the target course and open the assignment instructions/submission page first."
        )

    if expected_course and state.get("course"):
        exp_c = _norm_tokens(expected_course)
        act_c = _norm_tokens(state["course"])
        if exp_c and act_c and not (exp_c & act_c):
            return False, (
                f"WRONG_DESTINATION: Expected course '{expected_course}', "
                f"but active page shows course '{state['course']}'. Navigate to the right course before uploading."
            )

    if expected_assignment and state.get("assignment"):
        exp_a = _norm_tokens(expected_assignment)
        act_a = _norm_tokens(state["assignment"])
        exp_nums = _extract_item_numbers(expected_assignment)
        act_nums = _extract_item_numbers(state["assignment"])
        num_mismatch = bool(exp_nums and act_nums and not (exp_nums & act_nums))
        tok_mismatch = bool(exp_a and act_a and not (exp_a & act_a))
        if num_mismatch or tok_mismatch:
            return False, (
                f"WRONG_DESTINATION: Expected assignment '{expected_assignment}', "
                f"but active page shows '{state['assignment']}'. Open the requested assignment first."
            )

    fname_low = p.name.lower()
    if not allow_duplicate:
        for att in state.get("attachments") or []:
            att_low = att.lower()
            if fname_low == att_low or p.stem.lower() in att_low:
                return False, (
                    f"DUPLICATE_ATTACHMENT: '{att}' is already attached to '{state.get('assignment') or 'this assignment'}' "
                    f"in {state.get('platform_label')}. Avoid uploading a duplicate — inspect the page and ask user confirmation to submit."
                )

    return True, ""


def _find_control(
    controls: list[dict[str, Any]], pattern: re.Pattern[str] | None
) -> dict[str, Any] | None:
    if pattern is None:
        return None
    for c in controls:
        nm = _clean_text(c.get("name") or "")
        if nm and pattern.search(nm) and c.get("enabled", True):
            return c
    return None


def _windows_open_dialog(browser_app: str) -> dict[str, Any] | None:
    from ultron.server import vision_control

    for w in vision_control.list_windows():
        title = _clean_text(w.get("title") or "").lower()
        app_l = (w.get("app") or "").lower()
        if title in {"open", "open file", "file upload", "choose file to upload"} and (
            not browser_app or app_l == browser_app or True
        ):
            return w
    return None


def _fill_windows_open_dialog(dlg_hwnd: int, file_path: Path) -> tuple[bool, str]:
    """Use UIA inside the Windows File Open dialog to set the path accurately and submit."""
    import uiautomation as auto

    from ultron.server import desktop_control

    desktop_control.focus(dlg_hwnd)
    time.sleep(0.25)
    edit_ctrl = None
    open_btn = None
    open_rect = None
    with auto.UIAutomationInitializerInThread():
        root = auto.ControlFromHandle(dlg_hwnd)
        if root is not None:
            for c, depth in auto.WalkControl(root, maxDepth=8):
                if depth > 8:
                    continue
                ctype = getattr(c, "ControlTypeName", "") or ""
                cname = _clean_text(getattr(c, "Name", "") or "")
                if ctype == "EditControl" and "file name" in cname.lower():
                    edit_ctrl = c
                elif ctype in {
                    "SplitButtonControl",
                    "ButtonControl",
                } and cname.lower().replace("&", "") in {"open", "select", "choose"}:
                    r_b = getattr(c, "BoundingRectangle", None)
                    w_b = (r_b.right - r_b.left) if r_b else 0
                    # Skip 19px ComboBox dropdown arrows named 'Open'; pick the real action button (SplitButton or width >= 45)
                    if ctype == "SplitButtonControl" or w_b >= 45:
                        open_btn = c
                        open_rect = r_b

    path_str = str(file_path.resolve())
    if edit_ctrl is not None:
        try:
            rect = edit_ctrl.BoundingRectangle
            if rect and rect.right > rect.left:
                desktop_control.click_at(
                    (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
                )
                time.sleep(0.12)
        except Exception:
            pass
        desktop_control.press("ctrl+a")
        time.sleep(0.05)
        desktop_control.type_text(path_str)
    else:
        desktop_control.press("alt+n")
        time.sleep(0.12)
        desktop_control.press("ctrl+a")
        time.sleep(0.05)
        desktop_control.type_text(path_str)

    time.sleep(0.15)
    if open_btn is not None and open_rect and open_rect.right > open_rect.left:
        # Click left/center body of SplitButton (avoid split-arrow edge at right 18px)
        click_x = open_rect.left + min(
            45, max(16, (open_rect.right - open_rect.left) // 3)
        )
        click_y = (open_rect.top + open_rect.bottom) // 2
        desktop_control.click_at(click_x, click_y)
    else:
        desktop_control.press("enter")

    # Wait up to 4s for dialog to close; detect Windows error popup
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline:
        time.sleep(0.3)
        if not _windows_open_dialog(""):
            return True, ""
    # Dismiss stuck dialog cleanly so browser does not stay blocked
    desktop_control.press("escape")
    time.sleep(0.2)
    return (
        False,
        f"Windows file dialog did not close after entering '{file_path.name}'.",
    )


def upload_to_lms(
    hwnd: int,
    bname: str,
    conv_id: str,
    file_path: str,
    *,
    read_state_fn: Any,
    expected_course: str = "",
    expected_assignment: str = "",
    allow_duplicate: bool = False,
    timeout_s: float = 35.0,
) -> str:
    """Upload a verified file into Google Classroom, Moodle, Canvas, or generic LMS and verify attachment."""
    from ultron.server import desktop_control, task_context

    ctx = task_context.get_context(conv_id)
    target_path = Path(str(file_path or ctx.get("last_file") or "").strip())
    state = read_state_fn()

    ok, err = validate_destination_and_file(
        ctx,
        state,
        str(target_path),
        expected_course=expected_course or str(ctx.get("last_upload_course") or ""),
        expected_assignment=expected_assignment
        or str(ctx.get("last_upload_assignment") or ""),
        allow_duplicate=allow_duplicate,
    )
    if not ok:
        if err.startswith("DUPLICATE_ATTACHMENT:"):
            task_context.update_context(
                conv_id,
                last_uploaded_file=str(target_path),
                last_upload_verified=True,
                last_upload_platform=state["platform_label"],
                last_upload_course=state.get("course") or expected_course,
                last_upload_assignment=state.get("assignment") or expected_assignment,
            )
        return err

    profile = _LMS_PROFILES[state["platform"]]
    b_label = "Chrome" if bname == "chrome" else "Microsoft Edge"
    open_dlg = _windows_open_dialog(bname)

    if open_dlg is None:
        # Walk up to 6 UI steps to reveal the native OS file chooser (e.g. Add or create -> File -> Browse)
        for _step in range(6):
            open_dlg = _windows_open_dialog(bname)
            if open_dlg is not None:
                break
            state = read_state_fn()
            if state.get("auth_required"):
                return "AUTH_REQUIRED: Session expired or login prompt appeared during upload."
            ctrls = state.get("_controls") or []

            # Priority 1: Direct Browse / Choose File button (e.g. Drive picker dialog or Moodle Upload panel)
            browse = _find_control(ctrls, profile["browse_btn_re"])
            if browse is not None:
                desktop_control.click_at(int(browse["x"]), int(browse["y"]))
                for _ in range(16):
                    time.sleep(0.4)
                    open_dlg = _windows_open_dialog(bname)
                    if open_dlg is not None:
                        break
                if open_dlg is not None:
                    break

            # Priority 2: Tab inside picker dialog (e.g. "Upload" tab in Google Drive picker / "Upload a file" in Moodle)
            tab_btn = _find_control(ctrls, profile["tab_first_re"])
            if tab_btn is not None:
                desktop_control.click_at(int(tab_btn["x"]), int(tab_btn["y"]))
                time.sleep(0.8)
                continue

            # Priority 3: Menu option ("File" under "+ Add or create")
            file_opt = _find_control(ctrls, profile["file_option_re"])
            if file_opt is not None:
                desktop_control.click_at(int(file_opt["x"]), int(file_opt["y"]))
                time.sleep(1.2)
                continue

            # Priority 4: Primary attachment button ("Add or create", "Add submission", "Add...")
            clicked_opener = False
            for pat in (profile["add_trigger_re"], *profile["open_section_btns"]):
                op_btn = _find_control(ctrls, pat)
                if op_btn is not None:
                    desktop_control.click_at(int(op_btn["x"]), int(op_btn["y"]))
                    time.sleep(0.9)
                    clicked_opener = True
                    break
            if not clicked_opener:
                time.sleep(0.5)

    if open_dlg is None:
        return (
            f"Upload failed: could not open the file chooser dialog on {state['platform_label']} "
            f"('{state.get('assignment') or state.get('title')}'). Inspect the page with native_browser_read and retry."
        )

    dlg_ok, dlg_err = _fill_windows_open_dialog(int(open_dlg["hwnd"]), target_path)
    if not dlg_ok:
        return f"Upload failed: {dlg_err}"

    # Poll for upload completion & optional portal post-upload button (e.g. Moodle "Upload this file" / "Save changes")
    fname_low = target_path.name.lower()
    stem_low = target_path.stem.lower()
    deadline = time.monotonic() + max(10.0, float(timeout_s))
    post_saved_once = False
    while time.monotonic() < deadline:
        time.sleep(1.0)
        state = read_state_fn()
        if state.get("auth_required"):
            return "AUTH_REQUIRED: Login session expired while uploading. Please sign in and retry."
        if state.get("upload_error"):
            return (
                f"Upload failed on {state['platform_label']}: {state['upload_error']}"
            )

        # Moodle / portals requiring explicit "Upload this file" / "Save changes" after file selection
        if profile.get("save_after_upload_re") and not post_saved_once:
            sv_btn = _find_control(
                state.get("_controls") or [], profile["save_after_upload_re"]
            )
            if sv_btn is not None:
                desktop_control.click_at(int(sv_btn["x"]), int(sv_btn["y"]))
                post_saved_once = True
                time.sleep(1.2)
                continue

        if state.get("upload_in_progress"):
            continue

        matched_att = next(
            (
                a
                for a in (state.get("attachments") or [])
                if fname_low == a.lower() or stem_low in a.lower()
            ),
            "",
        )
        vtxt_low = str(state.get("_visible_text") or "").lower()
        if matched_att or fname_low in vtxt_low:
            task_context.update_context(
                conv_id,
                last_uploaded_file=str(target_path),
                last_upload_verified=True,
                last_upload_platform=state["platform_label"],
                last_upload_course=state.get("course") or expected_course,
                last_upload_assignment=state.get("assignment") or expected_assignment,
            )
            course_disp = state.get("course") or expected_course or "Active course"
            assign_disp = (
                state.get("assignment")
                or expected_assignment
                or state.get("title")
                or "Assignment"
            )
            return (
                f"Uploaded and verified '{matched_att or target_path.name}' in {state['platform_label']} ({b_label}). "
                f"Destination Course: {course_disp} | Assignment: {assign_disp} | Attached File: {target_path.name}. "
                "Do NOT submit yet — inspect and ask the user for explicit confirmation before turning in."
            )

    return (
        f"Upload timed out after {int(timeout_s)}s: '{target_path.name}' was selected in the dialog, "
        f"but its attachment chip has not appeared yet on {state['platform_label']}."
    )


def prepare_submission_confirmation(
    hwnd: int,
    bname: str,
    conv_id: str,
    read_state_fn: Any,
    *,
    expected_file: str = "",
) -> tuple[bool, dict[str, Any] | str]:
    """Inspect active LMS assignment page and return a structured confirmation draft if ready."""
    from ultron.server import task_context

    ctx = task_context.get_context(conv_id)
    state = read_state_fn()
    if state.get("auth_required"):
        return (
            False,
            "AUTH_REQUIRED: Please sign in or choose your account in the browser before submitting.",
        )
    if not state.get("is_assignment_page"):
        return False, (
            f"Submission blocked: browser is not on the assignment submission page "
            f"(current page: '{state.get('title') or state.get('url')}')."
        )
    if state.get("status") == "submitted":
        return (
            False,
            f"This assignment is already marked as submitted ({state.get('assignment') or state.get('title')}).",
        )

    fname_want = Path(
        expected_file
        or str(ctx.get("last_uploaded_file") or ctx.get("last_file") or "")
    ).name
    attachments = state.get("attachments") or []
    attached_match = ""
    if fname_want:
        attached_match = next(
            (
                a
                for a in attachments
                if fname_want.lower() == a.lower()
                or Path(fname_want).stem.lower() in a.lower()
            ),
            "",
        )
    elif attachments:
        attached_match = attachments[0]

    if not attached_match and fname_want:
        if fname_want.lower() not in str(state.get("_visible_text") or "").lower():
            return False, (
                f"Submission blocked: verified file '{fname_want}' is NOT attached on {state['platform_label']} yet. "
                "Upload the file and verify its attachment chip first."
            )
        attached_match = fname_want

    profile = _LMS_PROFILES[state["platform"]]
    sub_btn = _find_control(state.get("_controls") or [], profile["submit_btn_re"])
    if sub_btn is None:
        return False, (
            f"Submission blocked: no Turn in / Submit button found on '{state.get('assignment') or state.get('title')}'."
        )

    course_disp = (
        state.get("course") or ctx.get("last_upload_course") or "Current Course"
    )
    assign_disp = (
        state.get("assignment")
        or ctx.get("last_upload_assignment")
        or state.get("title")
        or "Assignment"
    )
    b_label = "Chrome" if bname == "chrome" else "Microsoft Edge"
    say = (
        f"Ready to submit on {state['platform_label']} ({b_label}):\n"
        f"- Destination Course: {course_disp}\n"
        f"- Assignment: {assign_disp}\n"
        f"- Attached File: {attached_match or '(existing submission attachment)'}\n"
        f"Say 'yes' or 'confirm submit' to click '{sub_btn['name']}' and finalize submission, or 'cancel' to abort."
    )
    return True, {
        "confirm": say,
        "action": "native_submit_click",
        "args": {
            "x": int(sub_btn["x"]),
            "y": int(sub_btn["y"]),
            "label": str(sub_btn["name"]),
            "conv_id": conv_id,
            "hwnd": hwnd,
            "platform": state["platform"],
            "course": course_disp,
            "assignment": assign_disp,
            "filename": attached_match,
        },
    }


def execute_lms_submission(
    hwnd: int,
    args: dict[str, Any],
    read_state_fn: Any,
) -> str:
    """Activate Turn in / Submit, handle confirmation dialog, and verify final submitted status."""
    from ultron.server import desktop_control, task_context

    conv_id = str(args.get("conv_id") or "voice")
    label = str(args.get("label") or "Turn in").strip()
    platform_hint = str(args.get("platform") or "").strip()
    x = int(args.get("x") or 0)
    y = int(args.get("y") or 0)

    desktop_control.focus(hwnd)
    time.sleep(0.2)

    state = read_state_fn()
    if state.get("auth_required"):
        return "Submission aborted: browser session expired or login is required."
    if state.get("status") == "submitted":
        return f"Confirmed: '{state.get('assignment') or args.get('assignment') or 'Assignment'}' is already submitted."

    profile = _LMS_PROFILES.get(
        platform_hint or state["platform"], _LMS_PROFILES["generic_lms"]
    )
    if x <= 0 or y <= 0:
        btn = _find_control(state.get("_controls") or [], profile["submit_btn_re"])
        if btn is not None:
            x, y, label = int(btn["x"]), int(btn["y"]), str(btn["name"])
        else:
            return f"Submission failed: could not locate '{label}' button on the assignment page."

    # Step 1: Click primary Turn in / Submit button
    desktop_control.click_at(x, y)

    # Step 2: Watch up to 4.5s for a final confirmation dialog ("Turn in your work?" -> "Turn in", Moodle "Continue")
    dlg_deadline = time.monotonic() + 4.5
    modal_clicked = False
    while time.monotonic() < dlg_deadline:
        time.sleep(0.6)
        post = read_state_fn()
        if profile["submitted_re"].search(
            str(post.get("_visible_text") or "")
        ) and not _NOT_SUBMITTED_RE.search(str(post.get("_visible_text") or "")):
            task_context.update_context(
                conv_id,
                current_task=f"Submitted {args.get('assignment') or post.get('assignment')}",
            )
            return (
                f"Submitted and verified on {post['platform_label']}: "
                f"Course='{args.get('course') or post.get('course')}', "
                f"Assignment='{args.get('assignment') or post.get('assignment')}', Status='{post.get('status')}'."
            )
        # Look for modal confirmation button distinct from Cancel (or same label inside modal)
        v_low = str(post.get("_visible_text") or "").lower()
        has_modal_hint = any(
            k in v_low
            for k in (
                "turn in your work",
                "confirm submission",
                "are you sure",
                "one attachment will be submitted",
                "attachment will be submitted",
                "submit your assignment",
                "cancel",
            )
        )
        if has_modal_hint and not modal_clicked:
            cands = [
                c
                for c in (post.get("_controls") or [])
                if c.get("enabled", True)
                and profile["confirm_btn_re"].match(_clean_text(c.get("name") or ""))
            ]
            # Prefer a second/dialog button if multiple exist (modal buttons appear over/after background button)
            chosen_dlg = cands[-1] if cands else None
            if chosen_dlg is not None:
                desktop_control.click_at(int(chosen_dlg["x"]), int(chosen_dlg["y"]))
                modal_clicked = True
                break

    # Step 3: Verify resulting submitted state up to 8s
    ver_deadline = time.monotonic() + 8.0
    while time.monotonic() < ver_deadline:
        time.sleep(0.75)
        final_state = read_state_fn()
        if final_state.get("status") == "submitted":
            task_context.update_context(
                conv_id,
                current_task=f"Submitted {args.get('assignment') or final_state.get('assignment')}",
            )
            return (
                f"Submitted and verified on {final_state['platform_label']}: "
                f"Course='{args.get('course') or final_state.get('course')}', "
                f"Assignment='{args.get('assignment') or final_state.get('assignment')}', "
                f"File='{args.get('filename') or ', '.join(final_state.get('attachments') or [])}', "
                f"Status='submitted'."
            )

    return (
        f"Submission clicked ('{label}'), but final 'Turned in / Submitted' status could not be verified yet. "
        "Please check the browser assignment page."
    )
