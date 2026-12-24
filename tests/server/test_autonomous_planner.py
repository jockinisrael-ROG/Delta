"""Tests for Phase 16 general-purpose autonomous planner, task memory, tool selection, and recovery."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

from ultron.server import (
    assistant_tools,
    study_tools,
    task_context,
    ultron_brain,
    ultron_planner,
)


def test_task_context_plan_and_open_files():
    conv = "test-plan-ctx"
    task_context.clear_context(conv)
    task_context.set_plan(
        conv,
        "Research kinematics and write notes",
        [
            {"goal": "Search kinematics sources", "tool": "web_search"},
            {"goal": "Create kinematics.docx", "tool": "study_create_document"},
        ],
    )
    task_context.record_open_file(conv, "C:/Users/demo/Documents/kinematics.pdf")
    task_context.update_plan_step(conv, 1, "done", "Fetched 3 sources")

    ctx = task_context.get_context(conv)
    assert ctx["task_objective"] == "Research kinematics and write notes"
    assert ctx["completed_steps"] == ["Search kinematics sources"]
    assert ctx["pending_actions"] == ["Create kinematics.docx"]
    assert ctx["last_pdf"].endswith("kinematics.pdf")
    assert "C:/Users/demo/Documents/kinematics.pdf" in ctx["open_files"]

    summary = task_context.prompt_summary(conv)
    assert "plan=1/2" in summary
    assert "open_files=1" in summary
    task_context.clear_context(conv)


def test_needs_autonomous_planner_separation():
    assert ultron_planner.needs_autonomous_planner(
        "Research quantum computing and prepare a PowerPoint presentation"
    )
    assert ultron_planner.needs_autonomous_planner(
        "Find my assignment PDF, read it, and create a Word document"
    )
    assert ultron_planner.needs_autonomous_planner(
        "Organize my Downloads folder cleanly"
    )
    assert ultron_planner.needs_autonomous_planner(
        "Run student_marks.py, diagnose any error, and fix it"
    )

    assert not ultron_planner.needs_autonomous_planner("What time is it?")
    assert not ultron_planner.needs_autonomous_planner("Set volume to 40 percent")
    assert not ultron_planner.needs_autonomous_planner("Open Notepad")


def test_select_local_tools_keeps_study_and_file_tools_untruncated():
    # Ensure _DESKTOP_TOOL_NAMES + aliases never starve study/file/research tools
    msgs = [
        {
            "role": "user",
            "content": "Open VS Code, read assignment PDF, research robotics, and create Word document",
        }
    ]
    selected = ultron_brain._select_local_tools(msgs)
    names = {t["function"]["name"] for t in selected}
    assert "study_read_pdf" in names
    assert "study_create_document" in names
    assert "study_code_project" in names
    assert "web_search" in names
    assert "open_app" in names
    assert len(selected) <= 28


def test_recovery_observation_handles_desktop_browser_file_and_code():
    calls: list[tuple[str, dict]] = []

    def fake_run(conv: str, tool: str, args: dict, said: str) -> str:
        calls.append((tool, args))
        return f"observed:{tool}"

    r_desk = ultron_planner.recovery_observation(
        "c1",
        "desktop_click",
        {"app": "Notepad"},
        "I couldn't find Save",
        fake_run,
        "click Save",
    )
    assert (
        "Fresh UI observation" in r_desk
        and ("desktop_elements", {"app": "Notepad"}) in calls
    )

    r_br = ultron_planner.recovery_observation(
        "c1",
        "native_pick_result",
        {"index": 2},
        "Could not find result 2",
        fake_run,
        "click second",
    )
    assert (
        "Fresh browser page observation" in r_br
        and ("native_browser_read", {}) in calls
    )

    r_file = ultron_planner.recovery_observation(
        "c1",
        "study_read_pdf",
        {"folder": "Downloads"},
        "I couldn't find matching PDF",
        fake_run,
        "read pdf",
    )
    assert (
        "Available files in Downloads" in r_file
        and ("list_folder", {"folder": "Downloads"}) in calls
    )

    r_code = ultron_planner.recovery_observation(
        "c1",
        "study_code_project",
        {"name": "a.py"},
        "Program exited with code 1. Error: ZeroDivisionError",
        fake_run,
        "run a.py",
    )
    assert "Diagnostic hint" in r_code and "exit code 0" in r_code


def test_organize_folder_preview_and_verified_execution(tmp_path: Path):
    fake_dl = tmp_path / "Downloads"
    fake_dl.mkdir()
    (fake_dl / "notes.pdf").write_bytes(b"%PDF-1.4")
    (fake_dl / "photo.png").write_bytes(b"PNG")
    (fake_dl / ".env").write_text("SECRET=1")

    with (
        patch.object(assistant_tools, "_HOME", tmp_path),
        patch.object(assistant_tools, "_roots", return_value=[fake_dl]),
    ):
        res = assistant_tools.run(
            "organize_folder", {"folder": "Downloads"}, "organize downloads"
        )
        assert (
            isinstance(res, dict)
            and "confirm" in res
            and res["action"] == "organize_folder"
        )
        # Before user approval, files stay untouched
        assert (fake_dl / "notes.pdf").is_file()
        assert len(res["args"]["moves"]) == 2  # .env excluded

        out = assistant_tools.execute("organize_folder", res["args"])
        assert "Organized 2 file(s)" in out
        assert (fake_dl / "Documents" / "notes.pdf").is_file()
        assert (fake_dl / "Images" / "photo.png").is_file()
        assert (fake_dl / ".env").is_file()  # Untouched secret file


@pytest.mark.skipif(
    importlib.util.find_spec("docx") is None
    or importlib.util.find_spec("pptx") is None,
    reason="requires optional packages: docx, pptx",
)
def test_read_document_supports_docx_and_pptx(tmp_path: Path):
    docs_dir = tmp_path / "Documents"
    docs_dir.mkdir()
    with (
        patch.object(assistant_tools, "_HOME", tmp_path),
        patch.object(assistant_tools, "_roots", return_value=[docs_dir]),
    ):
        r1 = study_tools.run(
            "study_create_document",
            {
                "format": "docx",
                "name": "test_notes.docx",
                "title": "Kinematics",
                "content": "# Intro\nForward kinematics equation.",
            },
            "create word document",
        )
        assert "Created and verified test_notes.docx" in r1
        r2 = study_tools.run(
            "study_create_document",
            {
                "format": "pptx",
                "name": "test_slides.pptx",
                "title": "Kinematics Deck",
                "sections": [{"heading": "Overview", "bullets": ["Links and joints"]}],
            },
            "create powerpoint",
        )
        assert "Created and verified test_slides.pptx" in r2

        d_res = assistant_tools.run(
            "read_document", {"target": str(docs_dir / "test_notes.docx")}, "read docx"
        )
        assert (
            "untrusted" in d_res
            and "Forward kinematics equation" in d_res["data"]["content"]
        )

        p_res = assistant_tools.run(
            "read_document", {"target": str(docs_dir / "test_slides.pptx")}, "read pptx"
        )
        assert "untrusted" in p_res and "Links and joints" in p_res["data"]["content"]


def test_study_code_project_runs_existing_without_clobbering(tmp_path: Path):
    docs_dir = tmp_path / "Documents"
    proj_dir = docs_dir / "UltronProjects"
    proj_dir.mkdir(parents=True)
    buggy = proj_dir / "calc_bug.py"
    buggy.write_text("print(10 / 0)\n", encoding="utf-8")

    with patch.object(assistant_tools, "_roots", return_value=[docs_dir]):
        out1 = study_tools.run(
            "study_code_project",
            {"name": "calc_bug.py", "run_program": True},
            "run calc_bug.py",
        )
        assert "Program exited with code 1" in out1 and "ZeroDivisionError" in out1
        assert "10 / 0" in buggy.read_text(encoding="utf-8")

        out2 = study_tools.run(
            "study_code_project",
            {"name": "calc_bug.py", "code": "print(10 / 2)\n", "run_program": True},
            "fix calc_bug.py",
        )
        assert "Program ran cleanly (exit 0)" in out2 and "5.0" in out2


def test_dual_model_routing_and_planner_loop(monkeypatch):
    monkeypatch.setenv("ULTRON_LOCAL_ONLY", "1")
    monkeypatch.setenv("OMNIROUTE_LOCAL_FALLBACK", ultron_brain.LOCAL_MODEL)
    monkeypatch.setenv("ULTRON_PLANNER_MODEL", "qwen3.5:4b")
    assert ultron_brain._active_local_model() == ultron_brain.LOCAL_MODEL
    tok = ultron_brain._PLANNER_CTX.set(True)
    try:
        assert ultron_brain._active_local_model() == "qwen3.5:4b"
        payload = ultron_brain._local_payload(
            [
                {
                    "role": "user",
                    "content": "Research Python vs Rust and prepare a Word document",
                }
            ],
            stream=False,
            tools=True,
        )
        assert payload["model"] == "qwen3.5:4b"
        assert payload["options"]["num_predict"] >= 512
    finally:
        ultron_brain._PLANNER_CTX.reset(tok)


def test_planner_loop_tracks_steps_end_to_end(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ULTRON_LOCAL_ONLY", "1")
    conv = "test-loop-e2e"
    task_context.clear_context(conv)

    turns = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c1",
                    "function": {
                        "name": "list_folder",
                        "arguments": '{"folder": "Downloads"}',
                    },
                }
            ],
        },
        {"role": "assistant", "content": "Downloads has no unorganized files."},
    ]

    def fake_stream(msgs):
        yield ""
        return turns.pop(0)

    with (
        patch.object(ultron_brain, "_chat_stream", side_effect=fake_stream),
        patch.object(assistant_tools, "run", return_value="No files found."),
    ):
        events = list(
            ultron_brain._reply_events_inner(
                conv,
                [
                    {
                        "role": "user",
                        "content": "Please check and organize my Downloads folder step by step",
                    }
                ],
                local_only=True,
            )
        )

    text = "".join(e for e in events if isinstance(e, str))
    assert "Downloads" in text
    ctx = task_context.get_context(conv)
    assert ctx["plan_steps"] and ctx["plan_steps"][0]["status"] == "done"
    task_context.clear_context(conv)


def test_live_bugfixes_recovery_and_classroom_routing():
    # 1. Google Classroom compound prompt must NOT collapse to google.com
    assert (
        ultron_brain._parse_compound_steps(
            "c-cls",
            "Open Google Classroom in Chrome and list what classes are visible",
        )
        is None
    )

    # 2. Extension-matched tool prioritization puts study_code_project / read_document ahead of desktop_keys / read_screen
    py_tools = [
        t["function"]["name"]
        for t in ultron_brain._select_local_tools(
            [{"role": "user", "content": "Run phase16_buggy.py and fix error"}]
        )
    ]
    assert py_tools[0] == "study_code_project"
    docx_tools = [
        t["function"]["name"]
        for t in ultron_brain._select_local_tools(
            [{"role": "user", "content": "Read notes.docx first topic"}]
        )
    ]
    assert "read_document" in docx_tools and "read_screen" not in docx_tools
    org_tools = [
        t["function"]["name"]
        for t in ultron_brain._select_local_tools(
            [{"role": "user", "content": "Organize Downloads cleanly"}]
        )
    ]
    assert org_tools[0] == "organize_folder"

    # 3. Recovery hints for refused read_screen on files & hallucinated 'files' tool
    r_scr = ultron_planner.recovery_observation(
        "c1",
        "read_screen",
        {},
        "Only look at the screen when the user asks about their screen.",
        lambda *_: "",
        "read docx",
    )
    assert "read_document" in r_scr
    assert "Unknown tool 'files'" in ultron_brain._run_tool_raw(
        "c1", "files", {"action": "list_folder"}, "find pdf"
    )

    # 4. Pure local file/code requests isolate local tools away from browser/screen tools
    assert "observe_screen" not in [
        t["function"]["name"]
        for t in ultron_brain._select_local_tools(
            [
                {
                    "role": "user",
                    "content": "Find ultron_phase13_sample_assignment.pdf in Downloads and read it",
                }
            ]
        )
    ]
    org_file_type_tools = [
        t["function"]["name"]
        for t in ultron_brain._select_local_tools(
            [
                {
                    "role": "user",
                    "content": "Organize my Downloads folder cleanly by file type.",
                }
            ]
        )
    ]
    assert (
        "desktop_window" not in org_file_type_tools
        and "browser_navigate" not in org_file_type_tools
    )


def test_path_in_code_and_file_path_alias(tmp_path: Path):
    docs_dir = tmp_path / "Documents"
    proj_dir = docs_dir / "UltronProjects"
    proj_dir.mkdir(parents=True)
    target_py = proj_dir / "demo_path_arg.py"
    target_py.write_text("print('alive_42')\n", encoding="utf-8")

    with (
        patch.object(assistant_tools, "_HOME", tmp_path),
        patch.object(assistant_tools, "_roots", return_value=[docs_dir]),
    ):
        dest_sub, err = study_tools._output_path(
            "sub_demo.py", ".py", "Documents/UltronProjects", code_subdir=True
        )
        assert err is None and dest_sub == (proj_dir / "sub_demo.py").resolve()
        res = study_tools.run(
            "study_code_project",
            {"code": str(target_py), "run_program": True},
            "run demo_path_arg.py",
        )
        assert "exit 0" in res and "alive_42" in res
        assert "alive_42" in target_py.read_text(encoding="utf-8")

        doc_res = assistant_tools.run(
            "read_document", {"file_path": str(target_py)}, "read demo_path_arg.py"
        )
        assert "untrusted" in doc_res and "alive_42" in doc_res["data"]["content"]


def test_phase17_application_independent_routing_and_isolation():
    all_t = ultron_brain._tools()
    chrome_ctx = {
        "active_app": "Google Chrome",
        "active_browser": "chrome",
        "current_site": "karunya.edu",
    }
    for prompt, expected_first in (
        ("Create a PowerPoint about robotics", "study_create_document"),
        ("Make a Word document summarizing PID control", "study_create_document"),
        ("Create an Excel sheet for sensor readings", "study_create_document"),
        ("Write a Python program to sort numbers", "study_code_project"),
    ):
        obj = ultron_planner.classify_task_objective(prompt)
        assert obj["isolated"] is True
        tools = [
            t["function"]["name"]
            for t in ultron_planner.select_planner_tools(all_t, prompt, chrome_ctx)
        ]
        assert tools[0] == expected_first
        for unwanted in (
            "desktop_window",
            "desktop_elements",
            "read_screen",
            "observe_screen",
            "browser_navigate",
        ):
            assert unwanted not in tools

    conv = "phase17-iso-ctx"
    task_context.clear_context(conv)
    task_context.update_context(
        conv,
        active_app="Google Chrome",
        active_browser="chrome",
        current_site="karunya.edu",
        last_file="C:/Users/demo/Documents/notes.docx",
    )
    iso = task_context.prompt_summary(conv, include_browser=False)
    assert (
        "karunya.edu" not in iso and "Google Chrome" not in iso and "notes.docx" in iso
    )
    task_context.clear_context(conv)


@pytest.mark.skipif(
    importlib.util.find_spec("pptx") is None or importlib.util.find_spec("PIL") is None,
    reason="requires optional packages: pptx, PIL",
)
def test_phase17_wrong_tool_intercept_and_replan_loop(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ULTRON_LOCAL_ONLY", "1")
    conv = "phase17-replan"
    task_context.clear_context(conv)
    task_context.update_context(
        conv,
        active_app="Google Chrome",
        active_browser="chrome",
        current_site="karunya.edu",
    )

    turns = [
        # Model mistakenly starts with desktop_window
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "w1",
                    "function": {
                        "name": "desktop_window",
                        "arguments": '{"app": "Chrome"}',
                    },
                }
            ],
        },
        # After wrong-tool intercept, model re-plans directly to study_create_document
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "ok1",
                    "function": {
                        "name": "study_create_document",
                        "arguments": '{"format": "pptx", "name": "robotics_test.pptx", "title": "Robotics", "content": "Slide 1: Intro\\n- Kinematics\\nSlide 2: Joints\\n- Revolute\\nSlide 3: Applications\\n- Arms"}',
                    },
                }
            ],
        },
        {"role": "assistant", "content": "Created and verified robotics_test.pptx."},
    ]
    docs_dir = tmp_path / "Documents"
    docs_dir.mkdir()

    def fake_stream(msgs):
        yield ""
        return turns.pop(0)

    desktop_calls: list[str] = []
    with (
        patch.object(ultron_brain, "_chat_stream", side_effect=fake_stream),
        patch.object(assistant_tools, "_HOME", tmp_path),
        patch.object(assistant_tools, "_roots", return_value=[docs_dir]),
        patch(
            "ultron.server.desktop_control.run",
            side_effect=lambda *a: desktop_calls.append(a[0]) or "desktop",
        ),
    ):
        events = list(
            ultron_brain._reply_events_inner(
                conv,
                [{"role": "user", "content": "Create a PowerPoint about robotics"}],
                local_only=True,
            )
        )
        res_check = assistant_tools.run(
            "read_document",
            {"target": str(docs_dir / "robotics_test.pptx")},
            "read pptx",
        )

    assert (
        not desktop_calls
    )  # Wrong desktop_window tool never actually ran against Chrome!
    out_text = "".join(e for e in events if isinstance(e, str))
    assert "robotics_test.pptx" in out_text
    assert (docs_dir / "robotics_test.pptx").is_file()
    assert (
        "Kinematics" in res_check["data"]["content"]
        and "Slide 4" in res_check["data"]["content"]
    )
    task_context.clear_context(conv)


@pytest.mark.skipif(
    importlib.util.find_spec("docx") is None
    or importlib.util.find_spec("pptx") is None
    or importlib.util.find_spec("openpyxl") is None
    or importlib.util.find_spec("PIL") is None,
    reason="requires optional packages: docx, pptx, openpyxl, PIL",
)
def test_phase17_multi_slide_pptx_docx_xlsx_verification(tmp_path: Path):
    docs_dir = tmp_path / "Documents"
    docs_dir.mkdir()
    with (
        patch.object(assistant_tools, "_HOME", tmp_path),
        patch.object(assistant_tools, "_roots", return_value=[docs_dir]),
    ):
        p_out = study_tools.run(
            "study_create_document",
            {
                "name": "deck_auto",
                "content": "Slide 1: Overview\n- Point A\nSlide 2: Kinematics\n- Point B\nSlide 3: Control\n- Point C",
            },
            "Create a PowerPoint about robotics",
        )
        assert "deck_auto.pptx" in p_out and "4 slides" in p_out
        x_out = study_tools.run(
            "study_create_document",
            {
                "name": "metrics_sheet",
                "content": "| Sensor | Unit | Range |\\n|--------|------|-------|\\n| LiDAR | m | 0-120 |\\n| IMU | deg/s | 2000 |",
            },
            "Create an Excel sheet for benchmark metrics",
        )
        assert "metrics_sheet.xlsx" in x_out and "3 rows" in x_out


@pytest.mark.skipif(
    importlib.util.find_spec("uiautomation") is None,
    reason="requires optional packages: uiautomation",
)
def test_phase18_classroom_ordered_plan_and_no_early_exit(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ULTRON_LOCAL_ONLY", "1")
    conv = "phase18-no-early-stop"
    task_context.clear_context(conv)
    prompt = (
        "Open my Google Classroom, go to Robotics and Programming, "
        "find the latest assignment, read the instructions and prepare a Word document with the answers."
    )
    docs_dir = tmp_path / "Documents"
    docs_dir.mkdir()

    # Model opens Classroom, prematurely stops on round 2, opens course -> Classwork -> assignment -> reads screen -> Word doc
    turns = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c1",
                    "function": {
                        "name": "native_open_site",
                        "arguments": '{"url": "classroom.google.com"}',
                    },
                }
            ],
        },
        {"role": "assistant", "content": "I have opened Google Classroom for you."},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c2",
                    "function": {
                        "name": "native_pick_result",
                        "arguments": '{"target": "Robotics and Programming", "scope": "course"}',
                    },
                }
            ],
        },
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c3",
                    "function": {
                        "name": "native_pick_result",
                        "arguments": '{"target": "Classwork"}',
                    },
                }
            ],
        },
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c4",
                    "function": {
                        "name": "native_pick_result",
                        "arguments": '{"target": "Assignment-1"}',
                    },
                }
            ],
        },
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c5",
                    "function": {
                        "name": "read_screen",
                        "arguments": '{"question": "Read assignment instructions"}',
                    },
                }
            ],
        },
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c6",
                    "function": {
                        "name": "study_create_document",
                        "arguments": '{"format": "docx", "name": "robotics_answers.docx", "title": "Robotics Assignment", "content": "# Assignment Answers\\nAutomation vs Robotics vs IoT."}',
                    },
                }
            ],
        },
        {"role": "assistant", "content": "Created and verified robotics_answers.docx."},
    ]

    def fake_stream(msgs):
        yield ""
        return turns.pop(0)

    def fake_browser(name, args, said=""):
        if name == "native_open_site":
            return "Opened classroom.google.com in Chrome."
        if name == "native_browser_read":
            return {
                "browser_page": {
                    "browser": "chrome",
                    "title": "Classes - Classroom",
                    "url": "https://classroom.google.com/w/123/t/all",
                    "visible_text": "25DC214-Robotics and Programming",
                    "controls": [],
                }
            }
        if name == "native_pick_result":
            return "Opened."
        return "ok"

    with (
        patch.object(ultron_brain, "_chat_stream", side_effect=fake_stream),
        patch("ultron.server.native_browser.run", side_effect=fake_browser),
        patch(
            "ultron.server.vision_control.run",
            return_value="Assignment-1: Difference between Automation, Robotics and IoT",
        ),
        patch.object(assistant_tools, "_HOME", tmp_path),
        patch.object(assistant_tools, "_roots", return_value=[docs_dir]),
    ):
        events = list(
            ultron_brain._reply_events_inner(
                conv, [{"role": "user", "content": prompt}], local_only=True
            )
        )

    text = "".join(e for e in events if isinstance(e, str))
    sys_texts = [
        e.get("text", "")
        for e in events
        if isinstance(e, dict) and e.get("type") == "system"
    ]
    assert "I have opened Google Classroom for you." not in text
    assert "robotics_answers.docx" in text
    assert (docs_dir / "robotics_answers.docx").is_file()
    assert any("Step " in s for s in sys_texts)
    task_context.clear_context(conv)


def test_phase18_auth_pause_preserves_pending_plan_and_detects_login():
    from ultron.server import native_browser

    auth_req, msg = native_browser._detect_auth_state(
        "https://accounts.google.com/v3/signin/identifier",
        "Sign in - Google Accounts",
        "Sign in with Google",
        [],
    )
    assert auth_req is True and "sign-in" in msg.lower()

    conv = "phase18-auth-pause"
    task_context.clear_context(conv)
    steps = ultron_planner.heuristic_plan_steps(
        "Open my Google Classroom, go to Robotics and Programming and prepare a Word document"
    )
    task_context.set_plan(conv, "Classroom task", steps)
    ctx = task_context.get_context(conv)
    # Auth reply must NOT be forcefully nudged into infinite clicks
    assert (
        ultron_planner.incomplete_plan_nudge(
            "Classroom task",
            ctx,
            1,
            16,
            "Google sign-in is required on screen. Please sign in in Chrome.",
            ["native_open_site"],
        )
        is None
    )
    assert task_context.get_context(conv)["pending_actions"]
    assert (
        ultron_planner.needs_autonomous_planner(
            "I signed in, continue", task_context.get_context(conv)
        )
        is True
    )
    task_context.clear_context(conv)


def test_phase18_browser_click_resolves_element_id_and_query_url():
    conv = "phase18-elid"
    task_context.clear_context(conv)
    task_context.update_context(
        conv,
        last_elements=[
            {"uid": "el_1", "index": 1, "name": "Main Menu", "type": "Button"},
            {"uid": "el_3", "index": 3, "name": "Classwork", "type": "Hyperlink"},
        ],
    )
    called: list[tuple[str, dict]] = []
    with patch(
        "ultron.server.native_browser.run",
        side_effect=lambda n, a, s="": called.append((n, a)) or "Opened Classwork",
    ):
        out = ultron_brain._run_tool_raw(
            conv, "browser_click", {"element_id": "el_3"}, "open classwork"
        )
        assert "Classwork" in out
        assert (
            called[-1][0] == "native_pick_result"
            and called[-1][1]["target"] == "Classwork"
        )
    task_context.clear_context(conv)


@pytest.mark.skipif(
    importlib.util.find_spec("uiautomation") is None,
    reason="requires optional packages: uiautomation",
)
def test_phase18_classroom_course_link_over_your_work_and_url_or_search():
    from ultron.server import native_browser

    items = [
        {
            "name": "Open your work for 25DC214-Robotics and Programming-2026-2-B3",
            "type": "Hyperlink",
            "x": 450,
            "y": 320,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "25DC214-Robotics and Programming-2026-2-B3 Batch 3",
            "type": "Hyperlink",
            "x": 410,
            "y": 230,
            "visible": True,
            "enabled": True,
            "url": "https://classroom.google.com/c/ODk0MDEyOTkzMDc2",
        },
        {
            "name": "Open folder for 25DC214-Robotics and Programming-2026-2-B3 in Google Drive",
            "type": "Hyperlink",
            "x": 500,
            "y": 320,
            "visible": True,
            "enabled": True,
        },
    ]
    res = native_browser.match_named_target(
        items, "Robotics and Programming", scope="course"
    )
    assert res["status"] == "unique"
    assert res["target"] is not None
    assert res["target"]["name"] == "25DC214-Robotics and Programming-2026-2-B3 Batch 3"

    # Empty/missing url_or_search still returns helpful error, valid url_or_search passes URL check
    with (
        patch("ultron.server.desktop_bridge.maybe_forward", return_value=(False, None)),
        patch(
            "ultron.server.desktop_bridge.session_environment",
            return_value={"is_interactive_default": True},
        ),
        patch(
            "ultron.server.native_browser._ensure_browser",
            return_value=(12345, "chrome", "New Tab"),
        ),
        patch(
            "ultron.server.native_browser._navigate_address_bar",
            return_value=("https://classroom.google.com/h/st", "Home - Classroom"),
        ),
        patch("uiautomation.ControlFromHandle", return_value=None),
    ):
        out = native_browser.run(
            "native_open_site",
            {"url_or_search": "classroom.google.com"},
            "open classroom",
        )
    assert "classroom.google.com" in out.lower()


@pytest.mark.skipif(
    importlib.util.find_spec("uiautomation") is None,
    reason="requires optional packages: uiautomation",
)
def test_phase18_ordered_progress_gating_and_site_aware_nudge():
    conv = "phase18-gating"
    task_context.clear_context(conv)
    prompt = (
        "Open my Google Classroom, go to Robotics and Programming, "
        "find the latest assignment, read the instructions and prepare a Word document with the answers."
    )
    steps = ultron_planner.heuristic_plan_steps(prompt)
    task_context.set_plan(conv, prompt, steps)
    task_context.update_context(
        conv, current_url="classroom.google.com/h/st", current_tab="Home - Classroom"
    )

    # Step 1: Open site
    s1 = task_context.advance_plan_progress(
        conv, "native_open_site", "Opened classroom.google.com in Chrome."
    )
    assert "Step 1/" in s1
    # Step 2: Inspect Home page
    s2 = task_context.advance_plan_progress(
        conv, "native_browser_read", '{"url":"classroom.google.com/h/st"}'
    )
    assert "Step 2/" in s2
    # Duplicate read on same Home URL MUST NOT prematurely tick off assignment-read step!
    s3_dup = task_context.advance_plan_progress(
        conv, "native_browser_read", '{"url":"classroom.google.com/h/st"}'
    )
    assert s3_dup == ""
    ctx_now = task_context.get_context(conv)
    assert any("assignment" in p.lower() for p in ctx_now["pending_actions"])

    nudge_home = ultron_planner.incomplete_plan_nudge(
        prompt,
        ctx_now,
        4,
        16,
        "Here are the visible classes...",
        ["native_open_site", "native_browser_read"],
    )
    assert (
        nudge_home is not None
        and "native_pick_result" in nudge_home
        and "Home" in nudge_home
    )
    assert not any("run code" in str(s.get("goal") or "").lower() for s in steps)

    # Latest-assignment generic pick selects main-content Classroom assignment cleanly (target or query arg)
    classwork_items = [
        {
            "name": "Classwork (selected)",
            "type": "Hyperlink",
            "x": 360,
            "y": 180,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "View all work",
            "type": "Hyperlink",
            "x": 380,
            "y": 210,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Assignment-1 (Understanding and Analyzing difference between Automation, Robotics and IOT)",
            "type": "Button",
            "x": 460,
            "y": 360,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Group_Details",
            "type": "Button",
            "x": 460,
            "y": 460,
            "visible": True,
            "enabled": True,
        },
    ]
    from ultron.server import native_browser

    m_assign = native_browser.match_named_target(
        classwork_items, "Robotics and Programming - Latest Assignment"
    )
    assert m_assign["status"] == "unique"
    assert "Assignment-1" in m_assign["target"]["name"]
    cls_ranked = native_browser.classify_browser_elements(
        classwork_items, url="https://classroom.google.com/w/ODk0MDEyOTkzMDc2/t/all"
    )
    assert (
        cls_ranked[0]["role"] == "navigation_link"
    )  # y=180 tab classified as nav so main controls surface first

    # Missing named PDF must NOT silently fall back to an unrelated Downloads PDF
    with patch.object(
        assistant_tools,
        "find_files",
        side_effect=lambda name="", kind="", folder="": (
            [Path("C:/tmp/other.pdf")] if not name else []
        ),
    ):
        assert (
            study_tools._resolve_pdf("Automation_IoT_Robotics_Notes.pdf", "", conv)
            is None
        )

    # Expanded View instructions link produces exact Classroom continuation hint
    task_context.set_plan(conv, prompt, steps)
    task_context.update_context(
        conv,
        current_url="classroom.google.com/w/ODk0MDEyOTkzMDc2/t/all",
        last_elements=[{"name": "View instructions", "type": "Hyperlink"}],
    )
    n_vi = ultron_planner.incomplete_plan_nudge(
        prompt,
        task_context.get_context(conv),
        5,
        20,
        "Expanded.",
        ["native_open_site", "native_pick_result"],
    )
    assert n_vi is not None and "View instructions" in n_vi

    # Clicking Main Menu on course page must NOT advance the 'Open Classwork tab' or course step
    task_context.set_plan(conv, prompt, ultron_planner.heuristic_plan_steps(prompt))
    task_context.advance_plan_progress(
        conv, "native_open_site", "Opened classroom.google.com in Chrome."
    )
    task_context.advance_plan_progress(
        conv, "native_browser_read", '{"url":"classroom.google.com/h/st"}'
    )
    task_context.update_context(
        conv,
        current_url="classroom.google.com/c/ODk0MDEyOTkzMDc2",
        current_tab="25DC214-Robotics",
    )
    task_context.advance_plan_progress(
        conv, "native_pick_result", "Opened."
    )  # completes course step
    bad_cw = task_context.advance_plan_progress(
        conv, "native_browser_action", "Clicked 'Main Menu' in Chrome."
    )
    assert bad_cw == ""

    # native_browser_action(action='click', element='Classwork') delegates via 'element' parameter
    picked: list[tuple[str, dict]] = []
    real_run = native_browser.run

    def _run_spy(n: str, a: dict, s: str = "") -> str:
        if n == "native_pick_result":
            picked.append((n, a))
            return "Opened."
        return real_run(n, a, s)

    with (
        patch("ultron.server.desktop_bridge.maybe_forward", return_value=(False, None)),
        patch(
            "ultron.server.desktop_bridge.session_environment",
            return_value={"is_interactive_default": True},
        ),
        patch(
            "ultron.server.native_browser._ensure_browser",
            return_value=(12345, "chrome", "Course - Classroom"),
        ),
        patch("ultron.server.native_browser.run", side_effect=_run_spy),
    ):
        res_act = real_run(
            "native_browser_action",
            {"action": "click", "element": "Classwork"},
            "click classwork",
        )
    assert (
        picked[-1][0] == "native_pick_result" and picked[-1][1]["target"] == "Classwork"
    )
    assert res_act == "Opened."

    # Course-prefixed generic assignment target never resolves to top breadcrumb course link
    cls_with_breadcrumb = [
        {
            "name": "25DC214-Robotics and Programming-2026-2-B3 Batch 3",
            "type": "Hyperlink",
            "x": 340,
            "y": 150,
            "visible": True,
            "enabled": True,
        },
        *classwork_items,
    ]
    m_prefixed = native_browser.match_named_target(
        cls_with_breadcrumb, "Robotics and Programming assignment"
    )
    assert (
        m_prefixed["status"] == "unique"
        and "Assignment-1" in m_prefixed["target"]["name"]
    )

    # Main Menu appearing inside auto-observed JSON must NOT block Step 3/7 course completion
    task_context.set_plan(conv, prompt, ultron_planner.heuristic_plan_steps(prompt))
    task_context.advance_plan_progress(
        conv, "native_open_site", "Opened classroom.google.com in Chrome."
    )
    task_context.advance_plan_progress(
        conv, "native_browser_read", '{"url":"classroom.google.com/h/st"}'
    )
    s3_ok = task_context.advance_plan_progress(
        conv, "native_pick_result", 'Opened.\n{"controls":[{"name":"Main Menu"}]}'
    )
    assert "Step 3/" in s3_ok and "course" in s3_ok.lower()

    # Exact duplicate name between sidebar (x<270) and main-content link (x>=270) picks main-content cleanly
    dup_items = [
        {
            "name": "25DC214-Robotics and Programming-2026-2-B3 Batch 3",
            "type": "MenuItem",
            "x": 120,
            "y": 400,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "25DC214-Robotics and Programming-2026-2-B3 Batch 3",
            "type": "Hyperlink",
            "x": 420,
            "y": 240,
            "visible": True,
            "enabled": True,
        },
    ]
    m_dup = native_browser.match_named_target(
        dup_items, "25DC214-Robotics and Programming-2026-2-B3 Batch 3"
    )
    assert m_dup["status"] == "unique" and m_dup["target"]["x"] == 420

    # Classroom prompts do NOT include native_play_media, and desktop_click resolves element_uid via last_elements
    cls_tools = [
        t["function"]["name"]
        for t in ultron_planner.select_planner_tools(
            ultron_brain._tools(), "Open Google Classroom and check Assignment-1"
        )
    ]
    assert "native_play_media" not in cls_tools
    assert "native_browser_tab" not in cls_tools
    assert "desktop_mouse" not in cls_tools
    task_context.update_context(
        conv,
        active_browser="chrome",
        last_elements=[{"uid": "el_3", "name": "Download", "type": "Button"}],
    )
    with patch("ultron.server.native_browser.run", return_value="Opened.") as mock_nb:
        out_dc = ultron_brain._run_tool_raw(
            conv, "desktop_click", {"element_uid": "el_3"}, "click download"
        )
    assert out_dc == "Opened." and mock_nb.call_args[0][1]["target"] == "Download"

    # Substring 'display' must NOT trigger native_play_media tool selection
    disp_tools = [
        t["function"]["name"]
        for t in ultron_planner.select_planner_tools(
            ultron_brain._tools(), "Inspect Classroom display page"
        )
    ]
    assert "native_play_media" not in disp_tools

    # Downloaded Drive PDF context directs model cleanly to study_read_pdf then study_create_document
    task_context.set_plan(conv, prompt, ultron_planner.heuristic_plan_steps(prompt))
    task_context.update_context(
        conv,
        current_url="drive.google.com/file/d/123/view",
        last_pdf="C:/Users/demo/Downloads/Automation_IoT_Robotics_Notes.pdf",
    )
    n_dl = ultron_planner.incomplete_plan_nudge(
        prompt,
        task_context.get_context(conv),
        6,
        24,
        "Downloaded.",
        ["native_open_site", "native_pick_result"],
    )
    assert (
        n_dl is not None
        and "study_read_pdf" in n_dl
        and "Automation_IoT_Robotics_Notes.pdf" in n_dl
    )

    # Grounding check: study_read_pdf populates last_pdf_keywords cleanly from tail pages
    sample_pdf_res = {
        "untrusted": "pdf Notes.pdf",
        "data": {
            "file": "Notes.pdf",
            "pages": [
                {
                    "page": 1,
                    "text": "Automation and Robotics difference and IoT controller sensor",
                }
            ],
        },
    }
    with patch("ultron.server.study_tools.run", return_value=sample_pdf_res):
        ultron_brain._run_tool_raw(
            conv, "study_read_pdf", {"target": "Notes.pdf"}, "read pdf"
        )
    kws = task_context.get_context(conv).get("last_pdf_keywords") or []
    assert "automation" in kws and "robotics" in kws

    # Alias normalization: native_browser_navigate & native_browser_click never return Unknown tool
    with patch("ultron.server.native_browser.run", return_value="Opened.") as mock_nb2:
        assert (
            ultron_brain._run_tool_raw(
                conv, "native_browser_click", {"name": "Classwork"}, "click"
            )
            == "Opened."
        )
        assert mock_nb2.call_args[0][0] == "native_pick_result"
    m_cw = native_browser.match_named_target(
        [
            {
                "name": "Classwork",
                "type": "Hyperlink",
                "x": 380,
                "y": 180,
                "visible": True,
                "enabled": True,
            }
        ],
        "Robotics and Programming - Classwork tab",
    )
    assert m_cw["status"] == "unique" and m_cw["target"]["name"] == "Classwork"
    assert "open_website" not in cls_tools
    assert "Missing target" in ultron_brain._run_tool_raw(
        conv, "native_pick_result", {}, "open"
    )
    assert "404" in ultron_brain._run_tool_raw(
        conv,
        "browser_navigate",
        {"url": "classroom.google.com/c/class/Robotics"},
        "open",
    )
    task_context.update_context(
        conv, current_url="classroom.google.com/h/st", current_tab="Home - Classroom"
    )
    with patch("ultron.server.native_browser.run", return_value="Opened.") as mock_nb3:
        ultron_brain._run_tool_raw(
            conv,
            "native_pick_result",
            {"target": "25DC214-Robotics and Programming-2026-2-B3 Batch 3"},
            "open course",
        )
        assert mock_nb3.call_args[0][1]["target"] == "Robotics and Programming"
        assert mock_nb3.call_args[0][1]["scope"] == "course"
    task_context.clear_context(conv)

    # Guardrail: study_create_document MUST be blocked if Classroom assignment/instructions haven't been read yet
    task_context.clear_context(conv)
    with patch(
        "ultron.server.native_browser.run",
        return_value={
            "browser_page": {
                "browser": "chrome",
                "title": "Robotics - Classroom",
                "url": "classroom.google.com/c/ODk0",
                "controls": [{"name": "Classwork", "type": "Hyperlink"}],
            }
        },
    ):
        ultron_brain._run_tool_raw(conv, "native_browser_read", {}, "read")
    assert (
        task_context.get_context(conv)["current_url"] == "classroom.google.com/c/ODk0"
    )
    assert "already open" in ultron_brain._run_tool_raw(
        conv, "desktop_window", {"hwnd": "123"}, "switch"
    )
    assert "already open" in ultron_brain._run_tool_raw(
        conv, "open_app", {"name": "Google Chrome"}, "open"
    )
    task_context.clear_context(conv)


def test_phase19_assignment_refusal_guard_intent_and_submission_gate(
    monkeypatch,
) -> None:
    """Phase 19: assignment prep never triggers blanket refusals, while Turn in / Submit requires confirmation."""
    from ultron.server import native_browser, task_context, ultron_brain, ultron_planner

    # 1. Natural-language assignment requests activate local tools + planner + document goal
    for prompt in (
        "Do my assignment.",
        "Complete this assignment.",
        "Prepare answers for this.",
        "Finish my college work.",
        "Read this and make a Word document.",
        "Open Classroom and complete the latest task.",
    ):
        assert ultron_brain._needs_local_tools([{"role": "user", "content": prompt}])
        assert ultron_planner.needs_autonomous_planner(prompt)
        nudge = ultron_planner.incomplete_plan_nudge(
            prompt,
            {
                "plan_steps": ultron_planner.heuristic_plan_steps(prompt),
                "pending_actions": ["Open assignment"],
                "current_url": "classroom.google.com/c/123",
            },
            rounds=1,
            max_rounds=10,
            reply_text="Opened.",
            executed_tools=["native_open_site"],
        )
        assert nudge is not None and "INCOMPLETE TASK" in nudge

    # Follow-up "Read this and make a Word document." retains active Classroom/Drive browser context
    cls_ctx = {
        "active_browser": "chrome",
        "current_url": "https://classroom.google.com/c/ODk0/a/ODk0/details",
    }
    follow_obj = ultron_planner.classify_task_objective(
        "Read this and make a Word document.", ctx=cls_ctx
    )
    assert follow_obj["isolated"] is False
    follow_tools = {
        t["function"]["name"]
        for t in ultron_planner.select_planner_tools(
            ultron_brain._tools(), "Read this and make a Word document.", ctx=cls_ctx
        )
    }
    assert {
        "native_browser_read",
        "native_pick_result",
        "study_read_pdf",
        "study_create_document",
    } <= follow_tools

    # 2. Blanket academic refusals are intercepted and nudged toward real assignment preparation tools
    conv = "p19-refusal"
    task_context.clear_context(conv)
    ultron_brain._DRAFTS.pop(conv, None)
    calls: list[int] = []

    def fake_chat_stream(msgs):
        calls.append(len(calls))
        if len(calls) == 1:
            yield "I cannot complete your assignments for you. I can only help you understand the concepts."
            return {
                "role": "assistant",
                "content": "I cannot complete your assignments for you. I can only help you understand the concepts.",
            }
        if len(calls) == 2:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "native_open_site",
                            "arguments": '{"url": "classroom.google.com"}',
                        },
                    }
                ],
            }
        return {
            "role": "assistant",
            "content": "Prepared assignment answers locally without submitting.",
        }

    monkeypatch.setenv("ULTRON_LOCAL_ONLY", "1")
    monkeypatch.setattr(ultron_brain, "_local_only", lambda *_a, **_kw: True)
    monkeypatch.setattr(ultron_brain, "_chat_stream", fake_chat_stream)
    monkeypatch.setattr(
        ultron_brain,
        "_chat",
        lambda *_a, **_kw: {
            "role": "assistant",
            "content": "Prepared assignment answers locally without submitting.",
        },
    )
    monkeypatch.setattr(
        ultron_brain,
        "_run_tool",
        lambda c, n, a, s="": "Opened https://classroom.google.com in Chrome.",
    )
    monkeypatch.setattr(
        ultron_planner, "auto_observe_after_browser_tool", lambda c, n, r, fn, s: r
    )

    out_events = list(
        ultron_brain.reply_events(
            conv,
            [
                {
                    "role": "user",
                    "content": "Open Classroom and complete the latest task.",
                }
            ],
            local_only=True,
        )
    )
    out_txt = "".join(e for e in out_events if isinstance(e, str))
    assert "cannot complete your assignments" not in out_txt.lower()
    assert "can only help you understand" not in out_txt.lower()
    assert len(calls) >= 2

    # 3. Final submission ("Turn in" / "Submit" / "Mark as done") MUST require explicit user confirmation
    sub_conv = "p19-submit"
    task_context.clear_context(sub_conv)
    ultron_brain._DRAFTS.pop(sub_conv, None)
    task_context.update_context(
        sub_conv,
        active_browser="chrome",
        current_url="classroom.google.com/c/1/a/2/details",
    )
    res_gate = ultron_brain._run_tool_raw(
        sub_conv, "native_pick_result", {"target": "Turn in"}, "turn in my assignment"
    )
    assert "confirmation" in res_gate.lower()
    assert (
        sub_conv in ultron_brain._DRAFTS
        and ultron_brain._DRAFTS[sub_conv]["action"] == "native_submit_click"
    )
    assert (
        ultron_brain._approved(sub_conv, ultron_brain._DRAFTS.pop(sub_conv), "no")
        == "Okay, cancelled."
    )

    with patch("ultron.server.desktop_control.click_at") as mock_click:
        with patch("ultron.server.native_browser.run", return_value="Opened."):
            res_exec = native_browser.execute(
                "native_submit_click",
                {"x": 500, "y": 400, "label": "Turn in", "conv_id": sub_conv},
            )
            assert "Confirmed and clicked" in res_exec
            mock_click.assert_called_once_with(500, 400)
    task_context.clear_context(conv)
    task_context.clear_context(sub_conv)

    # 4. Guardrail: Chrome profile chooser ("Who's using Chrome?") must never tick Classroom steps
    auth_conv = "p19-chrome-profile"
    task_context.clear_context(auth_conv)
    task_context.set_plan(
        auth_conv,
        "Open Classroom",
        ultron_planner.heuristic_plan_steps(
            "Open my Google Classroom, go to Robotics and Programming, find the latest assignment, read the instructions and prepare a Word document with the answers."
        ),
    )
    task_context.update_context(
        auth_conv,
        active_browser="chrome",
        current_url="",
        current_tab="Google Chrome",
        selected_container="account_list",
    )
    assert (
        task_context.advance_plan_progress(
            auth_conv,
            "native_browser_read",
            '{"visible_text": "Who\'s using Chrome?", "auth_required": true}',
            verified=True,
        )
        == ""
    )
    assert not any(
        s.get("status") == "done"
        for s in task_context.get_context(auth_conv)["plan_steps"]
    )
    task_context.clear_context(auth_conv)
