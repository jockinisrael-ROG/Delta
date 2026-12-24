"""Phase 23 regression tests for LMS upload, confirmation, failure recovery, and open_file bridge."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch


def test_phase23_lms_platform_detection_classroom_moodle_canvas() -> None:
    """detect_lms_platform extracts course, assignment, attachments, auth state, and status uniformly."""
    from ultron.server import lms_submission

    cls_controls = [
        {
            "name": "25DC214-Robotics and Programming-2026-2-B3 Batch 3",
            "url": "https://classroom.google.com/c/ODk0",
        },
        {
            "name": "Attachment: PDF: Automation_IoT_Robotics_Notes.pdf",
            "type": "Hyperlink",
        },
        {"name": "Assignment_Answers.docx", "type": "Hyperlink"},
        {"name": "Turn in", "type": "Button", "x": 820, "y": 420, "enabled": True},
    ]
    cls_text = (
        "25DC214-Robotics and Programming-2026-2-B3 Batch 3\n"
        "Assignment-1\n"
        "Attachment: PDF: Automation_IoT_Robotics_Notes.pdf\n"
        "Your work\nAssigned\nAssignment_Answers.docx\nTurn in"
    )
    st_cls = lms_submission.detect_lms_platform(
        "classroom.google.com/c/ODk0/a/ODk1/details",
        "Assignment-1 - Classroom - Google Chrome",
        cls_text,
        cls_controls,
    )
    assert st_cls["platform"] == "google_classroom"
    assert "25DC214-Robotics and Programming" in st_cls["course"]
    assert st_cls["assignment"] == "Assignment-1"
    assert st_cls["attachments"] == [
        "Assignment_Answers.docx"
    ]  # excludes teacher Attachment: PDF reference
    assert st_cls["status"] == "ready_to_submit"
    assert st_cls["auth_required"] is False

    # Moodle portal detection
    moodle_controls = [
        {
            "name": "Add submission",
            "type": "Button",
            "x": 500,
            "y": 400,
            "enabled": True,
        },
        {"name": "Lab_Report.pdf", "type": "Hyperlink"},
        {
            "name": "Submit assignment",
            "type": "Button",
            "x": 520,
            "y": 460,
            "enabled": True,
        },
    ]
    moodle_text = (
        "Course: Embedded Systems\nSubmission status\nSubmitted for grading\n"
        "File submissions\nLab_Report.pdf"
    )
    st_mdl = lms_submission.detect_lms_platform(
        "lms.university.edu/mod/assign/view.php?id=42",
        "Lab 2 Submission - Embedded Systems - Moodle - Google Chrome",
        moodle_text,
        moodle_controls,
    )
    assert st_mdl["platform"] == "moodle"
    assert st_mdl["course"] == "Embedded Systems"
    assert st_mdl["status"] == "submitted"
    assert "Lab_Report.pdf" in st_mdl["attachments"]

    # Canvas portal detection
    st_cvs = lms_submission.detect_lms_platform(
        "school.instructure.com/courses/101/assignments/55",
        "Homework 3 - Canvas - Google Chrome",
        "Submit Assignment\nFile Upload\nSubmitted!",
        [
            {
                "name": "Submit Assignment",
                "type": "Button",
                "x": 400,
                "y": 300,
                "enabled": True,
            }
        ],
    )
    assert st_cvs["platform"] == "canvas"
    assert st_cvs["is_assignment_page"] is True


def test_phase23_validation_guards_and_failure_recovery(tmp_path: Path) -> None:
    """Reject unverified files, wrong course/assignment, duplicates, and expired sessions cleanly."""
    from ultron.server import lms_submission, task_context

    f = tmp_path / "Assignment_Answers.docx"
    f.write_bytes(b"docx-content")

    conv = "p23-guards"
    task_context.clear_context(conv)
    task_context.update_context(conv, last_file=str(f), last_doc_verified=False)

    base_state = {
        "platform": "google_classroom",
        "platform_label": "Google Classroom",
        "course": "25DC214-Robotics and Programming",
        "assignment": "Assignment-1",
        "is_assignment_page": True,
        "auth_required": False,
        "attachments": [],
    }
    # 1. Unverified doc blocked
    ok, msg = lms_submission.validate_destination_and_file(
        task_context.get_context(conv), base_state, str(f)
    )
    assert not ok and "Quality Control" in msg

    task_context.update_context(conv, last_doc_verified=True)

    # 2. Expired login / account chooser
    ok, msg = lms_submission.validate_destination_and_file(
        task_context.get_context(conv), {**base_state, "auth_required": True}, str(f)
    )
    assert not ok and msg.startswith("AUTH_REQUIRED:")

    # 3. Wrong page (not on assignment view)
    ok, msg = lms_submission.validate_destination_and_file(
        task_context.get_context(conv),
        {**base_state, "is_assignment_page": False},
        str(f),
    )
    assert not ok and msg.startswith("WRONG_DESTINATION:")

    # 4. Wrong course mismatch
    ok, msg = lms_submission.validate_destination_and_file(
        task_context.get_context(conv),
        base_state,
        str(f),
        expected_course="Discrete Mathematics",
    )
    assert not ok and msg.startswith("WRONG_DESTINATION:")

    # 5. Wrong assignment mismatch
    ok, msg = lms_submission.validate_destination_and_file(
        task_context.get_context(conv),
        base_state,
        str(f),
        expected_assignment="Assignment-4 Final Exam",
    )
    assert not ok and msg.startswith("WRONG_DESTINATION:")

    # 6. Duplicate attachment detected
    ok, msg = lms_submission.validate_destination_and_file(
        task_context.get_context(conv),
        {**base_state, "attachments": ["Assignment_Answers.docx"]},
        str(f),
    )
    assert not ok and msg.startswith("DUPLICATE_ATTACHMENT:")
    task_context.clear_context(conv)


def test_phase23_delayed_upload_and_confirmed_modal_submission(tmp_path: Path) -> None:
    """Upload polls past delayed progress, prepares full confirmation prompt, clicks modal, and verifies status."""
    from ultron.server import lms_submission, task_context

    f = tmp_path / "Assignment_Answers.docx"
    f.write_bytes(b"verified-docx")
    conv = "p23-flow"
    task_context.clear_context(conv)
    task_context.update_context(conv, last_file=str(f), last_doc_verified=True)

    # Sequence of UI states for upload: initial assignment page -> upload in progress -> completed chip
    upload_states = iter(
        [
            {
                "platform": "google_classroom",
                "platform_label": "Google Classroom",
                "url": "classroom.google.com/c/1/a/2/details",
                "title": "Practice Assignment",
                "course": "CS101 Test Course",
                "assignment": "Practice Assignment",
                "auth_required": False,
                "is_assignment_page": True,
                "attachments": [],
                "status": "assigned",
                "upload_in_progress": False,
                "upload_error": "",
                "_controls": [
                    {"name": "Add or create", "x": 800, "y": 350, "enabled": True}
                ],
                "_visible_text": "Your work\nAssigned",
            },
            {
                "platform": "google_classroom",
                "platform_label": "Google Classroom",
                "url": "classroom.google.com/c/1/a/2/details",
                "title": "Practice Assignment",
                "course": "CS101 Test Course",
                "assignment": "Practice Assignment",
                "auth_required": False,
                "is_assignment_page": True,
                "attachments": [],
                "status": "assigned",
                "upload_in_progress": True,
                "upload_error": "",
                "_controls": [{"name": "Browse", "x": 500, "y": 360, "enabled": True}],
                "_visible_text": "Insert files using Google Drive\nBrowse",
            },
            {
                "platform": "google_classroom",
                "platform_label": "Google Classroom",
                "url": "classroom.google.com/c/1/a/2/details",
                "title": "Practice Assignment",
                "course": "CS101 Test Course",
                "assignment": "Practice Assignment",
                "auth_required": False,
                "is_assignment_page": True,
                "attachments": [],
                "status": "assigned",
                "upload_in_progress": True,
                "upload_error": "",
                "_controls": [
                    {"name": "Turn in", "x": 800, "y": 420, "enabled": False}
                ],
                "_visible_text": "Uploading Assignment_Answers.docx 65%",
            },
            {
                "platform": "google_classroom",
                "platform_label": "Google Classroom",
                "url": "classroom.google.com/c/1/a/2/details",
                "title": "Practice Assignment",
                "course": "CS101 Test Course",
                "assignment": "Practice Assignment",
                "auth_required": False,
                "is_assignment_page": True,
                "attachments": ["Assignment_Answers.docx"],
                "status": "ready_to_submit",
                "upload_in_progress": False,
                "upload_error": "",
                "_controls": [
                    {
                        "name": "Assignment_Answers.docx",
                        "x": 780,
                        "y": 360,
                        "enabled": True,
                    },
                    {"name": "Turn in", "x": 800, "y": 420, "enabled": True},
                ],
                "_visible_text": "Your work\nAssigned\nAssignment_Answers.docx\nTurn in",
            },
        ]
    )

    last_st = None

    def _read_up():
        nonlocal last_st
        try:
            last_st = next(upload_states)
        except StopIteration:
            pass
        return last_st

    clicks: list[tuple[int, int]] = []
    with (
        patch(
            "ultron.server.desktop_control.click_at",
            side_effect=lambda x, y: clicks.append((x, y)) or "ok",
        ),
        patch.object(
            lms_submission,
            "_windows_open_dialog",
            side_effect=[None, {"hwnd": 999, "title": "Open"}],
        ),
        patch.object(
            lms_submission, "_fill_windows_open_dialog", return_value=(True, "")
        ),
        patch("time.sleep", return_value=None),
    ):
        up_res = lms_submission.upload_to_lms(
            123, "chrome", conv, str(f), read_state_fn=_read_up, timeout_s=12.0
        )

    assert up_res.startswith("Uploaded and verified 'Assignment_Answers.docx'")
    assert "CS101 Test Course" in up_res
    assert task_context.get_context(conv)["last_upload_verified"] is True

    # Prepare submission confirmation MUST display course, assignment, and attached file
    ok_prep, prep = lms_submission.prepare_submission_confirmation(
        123, "chrome", conv, lambda: last_st
    )
    assert ok_prep is True and isinstance(prep, dict)
    assert "CS101 Test Course" in prep["confirm"]
    assert "Practice Assignment" in prep["confirm"]
    assert "Assignment_Answers.docx" in prep["confirm"]

    # Execute submission MUST click Turn in, click confirmation modal, and verify Turned in state
    sub_states = iter(
        [
            last_st,
            {
                **last_st,
                "_controls": [
                    {"name": "Turn in", "x": 800, "y": 420, "enabled": True},
                    {"name": "Cancel", "x": 520, "y": 480, "enabled": True},
                    {"name": "Turn in", "x": 620, "y": 480, "enabled": True},
                ],
                "_visible_text": "Turn in your work? One attachment will be submitted for Practice Assignment. Cancel Turn in",
            },
            {
                **last_st,
                "status": "submitted",
                "_controls": [
                    {"name": "Unsubmit", "x": 800, "y": 420, "enabled": True}
                ],
                "_visible_text": "Your work\nTurned in\nAssignment_Answers.docx\nUnsubmit",
            },
        ]
    )
    sub_clicks: list[tuple[int, int]] = []
    with (
        patch("ultron.server.desktop_control.focus", return_value="ok"),
        patch(
            "ultron.server.desktop_control.click_at",
            side_effect=lambda x, y: sub_clicks.append((x, y)) or "ok",
        ),
        patch("time.sleep", return_value=None),
    ):
        sub_res = lms_submission.execute_lms_submission(
            123, prep["args"], lambda: next(sub_states)
        )
    assert "Submitted and verified" in sub_res
    assert (800, 420) in sub_clicks and (620, 480) in sub_clicks
    task_context.clear_context(conv)


def test_phase23_open_file_desktop_bridge_forwarding(tmp_path: Path) -> None:
    """open_file forwards over desktop_bridge when running outside WinSta0\\Default and verifies visibility."""
    from ultron.server import assistant_tools, desktop_bridge

    doc = tmp_path / "Assignment_Answers.docx"
    doc.write_bytes(b"docx")

    with (
        patch.object(
            desktop_bridge,
            "session_environment",
            return_value={"is_interactive_default": False},
        ),
        patch.object(
            desktop_bridge,
            "maybe_forward",
            return_value=(
                True,
                "Opened Assignment_Answers.docx visibly (Assignment_Answers.docx - Word).",
            ),
        ) as fwd,
    ):
        res = assistant_tools.run(
            "open_file", {"path": str(doc)}, "open Assignment_Answers.docx"
        )
        assert "Opened Assignment_Answers.docx visibly" in res
        fwd.assert_called_once()
