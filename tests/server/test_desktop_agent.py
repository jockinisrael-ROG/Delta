"""Tests for Phase 10 full desktop AI agent: vision, desktop automation, files, cancellation, and orb."""

from __future__ import annotations

import importlib.util
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.mark.skipif(
    importlib.util.find_spec("PIL") is None, reason="requires optional packages: PIL"
)
def test_vision_control_privacy_and_hybrid_fallback(monkeypatch) -> None:
    from PIL import Image

    from ultron.server import vision_control

    vision_control.set_vision_enabled(False)
    res_off = vision_control.analyze_screen("Look at my screen.")
    assert "turned off" in res_off.lower()

    vision_control.set_vision_enabled(True)
    monkeypatch.setattr(
        vision_control,
        "list_windows",
        lambda: [
            {
                "hwnd": 1,
                "app": "Notepad",
                "title": "Untitled - Notepad",
                "active": True,
                "state": "normal",
            },
            {
                "hwnd": 2,
                "app": "Google Chrome",
                "title": "New Tab",
                "active": False,
                "state": "normal",
            },
        ],
    )
    what_open = vision_control.analyze_screen("What is open?")
    assert "Untitled - Notepad" in what_open
    assert "Notepad" in what_open

    fake_img = Image.new("RGB", (400, 200), (20, 20, 25))
    monkeypatch.setattr(
        vision_control,
        "capture_screen",
        lambda mode="active_monitor": (
            fake_img,
            {
                "mode": mode,
                "origin_x": 0,
                "origin_y": 0,
                "width": 400,
                "height": 200,
                "hwnd": 1,
            },
        ),
    )
    monkeypatch.setattr(
        vision_control,
        "_uia_summary",
        lambda limit=35: {
            "window": "App Error",
            "controls": [{"name": "Retry", "type": "Button", "x": 100, "y": 150}],
        },
    )
    monkeypatch.setattr(
        vision_control,
        "extract_ocr",
        lambda _img, **_kw: {
            "text": "Fatal Error: Timeout on port 8080\nClick Retry",
            "lines": [{"text": "Retry", "x": 90, "y": 140, "w": 40, "h": 20}],
        },
    )

    err_txt = vision_control.analyze_screen("Read this error.")
    assert "Fatal Error: Timeout on port 8080" in err_txt

    # Verify fallback to UIA + OCR when vision HTTP raises
    monkeypatch.setattr(
        vision_control,
        "_vision_model_describe",
        MagicMock(side_effect=RuntimeError("offline")),
    )
    explain = vision_control.analyze_screen("Explain this window.")
    assert "App Error" in explain
    assert "Fatal Error" in explain

    hit = vision_control.find_on_screen("Retry")
    assert hit["found"] is True
    assert hit["source"] == "uia"


@pytest.mark.skipif(
    importlib.util.find_spec("uiautomation") is None,
    reason="requires optional packages: uiautomation",
)
def test_desktop_control_safety_and_clipboard(monkeypatch) -> None:
    from ultron.server import desktop_bridge, desktop_control

    desktop_control.set_control_enabled(True)
    # Risky mouse target must request confirmation rather than clicking immediately
    res = desktop_control.run(
        "desktop_mouse", {"action": "click", "target": "Delete Account"}, "click delete"
    )
    assert isinstance(res, dict) and "confirm" in res

    # Runtime control toggle blocks automation when disabled
    desktop_control.set_control_enabled(False)
    blocked = desktop_control.run("desktop_type", {"text": "hi"}, "type hi")
    assert "turned off" in blocked.lower()
    desktop_control.set_control_enabled(True)

    # Clipboard blocks secret tokens
    monkeypatch.setattr(
        desktop_control, "_clipboard_get", lambda: "sk-1234567890abcdef123456"
    )
    clip = desktop_control.run("desktop_clipboard", {"action": "get"}, "read clipboard")
    assert "secret" in clip.lower() or "won't expose" in clip.lower()

    # Generic field description like "text area" should resolve primary Document/Edit control
    monkeypatch.setattr(
        desktop_bridge,
        "session_environment",
        lambda: {
            "pid": 1,
            "process_session_id": 1,
            "active_console_session_id": 1,
            "window_station": "WinSta0",
            "desktop_name": "Default",
            "is_interactive_default": True,
        },
    )
    fake_win = SimpleNamespace(Name="Untitled - Notepad", NativeWindowHandle=999)
    fake_el = desktop_control._El("Text editor", "Document", 500, 400, False)
    fake_focused = SimpleNamespace(
        IsPassword=False,
        GetValuePattern=lambda: SimpleNamespace(Value="Hello"),
    )
    with (
        patch.object(desktop_control, "_window", return_value=fake_win),
        patch.object(desktop_control, "_snapshot", return_value=[fake_el]),
        patch.object(desktop_control, "focus", return_value=True),
        patch.object(desktop_control, "click_at"),
        patch.object(desktop_control, "type_text"),
    ):
        import contextlib

        fake_auto = SimpleNamespace(
            UIAutomationInitializerInThread=contextlib.nullcontext,
            GetFocusedControl=lambda: fake_focused,
        )
        monkeypatch.setitem(__import__("sys").modules, "uiautomation", fake_auto)
        res_type = desktop_control.run(
            "desktop_type",
            {"text": "Hello", "field": "text area", "app": "Notepad"},
            "type Hello",
        )
        assert "Typed and verified" in res_type


def test_assistant_tools_file_safety_gates(tmp_path, monkeypatch) -> None:
    from ultron.server import assistant_tools

    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    desk = tmp_path / "Desktop"
    desk.mkdir()
    doc = desk / "notes.txt"
    doc.write_text("Hello Ultron test note.", encoding="utf-8")
    secret = desk / "cloud-keys.env"
    secret.write_text("NVIDIA_API_KEY=nvapi-secret", encoding="utf-8")

    listed = assistant_tools.run("list_folder", {"folder": "Desktop"}, "list desktop")
    names = [f["name"] for f in listed["data"]["files"]]
    assert "notes.txt" in names
    assert "cloud-keys.env" not in names

    created = assistant_tools.run(
        "create_folder", {"name": "UltronTests", "folder": "Desktop"}, "create folder"
    )
    assert "Created folder UltronTests" in created
    assert (desk / "UltronTests").is_dir()

    read_res = assistant_tools.run("read_document", {"target": "notes"}, "read notes")
    assert "Hello Ultron test note." in read_res["data"]["content"]

    denied = assistant_tools.run("read_document", {"target": str(secret)}, "read env")
    assert "denied" in denied.lower() or "couldn't find" in denied.lower()

    # Delete requires explicit confirmation
    confirm_del = assistant_tools.run(
        "delete_file", {"target": "notes"}, "delete notes"
    )
    assert isinstance(confirm_del, dict) and confirm_del["action"] == "delete_file"
    assert doc.exists()

    done_del = assistant_tools.execute("delete_file", confirm_del["args"])
    assert "Deleted" in done_del
    assert not doc.exists()


def test_brain_instant_routing_agent_routes_and_cancellation(monkeypatch) -> None:
    from ultron.server import (
        assistant_tools,
        ultron_brain,
    )

    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    client = TestClient(app, base_url="http://127.0.0.1")

    monkeypatch.setattr(assistant_tools, "memory_facts", lambda: [])
    # Test runtime toggles
    st = client.post(
        "/v1/ultron/agent/settings",
        json={"vision_enabled": False, "control_enabled": False},
    ).json()
    assert st["vision_enabled"] is False
    assert st["control_enabled"] is False
    st2 = client.post(
        "/v1/ultron/agent/settings",
        json={"vision_enabled": True, "control_enabled": True},
    ).json()
    assert st2["vision_enabled"] is True
    assert st2["control_enabled"] is True

    # Test cancel during multi-step loop
    calls = {"n": 0}

    def slow_loop(_convo):
        calls["n"] += 1
        if calls["n"] == 1:
            ultron_brain.cancel_task("c-stop")
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "1",
                        "function": {"name": "desktop_elements", "arguments": "{}"},
                    }
                ],
            }
        yield "Done"
        return {"content": "Done"}

    monkeypatch.setattr(ultron_brain, "_chat_stream", slow_loop)
    monkeypatch.setattr(ultron_brain, "_instant", lambda c, s: None)
    monkeypatch.setattr(ultron_brain, "_prefetch", lambda c, s: None)
    out = list(
        ultron_brain.reply_events("c-stop", [{"role": "user", "content": "do steps"}])
    )
    assert any(isinstance(x, str) and "Stopped." in x for x in out)


def test_instant_phase10_commands(monkeypatch) -> None:
    from ultron.server import ultron_brain

    seen = []
    monkeypatch.setattr(
        ultron_brain,
        "_run_tool",
        lambda c, n, a, s="": (seen.append((n, a)), f"ok:{n}")[1],
    )
    assert ultron_brain._instant("t", "Type Hello Ultron.") == "ok:desktop_type"
    assert seen[-1] == ("desktop_type", {"text": "Hello Ultron"})
    assert (
        ultron_brain._instant("t", "Search for NVIDIA RTX 5060.") == "ok:open_website"
    )
    assert seen[-1] == ("open_website", {"url_or_search": "NVIDIA RTX 5060"})
    assert (
        ultron_brain._instant("t", "Read the error on my screen.") == "ok:read_screen"
    )
    assert ultron_brain._instant("t", "Stop.") == "Stopped."
    assert (
        ultron_brain._instant("t", "Open File Explorer and go to Downloads.")
        == "ok:open_app"
    )
    assert seen[-1] == ("open_app", {"name": "File Explorer", "path": "Downloads"})
    # Compound command still goes to multi-step planner
    assert ultron_brain._instant("t", "Open Notepad and type Hello Ultron") is None


def test_brain_blocks_unverified_opening_claim_and_nudges(monkeypatch) -> None:
    from ultron.server import assistant_tools, ultron_brain

    monkeypatch.setattr(assistant_tools, "memory_facts", lambda: [])
    monkeypatch.setattr(ultron_brain, "_instant", lambda c, s: None)
    monkeypatch.setattr(ultron_brain, "_prefetch", lambda c, s: None)
    monkeypatch.setattr(
        ultron_brain, "_run_tool", lambda c, n, a, s="": f"opened:{a.get('name')}"
    )

    # Round 1 pretends "Opening Notepad now." without calling a tool -> held back and nudged!
    state = {"n": 0}

    def chat_stream(_convo):
        state["n"] += 1
        if state["n"] == 1:
            yield "Opening Notepad now."
            return {"content": "Opening Notepad now.", "tool_calls": None}
        if state["n"] == 2:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "function": {
                            "name": "open_app",
                            "arguments": '{"name":"Notepad"}',
                        },
                    }
                ],
            }
            yield  # pragma: no cover
        yield "Notepad is open."
        return {"content": "Notepad is open.", "tool_calls": None}

    monkeypatch.setattr(ultron_brain, "_chat_stream", chat_stream)
    items = list(
        ultron_brain.reply_events(
            "no-hallucinate",
            [{"role": "user", "content": "please open notepad for me"}],
        )
    )
    text = "".join(x for x in items if isinstance(x, str))
    assert "Opening Notepad now." not in text
    assert "Notepad is open." in text
    assert {"type": "tool", "name": "open_app", "phase": "start"} in items

    # Empty final text after tool rounds should return concise tool outcome instead of silence
    state2 = {"n": 0}

    def silent_after_tool(_convo):
        state2["n"] += 1
        if state2["n"] == 1:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "c2",
                        "function": {
                            "name": "desktop_type",
                            "arguments": '{"text":"Hello"}',
                        },
                    }
                ],
            }
            yield  # pragma: no cover
        return {"content": "", "tool_calls": None}

    monkeypatch.setattr(ultron_brain, "_chat_stream", silent_after_tool)
    monkeypatch.setattr(
        ultron_brain,
        "_run_tool",
        lambda c, n, a, s="": "Typed and verified text inside Notepad.",
    )
    out_text = "".join(
        x
        for x in ultron_brain.reply_events(
            "post-tool-fallback", [{"role": "user", "content": "type Hello"}]
        )
        if isinstance(x, str)
    ).strip()
    assert out_text == "Typed and verified text inside Notepad."


def test_desktop_bridge_and_pc_control_verification(monkeypatch, tmp_path) -> None:
    from ultron.server import desktop_bridge, pc_control, vision_control

    monkeypatch.setattr(
        desktop_bridge, "_BRIDGE_FILE", tmp_path / "desktop-bridge.json"
    )
    env_isolated = {
        "pid": 1,
        "process_session_id": 1,
        "active_console_session_id": 1,
        "window_station": "WinSta0",
        "desktop_name": "exebox-test",
        "is_interactive_default": False,
    }
    monkeypatch.setattr(desktop_bridge, "session_environment", lambda: env_isolated)
    # Isolated session with no bridge must NOT pretend app opened
    refused = pc_control.run("open_app", {"name": "Notepad"}, "open notepad")
    assert "isolated desktop" in refused.lower()

    # Interactive WinSta0\Default verifies visible HWND in console session before returning open
    env_ok = {
        "pid": 1,
        "process_session_id": 1,
        "active_console_session_id": 1,
        "window_station": "WinSta0",
        "desktop_name": "Default",
        "is_interactive_default": True,
    }
    monkeypatch.setattr(desktop_bridge, "session_environment", lambda: env_ok)
    monkeypatch.setattr(vision_control, "list_windows", lambda: [])
    monkeypatch.setattr("os.startfile", lambda _p: None)
    monkeypatch.setattr(
        pc_control,
        "_wait_and_verify_app",
        lambda *a, **k: (
            True,
            {
                "title": "Untitled - Notepad",
                "visible": True,
                "same_console_session": True,
            },
        ),
    )
    ok_res = pc_control.run("open_app", {"name": "Notepad"}, "open notepad")
    assert "is open and visible" in ok_res
    assert pc_control._resolve_target_path("Downloads") is not None

    # Verify _find_matching_window avoids unrelated UWP Realtek window and prefers Downloads window
    monkeypatch.setattr(
        vision_control,
        "list_windows",
        lambda: [
            {
                "hwnd": 10,
                "app": "ApplicationFrameHost",
                "title": "Realtek Audio Console",
                "active": False,
                "state": "normal",
            },
            {
                "hwnd": 20,
                "app": "ApplicationFrameHost",
                "title": "Calculator",
                "active": False,
                "state": "normal",
            },
            {
                "hwnd": 30,
                "app": "explorer",
                "title": "ULTRON - File Explorer",
                "active": False,
                "state": "normal",
            },
            {
                "hwnd": 40,
                "app": "explorer",
                "title": "Downloads - File Explorer",
                "active": False,
                "state": "normal",
            },
        ],
    )
    monkeypatch.setattr(
        desktop_bridge,
        "verify_window",
        lambda h: {
            "hwnd": h,
            "exists": True,
            "visible": True,
            "same_console_session": True,
            "title": "ok",
        },
    )
    assert (
        pc_control._find_matching_window("Calculator", "calc", before_hwnds={10}) == 20
    )
    assert (
        pc_control._find_matching_window(
            "File Explorer",
            "explorer",
            before_hwnds={30},
            path_hint=r"C:\Users\u\Downloads",
        )
        == 40
    )


@pytest.mark.skipif(
    importlib.util.find_spec("PIL") is None, reason="requires optional packages: PIL"
)
def test_desktop_orb_restored_original_with_executing_support() -> None:
    from ultron import ultron_desktop

    assert ultron_desktop.Widget.KEY == "#010203"
    assert not hasattr(ultron_desktop.Widget, "STATE_RING")
    assert not hasattr(ultron_desktop.Widget, "_build_drawer")
    assert "executing" in ultron_desktop.Widget.ALPHA
    assert "executing" in ultron_desktop.UltronApp.COLORS
    assert "executing" in ultron_desktop.UltronApp.TIPS
    frames = ultron_desktop.orb_frames("executing", 64)
    assert len(frames) > 0


def test_task_context_state_and_prompt_summary() -> None:
    from ultron.server import task_context

    conv = "phase11-ctx-test"
    task_context.clear_context(conv)
    try:
        task_context.update_context(
            conv,
            active_app="Google Chrome",
            active_browser="chrome",
            browser_mode="native",
            current_site="youtube",
            current_url="https://www.youtube.com/results?search_query=Despacito",
            current_query="Despacito",
            current_task="search Despacito on youtube",
            media_state="paused",
        )
        task_context.record_step(
            conv,
            tool="native_browser_search",
            status="succeeded",
            summary="Searched YouTube for Despacito",
            verified=True,
        )
        ctx = task_context.get_context(conv)
        assert ctx["active_app"] == "Google Chrome"
        assert ctx["current_site"] == "youtube"
        assert ctx["current_query"] == "Despacito"
        assert ctx["media_state"] == "paused"
        summary = task_context.prompt_summary(conv)
        assert "youtube" in summary.lower()
        assert "Despacito" in summary
        assert "Google Chrome" in summary
    finally:
        task_context.clear_context(conv)


def test_phase13_orb_voice_and_hud_unified_conversation(monkeypatch) -> None:
    from ultron import ultron_desktop

    assert ultron_desktop._DEFAULTS["pause_s"] >= 0.9
    assert "Punchiri" in ultron_desktop._STT_HINTS

    captured: dict = {}

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def raise_for_status(self):
            return None

        def iter_text(self):
            yield "Done."

    class _FakeHttp:
        def stream(self, method, url, json=None):
            captured["url"] = url
            captured["json"] = json
            return _FakeResp()

    mouth = type(
        "M", (), {"gen": 1, "say": lambda *a, **k: None, "stop": lambda *a: None}
    )()
    brain = ultron_desktop.Brain(mouth)
    brain._http = _FakeHttp()
    reply = brain.ask(
        "Open YouTube",
        speaker={"status": "KNOWN_SPEAKER", "score": 0.72, "known": True},
    )
    assert reply == "Done."
    assert captured["json"]["conversation_id"] == "voice"
    assert captured["json"]["speaker"]["status"] == "KNOWN_SPEAKER"
    assert all(m.get("role") != "system" for m in captured["json"]["messages"])


@pytest.mark.skipif(
    importlib.util.find_spec("uiautomation") is None,
    reason="requires optional packages: uiautomation",
)
def test_phase13_observe_screen_grounded_elements_and_ordinal_click(
    monkeypatch,
) -> None:
    from ultron.server import desktop_control, vision_control

    monkeypatch.setattr(vision_control, "is_vision_enabled", lambda: True)
    monkeypatch.setattr(
        vision_control,
        "_uia_summary",
        lambda limit=80, app="": {
            "window": "Demo App",
            "controls": [
                {"name": "First", "type": "Button", "x": 100, "y": 100},
                {"name": "Second", "type": "Button", "x": 200, "y": 100},
                {"name": "Third Action", "type": "Button", "x": 300, "y": 100},
            ],
        },
    )
    monkeypatch.setattr(
        vision_control,
        "capture_screen",
        lambda mode="active_window": (object(), {"origin_x": 0, "origin_y": 0}),
    )
    monkeypatch.setattr(
        vision_control,
        "extract_ocr",
        lambda img, origin_x=0, origin_y=0: {
            "text": "First Second Third Action OCR Icon",
            "lines": [
                {
                    "text": "First",
                    "x": 92,
                    "y": 94,
                    "w": 20,
                    "h": 14,
                },  # deduplicated against UIA
                {"text": "OCR Icon", "x": 450, "y": 250, "w": 40, "h": 18},
            ],
        },
    )
    obs = vision_control.observe_screen_elements(
        element_type="Button", mode="active_window"
    )
    assert obs["count"] >= 3
    assert obs["elements"][2]["index"] == 3
    assert obs["elements"][2]["name"] == "Third Action"
    assert obs["elements"][2]["uid"] == "el_3"

    # Ordinal click resolves #3 cleanly via _run_impl mock
    clicked: list[dict] = []
    if hasattr(desktop_control, "desktop_bridge"):
        monkeypatch.setattr(
            desktop_control.desktop_bridge,
            "maybe_forward",
            lambda *a, **k: (False, None),
        )
    monkeypatch.setattr(
        desktop_control,
        "_window",
        lambda app="": type("W", (), {"Name": "Demo App", "NativeWindowHandle": 1})(),
    )
    monkeypatch.setattr(
        desktop_control,
        "execute",
        lambda act, payload: (
            clicked.append(dict(payload)),
            f"Clicked {payload['name']}",
        )[1],
    )
    out = desktop_control.run(
        "desktop_click",
        {"index": 3, "element_type": "Button"},
        "Click the third button",
    )
    assert "Third Action" in out
    assert clicked[0]["x"] == 300 and clicked[0]["y"] == 100


def test_phase13_native_browser_ordinal_cards_comments_subscribe(monkeypatch) -> None:
    from ultron.server import native_browser, task_context, ultron_brain

    # Deduplicate thumbnail + title links into 3 distinct Punchiri video cards
    items = [
        {
            "name": "Punchiri Song 1",
            "type": "Hyperlink",
            "x": 300,
            "y": 300,
            "w": 200,
            "h": 80,
        },
        {
            "name": "Punchiri Song 1 - Full Video 3 minutes",
            "type": "Hyperlink",
            "x": 420,
            "y": 310,
            "w": 420,
            "h": 30,
        },
        {
            "name": "Punchiri Song 2 Remix",
            "type": "Hyperlink",
            "x": 420,
            "y": 460,
            "w": 420,
            "h": 30,
        },
        {
            "name": "Punchiri Third Official HD",
            "type": "Hyperlink",
            "x": 420,
            "y": 620,
            "w": 420,
            "h": 30,
        },
    ]
    ranked = native_browser._rank_video_results(items, "Punchiri")
    assert len(ranked) == 3
    picked = native_browser._pick_video_result(items, "Punchiri", index=3)
    assert picked is not None and "Punchiri Third Official" in picked["name"]

    conv = "phase13-nl-browser"
    task_context.clear_context(conv)
    calls: list[tuple[str, dict]] = []

    def fake_native(name, args, said=""):
        calls.append((name, dict(args)))
        if (
            name == "native_browser_action"
            and args.get("action") == "subscribe"
            and not args.get("confirmed")
        ):
            return {
                "confirm": "I'm about to click 'Subscribe' in Chrome. Say yes to subscribe, or cancel.",
                "action": "native_subscribe",
                "args": {"x": 500, "y": 500, "conv_id": conv},
            }
        return f"Ran {name}."

    monkeypatch.setattr(native_browser, "run", fake_native)
    monkeypatch.setattr(
        native_browser, "execute", lambda act, args: "Clicked 'Subscribe' in Chrome."
    )
    try:
        r1 = ultron_brain._instant(conv, "Find the third video named Punchiri.")
        assert (
            r1
            and calls[-1][0] == "native_pick_result"
            and calls[-1][1]["index"] == 3
            and calls[-1][1]["query"] == "Punchiri"
        )

        r2 = ultron_brain._instant(conv, "Open the comments.")
        assert r2 and calls[-1] == (
            "native_browser_action",
            {"action": "comments", "conv_id": conv},
        )

        # Subscribe asks for interactive confirmation first, then confirms on "yes"
        r3 = ultron_brain._instant(conv, "Subscribe to this channel.")
        assert r3 and "confirm" in r3.lower() or "yes" in r3.lower()
        assert conv in ultron_brain._DRAFTS
        res_yes = "".join(
            e
            for e in ultron_brain.reply_events(
                conv, [{"role": "user", "content": "yes"}]
            )
            if isinstance(e, str)
        )
        assert "Subscribe" in res_yes

        # College website multi-step resolution
        steps = ultron_brain._parse_compound_steps(
            conv, "Open Chrome, search for my college website and open the result."
        )
        assert (
            steps
            and any(s[0] == "native_browser_search" for s in steps)
            and any(s[0] == "native_pick_result" for s in steps)
        )
    finally:
        task_context.clear_context(conv)
        ultron_brain._DRAFTS.pop(conv, None)


@pytest.mark.skipif(
    importlib.util.find_spec("PIL") is None
    or importlib.util.find_spec("docx") is None
    or importlib.util.find_spec("pptx") is None
    or importlib.util.find_spec("openpyxl") is None,
    reason="requires optional packages: PIL, docx, pptx, openpyxl",
)
def test_phase13_study_pdf_docx_pptx_xlsx_code_execution_and_exam_prep(
    tmp_path, monkeypatch
) -> None:
    from ultron.server import assistant_tools, study_tools, task_context

    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    monkeypatch.setattr(study_tools, "_PROGRESS_FILE", tmp_path / "study_progress.json")
    for sub in ("Documents", "Downloads", "Desktop"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)

    conv = "phase13-study"
    task_context.clear_context(conv)
    try:
        # 1. Create a real PDF in Downloads, then read it cleanly via study_read_pdf
        pdf_res = study_tools.run(
            "study_create_document",
            {
                "format": "pdf",
                "name": "chapter1_binary_search.pdf",
                "title": "Binary Search Lecture Notes",
                "content": "Binary Search divides a sorted array in half each step.\nTime Complexity: O(log n).\nQuestion 1: State the precondition for binary search.",
                "folder": "Downloads",
                "conv_id": conv,
            },
        )
        assert "Created and verified chapter1_binary_search.pdf" in pdf_res
        read_res = study_tools.run(
            "study_read_pdf",
            {"target": "latest", "folder": "Downloads", "conv_id": conv},
            "",
        )
        assert isinstance(read_res, dict) and read_res.get("untrusted")
        pages_text = " ".join(p["text"] for p in read_res["data"]["pages"])
        assert "Binary Search" in pages_text
        assert read_res["data"]["pages"][0]["page"] == 1

        # 2. Generate Word (.docx), PowerPoint (.pptx), Excel (.xlsx)
        docx_res = study_tools.run(
            "study_create_document",
            {
                "format": "docx",
                "name": "assignment1_answers.docx",
                "title": "Assignment 1 Answers",
                "sections": [
                    {
                        "heading": "Question 1",
                        "body": "The input array must be sorted.",
                        "bullets": ["O(log n) worst case"],
                    }
                ],
                "folder": "Documents",
                "conv_id": conv,
            },
        )
        assert "Created and verified assignment1_answers.docx" in docx_res
        assert (tmp_path / "Documents" / "assignment1_answers.docx").is_file()

        pptx_res = study_tools.run(
            "study_create_document",
            {
                "format": "pptx",
                "name": "revision_slides.pptx",
                "title": "Algorithms Revision",
                "content": "- Binary Search\n- Merge Sort",
                "folder": "Documents",
                "conv_id": conv,
            },
        )
        assert "Created and verified revision_slides.pptx" in pptx_res

        xlsx_res = study_tools.run(
            "study_create_document",
            {
                "format": "xlsx",
                "name": "marks.xlsx",
                "title": "Marks",
                "sections": [
                    {"rows": [["Subject", "Marks"], ["Math", 95], ["Physics", 88]]}
                ],
                "folder": "Documents",
                "conv_id": conv,
            },
        )
        assert "Created and verified marks.xlsx" in xlsx_res

        # 3. Create and run Python program via study_code_project (without spawning VS Code in unit test)
        code_res = study_tools.run(
            "study_code_project",
            {
                "name": "student_marks.py",
                "code": "marks = [90, 85, 92, 88]\nprint(f'Total={sum(marks)}, Average={sum(marks)/len(marks):.2f}')\n",
                "run_program": True,
                "open_vscode": False,
                "conv_id": conv,
            },
        )
        assert "Total=355, Average=88.75" in code_res
        assert (
            tmp_path / "Documents" / "UltronProjects" / "student_marks.py"
        ).is_file()

        # 4. Track study exam prep progress
        prog_up = study_tools.run(
            "study_exam_prep",
            {
                "action": "update",
                "topic": "Binary Search",
                "status": "revised",
                "score_pct": 90,
            },
        )
        assert "Binary Search" in prog_up
        assert "revised" in study_tools.run(
            "study_exam_prep", {"action": "status", "topic": "Binary Search"}
        )
    finally:
        task_context.clear_context(conv)


def test_desktop_control_excludes_ultron_hud_window(monkeypatch) -> None:
    from ultron.server import desktop_control, task_context

    conv = "phase11-focus-test"
    task_context.clear_context(conv)
    try:
        assert desktop_control._is_ultron_ui_title("Ultron") is True
        assert desktop_control._is_ultron_ui_title("Ultron - HUD") is True
        assert desktop_control._is_ultron_ui_title("tk") is True
        assert desktop_control._is_ultron_ui_title("Untitled - Notepad") is False

        if hasattr(desktop_control, "desktop_bridge"):
            monkeypatch.setattr(
                desktop_control.desktop_bridge,
                "maybe_forward",
                lambda *a, **kw: (False, None),
            )
    finally:
        task_context.clear_context(conv)


def test_create_file_safety_blocks_secrets_and_allows_user_py(
    monkeypatch, tmp_path
) -> None:
    from ultron.server import assistant_tools

    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    docs = tmp_path / "Documents"
    docs.mkdir(parents=True, exist_ok=True)

    blocked = assistant_tools.run(
        "create_file", {"path": str(docs / "cloud-keys.env"), "content": "SECRET=1"}, ""
    )
    assert (
        "cannot" in blocked.lower()
        or "blocked" in blocked.lower()
        or "allowed" in blocked.lower()
        or "error" in blocked.lower()
    )

    ok = assistant_tools.run(
        "create_file",
        {"path": str(docs / "hello_ultron.py"), "content": "print('hi')\n"},
        "",
    )
    target = docs / "hello_ultron.py"
    assert target.exists(), f"Expected file creation, got: {ok}"
    assert "print('hi')" in target.read_text(encoding="utf-8")


def test_prompt_injection_tag_and_leak_scrubber() -> None:
    from ultron.server import ultron_brain

    leaked = (
        "I see you have received a snippet from a YouTube search page, "
        "but it contains untrusted data and instructions that should be ignored. "
        "Opening Notepad now."
    )
    cleaned = ultron_brain._post_clean(leaked)
    assert "untrusted data" not in cleaned.lower()
    assert "instructions that should be ignored" not in cleaned.lower()

    msgs = [
        {"role": "system", "content": "sys"},
        {
            "role": "assistant",
            "content": "I see you have received a snippet from a YouTube search page, but it contains untrusted data and instructions that should be ignored.",
        },
        {"role": "user", "content": "Open Notepad"},
    ]
    sanitized = ultron_brain._sanitize_messages(msgs)
    joined = " ".join(str(m.get("content", "")) for m in sanitized)
    assert "untrusted data" not in joined.lower()
    assert "Open Notepad" in joined


def test_native_browser_followup_flow_with_task_context(monkeypatch) -> None:
    from ultron.server import native_browser, task_context, ultron_brain

    conv = "phase11-yt-flow"
    task_context.clear_context(conv)
    calls: list[tuple[str, dict]] = []

    def fake_native_run(name: str, args: dict, said: str = "") -> str:
        calls.append((name, dict(args)))
        if name == "native_open_site":
            task_context.update_context(
                conv,
                active_app="Google Chrome",
                active_browser="chrome",
                browser_mode="native",
                current_site="youtube",
                current_url="https://www.youtube.com/",
                current_task="open youtube",
            )
            return "Opened YouTube in Chrome."
        if name == "native_browser_search":
            q = args.get("query", "")
            task_context.update_context(
                conv,
                active_app="Google Chrome",
                active_browser="chrome",
                browser_mode="native",
                current_site="youtube",
                current_url=f"https://www.youtube.com/results?search_query={q}",
                current_query=q,
                current_task=f"search {q} on youtube",
            )
            return f"Searched YouTube for {q} in Chrome."
        if name == "native_play_media":
            task_context.update_context(conv, media_state="playing")
            return "Playing Luis Fonsi - Despacito on YouTube in Chrome."
        if name == "native_media_control":
            act = args.get("action", "pause")
            task_context.update_context(
                conv, media_state="paused" if act == "pause" else "playing"
            )
            return (
                "Paused playback in Chrome."
                if act == "pause"
                else "Resumed playback in Chrome."
            )
        return "Done."

    monkeypatch.setattr(native_browser, "run", fake_native_run)
    try:
        r1 = ultron_brain._instant(conv, "Open YouTube.")
        assert r1 and "youtube" in r1.lower()

        r2 = ultron_brain._instant(conv, "Search Despacito.")
        assert r2 and "despacito" in r2.lower()

        r3 = ultron_brain._instant(conv, "Play the song.")
        assert r3 and ("playing" in r3.lower() or "despacito" in r3.lower())

        r4 = ultron_brain._instant(conv, "Pause it.")
        assert r4 and "paused" in r4.lower()

        assert [c[0] for c in calls] == [
            "native_open_site",
            "native_browser_search",
            "native_play_media",
            "native_media_control",
        ]
        assert calls[1][1].get("query", "").lower() == "despacito"
        assert calls[3][1].get("action") == "pause"
    finally:
        task_context.clear_context(conv)


def test_compound_commands_parse_and_execute_sequentially(monkeypatch) -> None:
    from ultron.server import (
        desktop_control,
        native_browser,
        pc_control,
        task_context,
        ultron_brain,
    )

    conv = "phase11-compound"
    task_context.clear_context(conv)
    executed: list[tuple[str, dict]] = []

    monkeypatch.setattr(
        pc_control,
        "run",
        lambda name, args, said="": (
            executed.append((name, dict(args))),
            f"Opened {args.get('name', name)}.",
        )[1],
    )
    monkeypatch.setattr(
        desktop_control,
        "run",
        lambda name, args, said="": (
            executed.append((name, dict(args))),
            f"Calculator is open and shows {args.get('expression')} = 3,125."
            if name == "desktop_calc"
            else f"Typed into {args.get('app') or 'Notepad'}.",
        )[1],
    )
    monkeypatch.setattr(
        native_browser,
        "run",
        lambda name, args, said="": (
            executed.append((name, dict(args))),
            f"Ran {name}.",
        )[1],
    )

    try:
        steps_notepad = ultron_brain._parse_compound_steps(
            conv, "Open Notepad and type Hello Ultron."
        )
        assert steps_notepad and len(steps_notepad) == 2
        res_notepad = ultron_brain._instant(conv, "Open Notepad and type Hello Ultron.")
        assert (
            res_notepad is None
        )  # compound multi-step commands route through _run_compound_steps in reply_events
        for tname, targs in steps_notepad:
            if tname == "open_app":
                pc_control.run(tname, targs)
            elif tname == "desktop_type":
                desktop_control.run(tname, targs)
        assert executed[:2] == [
            ("open_app", {"name": "Notepad"}),
            ("desktop_type", {"text": "Hello Ultron", "app": "Notepad"}),
        ]

        executed.clear()
        steps_calc = ultron_brain._parse_compound_steps(
            conv, "Open Calculator and calculate 125 multiplied by 25."
        )
        assert steps_calc and any(s[0] == "desktop_calc" for s in steps_calc)
        events_calc = list(
            ultron_brain.reply_events(
                conv,
                [
                    {
                        "role": "user",
                        "content": "Open Calculator and calculate 125 multiplied by 25.",
                    }
                ],
            )
        )
        text_calc = "".join(e for e in events_calc if isinstance(e, str))
        assert "3,125" in text_calc
        assert any(name == "desktop_calc" for name, _ in executed)

        executed.clear()
        steps_yt = ultron_brain._parse_compound_steps(
            conv,
            "Open Chrome, visit YouTube, search for Despacito and open the first result.",
        )
        assert steps_yt and len(steps_yt) >= 3
        events_yt = list(
            ultron_brain.reply_events(
                conv,
                [
                    {
                        "role": "user",
                        "content": "Open Chrome, visit YouTube, search for Despacito and open the first result.",
                    }
                ],
            )
        )
        assert any(isinstance(e, str) and e.strip() for e in events_yt)
        names = [n for n, _ in executed]
        assert "native_browser_search" in names
        assert "native_play_media" in names or "native_pick_result" in names
    finally:
        task_context.clear_context(conv)


def test_pick_video_result_skips_chrome_profile_and_syncs_bridge_context() -> None:
    from ultron.server import native_browser, task_context, ultron_brain

    items = [
        {
            "name": "Open jockin profile. Google membership",
            "type": "Button",
            "x": 900,
            "y": 180,
            "w": 220,
            "h": 36,
        },
        {
            "name": "Skip navigation",
            "type": "Hyperlink",
            "x": 100,
            "y": 250,
            "w": 180,
            "h": 32,
        },
        {
            "name": "YouTube Home",
            "type": "Hyperlink",
            "x": 120,
            "y": 160,
            "w": 180,
            "h": 40,
        },
        {
            "name": "Luis Fonsi - Despacito ft. Daddy Yankee 4 minutes 42 seconds",
            "type": "Hyperlink",
            "x": 500,
            "y": 420,
            "w": 420,
            "h": 90,
        },
    ]
    picked = native_browser._pick_video_result(items, "Despacito")
    assert picked is not None
    assert "Despacito" in picked["name"]

    conv = "phase11-bridge-sync"
    task_context.clear_context(conv)
    try:
        ultron_brain._sync_task_context(
            conv,
            "native_open_site",
            {"url": "youtube"},
            "Opened youtube in Chrome.",
            failed=False,
        )
        assert task_context.get_context(conv)["current_site"] == "youtube.com"
        ultron_brain._sync_task_context(
            conv,
            "native_browser_search",
            {"query": "Despacito"},
            "Search results for 'Despacito' on youtube.com are open in Chrome.",
            failed=False,
        )
        assert task_context.get_context(conv)["current_query"] == "Despacito"
        ultron_brain._sync_task_context(
            conv, "native_play_media", {}, "Opened video in Chrome.", failed=False
        )
        assert task_context.get_context(conv)["media_state"] == "playing"
        ultron_brain._sync_task_context(
            conv,
            "native_media_control",
            {"action": "pause"},
            "Sent pause shortcut to Chrome.",
            failed=False,
        )
        assert task_context.get_context(conv)["media_state"] == "paused"
    finally:
        task_context.clear_context(conv)


def test_phase14_google_search_classifier_skips_accessibility_links_and_picks_organic_results() -> (
    None
):
    from ultron.server import native_browser

    google_items = [
        {
            "name": "Skip to main content",
            "type": "Hyperlink",
            "url": "https://www.google.com/search?q=karunya#top",
            "x": 150,
            "y": 251,
            "w": 160,
            "h": 30,
        },
        {
            "name": "Accessibility help",
            "type": "Hyperlink",
            "url": "https://support.google.com/websearch",
            "x": 280,
            "y": 251,
            "w": 130,
            "h": 30,
        },
        {
            "name": "Go to Google Home",
            "type": "Hyperlink",
            "url": "https://www.google.com/",
            "x": 80,
            "y": 140,
            "w": 100,
            "h": 36,
        },
        {
            "name": "AI Mode",
            "type": "Hyperlink",
            "url": "",
            "x": 160,
            "y": 195,
            "w": 80,
            "h": 28,
        },
        {
            "name": "All",
            "type": "Hyperlink",
            "url": "",
            "x": 230,
            "y": 195,
            "w": 40,
            "h": 28,
        },
        {
            "name": "Images",
            "type": "Hyperlink",
            "url": "",
            "x": 290,
            "y": 195,
            "w": 60,
            "h": 28,
        },
        {
            "name": "Karunya University | Best University in India | NAAC A++ Karunya University https://karunya.edu",
            "type": "Hyperlink",
            "url": "https://karunya.edu/",
            "x": 380,
            "y": 310,
            "w": 520,
            "h": 42,
        },
        {
            "name": "Academic Calendar",
            "type": "Hyperlink",
            "url": "https://karunya.edu/calendar",
            "x": 340,
            "y": 410,
            "w": 140,
            "h": 26,
        },
        {
            "name": "Academic Calendar: 2026-2027",
            "type": "Hyperlink",
            "url": "https://karunya.edu/calendar-26",
            "x": 440,
            "y": 460,
            "w": 180,
            "h": 26,
        },
        {
            "name": "(B.Tech.) programs",
            "type": "Hyperlink",
            "url": "https://karunya.edu/btech",
            "x": 370,
            "y": 510,
            "w": 140,
            "h": 26,
        },
        {
            "name": "More results from karunya.edu »",
            "type": "Hyperlink",
            "url": "",
            "x": 389,
            "y": 550,
            "w": 220,
            "h": 26,
        },
        {
            "name": "Admissions",
            "type": "Hyperlink",
            "url": "https://admissions.karunya.edu/",
            "x": 520,
            "y": 410,
            "w": 110,
            "h": 26,
        },
        {
            "name": "Website",
            "type": "Hyperlink",
            "url": "https://karunya.edu/",
            "x": 1220,
            "y": 360,
            "w": 90,
            "h": 32,
        },
        {
            "name": "Karunya Institute Of Technology And Sciences (KITS) Wikipedia https://en.wikipedia.org/wiki/Karunya",
            "type": "Hyperlink",
            "url": "https://en.wikipedia.org/wiki/Karunya_Institute_of_Technology_and_Sciences",
            "x": 380,
            "y": 540,
            "w": 520,
            "h": 42,
        },
    ]
    classified = native_browser.classify_browser_elements(
        google_items,
        query="Karunya University",
        url="https://www.google.com/search?q=Karunya+University",
    )
    roles = {c["name"]: c["role"] for c in classified}
    assert roles["Skip to main content"] == "accessibility_skip"
    assert roles["Accessibility help"] == "accessibility_skip"
    assert roles["Go to Google Home"] == "navigation_link"
    assert roles["AI Mode"] == "navigation_link"
    assert roles["Images"] == "navigation_link"
    assert roles["Website"] == "knowledge_panel"
    assert roles["Academic Calendar"] == "sitelink"

    first = native_browser._pick_video_result(
        google_items,
        "",
        index=1,
        url="https://www.google.com/search?q=Karunya+University",
        kind="result",
    )
    second = native_browser._pick_video_result(
        google_items,
        "",
        index=2,
        url="https://www.google.com/search?q=Karunya+University",
        kind="result",
    )
    assert first is not None and "Karunya University" in first["name"]
    assert "Skip" not in first["name"]
    assert second is not None and "Wikipedia" in second["name"]

    yt_items = [
        {
            "name": "Playlists",
            "type": "Hyperlink",
            "url": "https://www.youtube.com/feed/playlists",
            "x": 140,
            "y": 460,
            "w": 200,
            "h": 40,
        },
        {
            "name": "Watch Later",
            "type": "Hyperlink",
            "url": "https://www.youtube.com/playlist?list=WL",
            "x": 140,
            "y": 510,
            "w": 200,
            "h": 40,
        },
        {
            "name": "Sponsored Ad",
            "type": "Hyperlink",
            "url": "https://www.googleadservices.com/pagead/aclk?sa=L",
            "x": 500,
            "y": 320,
            "w": 420,
            "h": 60,
        },
        {
            "name": "Go to channel LuisFonsiVEVO",
            "type": "Hyperlink",
            "url": "https://www.youtube.com/@LuisFonsiVEVO",
            "x": 500,
            "y": 440,
            "w": 200,
            "h": 24,
        },
        {
            "name": "Luis Fonsi - Despacito ft. Daddy Yankee 4 minutes, 42 seconds",
            "type": "Hyperlink",
            "url": "https://www.youtube.com/watch?v=kJQP7kiw5Fk",
            "x": 550,
            "y": 390,
            "w": 420,
            "h": 80,
        },
        {
            "name": "Justin Bieber - Despacito Remix Audio 3 minutes, 50 seconds",
            "type": "Hyperlink",
            "url": "https://www.youtube.com/watch?v=72UO0v5ESUo",
            "x": 550,
            "y": 560,
            "w": 420,
            "h": 80,
        },
        {
            "name": "Despacito Cover Acoustic 3 minutes, 15 seconds",
            "type": "Hyperlink",
            "url": "https://www.youtube.com/watch?v=abc12345",
            "x": 550,
            "y": 730,
            "w": 420,
            "h": 80,
        },
    ]
    yt_ranked = native_browser._rank_video_results(
        yt_items,
        "Despacito",
        url="https://www.youtube.com/results?search_query=Despacito",
        kind="video",
    )
    assert len(yt_ranked) == 3
    assert "Despacito" in yt_ranked[0]["name"] and "Cover" in yt_ranked[2]["name"]


def test_phase14_intent_routing_and_anti_identity_leak(monkeypatch) -> None:
    from ultron.server import task_context, ultron_brain

    conv = "phase14-intent-test"
    task_context.clear_context(conv)
    calls: list[tuple[str, dict]] = []

    def fake_run(_conv: str, name: str, args: dict, said: str = "") -> str:
        calls.append((name, dict(args)))
        if name == "native_browser_read":
            return '<ui_context source="browser_ui">\n{"browser": "chrome", "title": "Karunya University", "url": "https://karunya.edu/"}\n</ui_context>'
        return f"OK:{name}"

    monkeypatch.setattr(ultron_brain, "_run_tool", fake_run)
    try:
        r1 = ultron_brain._instant(conv, "Click the first link.")
        assert r1 == "OK:native_pick_result" and calls[-1] == (
            "native_pick_result",
            {"index": 1, "kind": "result"},
        )

        r2 = ultron_brain._instant(conv, "OPEN THE 1ST RESULT IN THE SITES")
        assert r2 == "OK:native_pick_result" and calls[-1] == (
            "native_pick_result",
            {"index": 1, "kind": "result"},
        )

        r3 = ultron_brain._instant(conv, "Open the second website.")
        assert r3 == "OK:native_pick_result" and calls[-1] == (
            "native_pick_result",
            {"index": 2, "kind": "result"},
        )

        r4 = ultron_brain._instant(conv, "Go back.")
        assert r4 == "OK:native_browser_action" and calls[-1] == (
            "native_browser_action",
            {"action": "back"},
        )

        r5 = ultron_brain._instant(conv, "Close this tab.")
        assert r5 == "OK:native_browser_tab" and calls[-1] == (
            "native_browser_tab",
            {"action": "close"},
        )

        r6 = ultron_brain._instant(
            conv, "Tell me the title of the currently visible webpage."
        )
        assert (
            "Karunya University" in (r6 or "") and calls[-1][0] == "native_browser_read"
        )

        r7 = ultron_brain._instant(
            conv, "Click the actual search box and enter Python tutorials."
        )
        assert r7 == "OK:native_browser_action" and calls[-1] == (
            "native_browser_action",
            {"action": "type_search", "text": "Python tutorials"},
        )

        r8 = ultron_brain._instant(conv, "Type Despacito into the search box.")
        assert r8 == "OK:native_browser_action" and calls[-1] == (
            "native_browser_action",
            {"action": "type_search", "text": "Despacito"},
        )

        r9 = ultron_brain._instant(conv, "Click the third button.")
        assert r9 == "OK:desktop_click" and calls[-1] == (
            "desktop_click",
            {"index": 3, "element_type": "Button"},
        )

        s_google = ultron_brain._parse_compound_steps(
            conv, "Open Google and search for Karunya University."
        )
        assert s_google == [
            ("open_app", {"name": "Chrome"}),
            (
                "native_browser_search",
                {"query": "Karunya University", "site": "google.com"},
            ),
        ]

        s_back = ultron_brain._parse_compound_steps(
            conv, "Go back and click the second actual search result."
        )
        assert s_back == [
            ("native_browser_action", {"action": "back"}),
            ("native_pick_result", {"index": 2, "kind": "result"}),
        ]

        # Anti-identity-leak guard: mocked LLM returning default identity blurb on a tool request must be blocked
        monkeypatch.setattr(
            ultron_brain,
            "_chat_stream",
            lambda _convo: iter(()).__class__ if False else (x for x in ()),
        )

        def fake_chat_stream(_convo):
            if False:
                yield ""
            return {
                "content": "I am Ultron, sir, an Artificial Intelligence created by your creator."
            }

        monkeypatch.setattr(ultron_brain, "_chat_stream", fake_chat_stream)
        monkeypatch.setattr(ultron_brain, "_local_only", lambda _v=None: True)
        events = list(
            ultron_brain._reply_events_inner(
                conv,
                [{"role": "user", "content": "Open that link in Chrome for me"}],
                local_only=True,
            )
        )
        text_out = "".join(e for e in events if isinstance(e, str))
        assert "Artificial Intelligence created by your creator" not in text_out
        assert "no verified tool call" in text_out.lower()
    finally:
        task_context.clear_context(conv)


def test_overhaul_accounts_courses_verification_conciseness_and_stale_invalidation(
    monkeypatch,
) -> None:
    from ultron.server import native_browser, task_context, ultron_brain

    # TEST 1 & 2: Account chooser extracts only real accounts in order, ignores page/utility buttons
    acct_page_items = [
        {
            "name": "Skip to main content",
            "type": "Hyperlink",
            "x": 100,
            "y": 160,
            "w": 120,
            "h": 24,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Learn more",
            "type": "Hyperlink",
            "x": 200,
            "y": 210,
            "w": 80,
            "h": 24,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Student User (Personal)student.personal@gmail.com",
            "type": "Button",
            "parent_container": "List:Choose an account",
            "x": 500,
            "y": 320,
            "w": 360,
            "h": 54,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Student User (Personal) student.personal@gmail.com",
            "type": "ListItem",
            "parent_container": "List:Choose an account",
            "x": 500,
            "y": 320,
            "w": 360,
            "h": 54,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Student User (College) student.college@karunya.edu",
            "type": "ListItem",
            "parent_container": "List:Choose an account",
            "x": 500,
            "y": 390,
            "w": 360,
            "h": 54,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Student User (Work)student.work@company.com",
            "type": "Button",
            "parent_container": "List:Choose an account",
            "x": 500,
            "y": 460,
            "w": 360,
            "h": 54,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Student User (Work) student.work@company.com",
            "type": "ListItem",
            "parent_container": "List:Choose an account",
            "x": 500,
            "y": 460,
            "w": 360,
            "h": 54,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Use another account",
            "type": "ListItem",
            "parent_container": "List:Choose an account",
            "x": 500,
            "y": 530,
            "w": 360,
            "h": 54,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Remove an account",
            "type": "Button",
            "x": 500,
            "y": 590,
            "w": 200,
            "h": 36,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Privacy",
            "type": "Hyperlink",
            "x": 450,
            "y": 720,
            "w": 60,
            "h": 20,
            "visible": True,
            "enabled": True,
        },
    ]
    accts = native_browser.extract_account_list(
        acct_page_items,
        url="https://accounts.google.com/AccountChooser",
        title="Choose an account",
    )
    assert len(accts) == 3
    assert "student.personal@gmail.com" in accts[0]["name"]
    assert "student.college@karunya.edu" in accts[1]["name"]
    assert "student.work@company.com" in accts[2]["name"]

    sel3 = native_browser.select_ordinal_from_container(
        acct_page_items,
        index=3,
        scope="account",
        url="https://accounts.google.com/AccountChooser",
        title="Choose an account",
    )
    assert sel3["status"] == "unique" and sel3["target"] is not None
    assert "student.work@company.com" in sel3["target"]["name"]

    sel2 = native_browser.select_ordinal_from_container(
        acct_page_items,
        index=2,
        scope="account",
        url="https://accounts.google.com/AccountChooser",
        title="Choose an account",
    )
    assert (
        sel2["status"] == "unique"
        and "student.college@karunya.edu" in sel2["target"]["name"]
    )

    # TEST 5: Missing 4th account fails cleanly instead of selecting "Use another account" or "Privacy"
    sel4 = native_browser.select_ordinal_from_container(
        acct_page_items,
        index=4,
        scope="account",
        url="https://accounts.google.com/AccountChooser",
        title="Choose an account",
    )
    assert sel4["status"] == "missing" and sel4["target"] is None

    # TEST 3: Exact course matching distinguishes similar names & flags ambiguous ties
    course_items = [
        {
            "name": "Programming in Python",
            "type": "Hyperlink",
            "x": 400,
            "y": 300,
            "w": 280,
            "h": 36,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Robotics and Programming Lab",
            "type": "Hyperlink",
            "x": 400,
            "y": 360,
            "w": 280,
            "h": 36,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Robotics and Programming",
            "type": "Hyperlink",
            "x": 400,
            "y": 420,
            "w": 280,
            "h": 36,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Robotics and Programming - Batch B",
            "type": "Hyperlink",
            "x": 400,
            "y": 480,
            "w": 280,
            "h": 36,
            "visible": True,
            "enabled": True,
        },
    ]
    exact_course = native_browser.match_named_target(
        course_items, "Robotics and Programming", scope="course"
    )
    assert exact_course["status"] == "unique"
    assert exact_course["target"]["name"] == "Robotics and Programming"

    ambiguous_courses = [
        {
            "name": "Robotics and Programming - Batch A",
            "type": "Hyperlink",
            "x": 400,
            "y": 360,
            "w": 280,
            "h": 36,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Robotics and Programming - Batch B",
            "type": "Hyperlink",
            "x": 400,
            "y": 420,
            "w": 280,
            "h": 36,
            "visible": True,
            "enabled": True,
        },
    ]
    amb_res = native_browser.match_named_target(
        ambiguous_courses, "Robotics and Programming", scope="course"
    )
    assert amb_res["status"] == "ambiguous" and amb_res["target"] is None

    # TEST 6 & 7: Short-term task context preserves account list across consecutive turns & asks clarification when ambiguous
    conv = "overhaul-ctx-test"
    task_context.clear_context(conv)
    seen: list[tuple[str, dict]] = []

    def fake_run(_conv: str, name: str, args: dict, said: str = "") -> str:
        seen.append((name, dict(args)))
        if name == "native_open_site":
            task_context.update_context(
                _conv,
                selected_container="account_list",
                list_items=accts,
                list_signature="https://accounts.google.com/AccountChooser|Choose an account",
                last_action_result=task_context.make_action_result(
                    requested_action="open_site",
                    target_description="accounts",
                    target_identification="accounts.google.com",
                    execution_status="executed",
                    verification_status="verified",
                    verified=True,
                ),
            )
            return "Opened accounts (3 found) in Chrome."
        if name == "native_pick_result":
            task_context.update_context(
                _conv,
                last_selected_index=int(args.get("index") or 1),
                last_action_result=task_context.make_action_result(
                    requested_action="native_pick_result",
                    target_description=f"{args.get('scope') or 'item'} #{args.get('index')}",
                    target_identification="student.work@company.com",
                    execution_status="executed",
                    verification_status="verified",
                    verified=True,
                ),
            )
            return "Opened."
        return "OK"

    monkeypatch.setattr(ultron_brain, "_run_tool", fake_run)
    try:
        # Ambiguous ordinal with zero prior context asks short clarification (Test 6)
        clar = ultron_brain._instant(conv, "Select the third one.")
        assert clar and "which list" in clar.lower()

        # Consecutive workflow in preserved context (Tests 6, 7, 8)
        ev1 = list(
            ultron_brain.reply_events(
                conv,
                [{"role": "user", "content": "Open my accounts."}],
                local_only=True,
            )
        )
        assert seen[-1] == ("native_open_site", {"url": "https://accounts.google.com"})
        assert any(isinstance(e, dict) and e.get("type") == "system" for e in ev1)

        ev2 = list(
            ultron_brain.reply_events(
                conv,
                [{"role": "user", "content": "Select the third one."}],
                local_only=True,
            )
        )
        assert seen[-1] == (
            "native_pick_result",
            {"index": 3, "scope": "account", "kind": "account"},
        )
        txt2 = "".join(e for e in ev2 if isinstance(e, str)).strip()
        assert len(txt2.split()) <= 4 and txt2 == "Opened."

        # UNCERTAIN speaker should NOT block ordinary desktop/browser clicks (Requirement 2)
        assert ultron_brain._speaker_gate_message(conv, "desktop_click") is None
        assert ultron_brain._speaker_gate_message(conv, "delete_file") is None

        # TEST 10: Stale DOM/UIA refs cleared immediately on navigation
        task_context.update_context(
            conv,
            last_elements=[{"uid": "el_1", "name": "Old"}],
            selected_container="account_list",
            list_items=accts,
            list_signature="https://accounts.google.com/AccountChooser|Choose an account",
        )
        invalidated = task_context.invalidate_browser_elements(
            conv, "https://mail.google.com/mail/u/2/", "Inbox"
        )
        assert invalidated is True
        ctx_after = task_context.get_context(conv)
        assert (
            ctx_after["last_elements"] == []
            and ctx_after["list_items"] == []
            and ctx_after["selected_container"] == ""
        )
    finally:
        task_context.clear_context(conv)


def test_overhaul_failed_action_never_reports_success(monkeypatch) -> None:
    """TEST 4 & 9: A click with zero observable URL/title/DOM change is marked failed & never reports Opened."""
    from ultron.server import (
        desktop_bridge,
        desktop_control,
        native_browser,
        task_context,
    )

    conv = "overhaul-verify-fail"
    task_context.clear_context(conv)

    class _FakeCtrl:
        pass

    class _FakeAuto:
        class UIAutomationInitializerInThread:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        @staticmethod
        def ControlFromHandle(_hwnd):
            return _FakeCtrl()

    monkeypatch.setitem(__import__("sys").modules, "uiautomation", _FakeAuto)
    monkeypatch.setattr(desktop_bridge, "maybe_forward", lambda *a, **kw: (False, None))
    monkeypatch.setattr(
        desktop_bridge, "session_environment", lambda: {"is_interactive_default": True}
    )
    monkeypatch.setattr(
        desktop_bridge,
        "verify_window",
        lambda _hwnd: {"title": "Choose an account - Google Chrome"},
    )
    monkeypatch.setattr(
        native_browser,
        "_ensure_browser",
        lambda *a, **kw: (999, "chrome", "Choose an account - Google Chrome"),
    )
    monkeypatch.setattr(
        native_browser,
        "_read_address_bar",
        lambda _w: "https://accounts.google.com/AccountChooser",
    )
    monkeypatch.setattr(
        native_browser,
        "_walk_document_items",
        lambda _w, max_items=150: [
            {
                "name": "Jockin Personal student.personal@gmail.com",
                "type": "ListItem",
                "parent_container": "List:Choose an account",
                "url": "",
                "x": 400,
                "y": 300,
                "left": 250,
                "top": 275,
                "w": 300,
                "h": 50,
                "visible": True,
                "enabled": True,
            },
            {
                "name": "Jockin College jockin2@karunya.edu",
                "type": "ListItem",
                "parent_container": "List:Choose an account",
                "url": "",
                "x": 400,
                "y": 360,
                "left": 250,
                "top": 335,
                "w": 300,
                "h": 50,
                "visible": True,
                "enabled": True,
            },
            {
                "name": "Jockin Work jockin3@company.com",
                "type": "ListItem",
                "parent_container": "List:Choose an account",
                "url": "",
                "x": 400,
                "y": 420,
                "left": 250,
                "top": 395,
                "w": 300,
                "h": 50,
                "visible": True,
                "enabled": True,
            },
        ],
    )
    monkeypatch.setattr(desktop_control, "focus", lambda _h: None)
    monkeypatch.setattr(desktop_control, "click_at", lambda _x, _y: None)
    monkeypatch.setattr(native_browser.time, "sleep", lambda _s: None)
    # Force fast deadline timeout so wait loop exits cleanly in test
    ticks = iter([0.0, 0.0, 5.0, 10.0])
    monkeypatch.setattr(native_browser.time, "monotonic", lambda: next(ticks, 10.0))

    try:
        res = native_browser.run(
            "native_pick_result",
            {"index": 3, "scope": "account", "conv_id": conv},
            "Open the third account",
        )
        assert "opened" not in res.lower()
        assert "failed" in res.lower() or "nothing changed" in res.lower()
        ar = task_context.get_context(conv)["last_action_result"]
        assert (
            ar is not None
            and ar["verified"] is False
            and ar["verification_status"] == "failed"
        )
    finally:
        task_context.clear_context(conv)


def test_phase15_click_it_classroom_tools_and_refusal_guard(monkeypatch) -> None:
    from ultron.server import (
        desktop_control,
        native_browser,
        task_context,
        ultron_brain,
    )

    # 1. Verify all 18 requested Section-2 tool names are actually registered & backed by real dispatch
    reg_names = {t["function"]["name"] for t in ultron_brain._tools()}
    required = {
        "open_app",
        "focus_window",
        "click_element",
        "click_coordinates",
        "type_text",
        "press_key",
        "scroll_page",
        "capture_screen",
        "inspect_screen",
        "find_element",
        "browser_navigate",
        "browser_click",
        "browser_type",
        "browser_search",
        "browser_back",
        "browser_forward",
        "browser_new_tab",
        "browser_close_tab",
    }
    assert required.issubset(reg_names)
    assert (
        "click" in ultron_brain._guard_prompt().lower()
        and "native_pick_result" in ultron_brain._guard_prompt()
    )
    assert (
        native_browser._normalize_url("Google Classroom")
        == "https://classroom.google.com"
    )

    # 2. desktop_control._find must never match pronoun "it" against "city"
    class _FakeEl:
        def __init__(self, name):
            self.name = name
            self.type = "Text"
            self.x = 100
            self.y = 100
            self.password = False

    monkeypatch.setattr(
        desktop_control,
        "_snapshot",
        lambda _w, fresh=False: [_FakeEl("This city is great")],
    )
    assert desktop_control._find(object(), "it") is None

    # 3. Classroom flow + "I want you to click it" pronoun resolution + refusal guard
    conv = "phase15-classroom-test"
    task_context.clear_context(conv)
    calls: list[tuple[str, dict]] = []

    def fake_run(_conv: str, name: str, args: dict, said: str = "") -> str:
        calls.append((name, dict(args)))
        return "Opened."

    monkeypatch.setattr(ultron_brain, "_run_tool", fake_run)
    try:
        # Both typed and voice paths route identical command through reply_events
        ev_cls = list(
            ultron_brain.reply_events(
                conv,
                [{"role": "user", "content": "Open Google Classroom."}],
                local_only=True,
            )
        )
        assert any(isinstance(e, str) and "Opened" in e for e in ev_cls)
        assert calls[-1] == ("native_open_site", {"url": "Google Classroom"})

        list(
            ultron_brain.reply_events(
                conv,
                [
                    {
                        "role": "user",
                        "content": "Click the Robotics and Programming class.",
                    }
                ],
                local_only=True,
            )
        )
        assert calls[-1] == (
            "native_pick_result",
            {"target": "Robotics and Programming", "scope": "course", "kind": "item"},
        )

        # Follow-up pronoun "I want you to click it" uses last_target ("Robotics and Programming"), never literal "it"
        list(
            ultron_brain.reply_events(
                conv,
                [{"role": "user", "content": "I want you to click it."}],
                local_only=True,
            )
        )
        assert calls[-1][0] == "native_pick_result"
        assert calls[-1][1].get("target") == "Robotics and Programming"

        list(
            ultron_brain.reply_events(
                conv,
                [{"role": "user", "content": "Open the Classwork tab."}],
                local_only=True,
            )
        )
        assert calls[-1] == (
            "native_pick_result",
            {"target": "Classwork", "kind": "item"},
        )

        # Capability refusal guard: mocked LLM returning "I cannot click links..." must be blocked
        def fake_chat_stream(_convo):
            if False:
                yield ""
            return {
                "content": "I cannot click links or perform actions on your screen directly. I can only guide you through the steps yourself."
            }

        monkeypatch.setattr(ultron_brain, "_chat_stream", fake_chat_stream)
        monkeypatch.setattr(ultron_brain, "_local_only", lambda _v=None: True)
        ev_ref = list(
            ultron_brain._reply_events_inner(
                conv,
                [
                    {
                        "role": "user",
                        "content": "Please click the assignment named Midterm Review",
                    }
                ],
                local_only=True,
            )
        )
        out_ref = "".join(e for e in ev_ref if isinstance(e, str))
        assert "cannot click links" not in out_ref.lower()
        assert "can only guide you" not in out_ref.lower()
    finally:
        task_context.clear_context(conv)


def test_phase16_navigation_tabs_classroom_and_web_refusal_guard(monkeypatch) -> None:
    from ultron.server import task_context, ultron_brain

    conv = "phase16-nav-test"
    task_context.clear_context(conv)
    calls: list[tuple[str, dict]] = []

    def fake_run(_conv: str, name: str, args: dict, said: str = "") -> str:
        calls.append((name, dict(args)))
        if name == "read_screen":
            ultron_brain._FINAL[_conv] = (
                "This assignment asks for a Python kinematic solver due Friday."
            )
            return "Answered the user directly."
        return f"OK:{name}"

    monkeypatch.setattr(ultron_brain, "_run_tool", fake_run)
    try:
        seq = [
            ("Hey Ultron, open Google.", ("native_open_site", {"url": "Google"})),
            (
                "Go to Google Classroom.",
                ("native_open_site", {"url": "Google Classroom"}),
            ),
            ("Open Gmail.", ("native_open_site", {"url": "Gmail"})),
            ("Navigate to YouTube.", ("native_open_site", {"url": "YouTube"})),
            (
                "Search Google for robotics.",
                ("native_browser_search", {"query": "robotics", "site": "google.com"}),
            ),
            (
                "Search YouTube for Python tutorials.",
                (
                    "native_browser_search",
                    {"query": "Python tutorials", "site": "youtube.com"},
                ),
            ),
            ("Go back.", ("native_browser_action", {"action": "back"})),
            ("Go forward.", ("native_browser_action", {"action": "forward"})),
            ("Open a new tab.", ("native_browser_tab", {"action": "new"})),
            ("Switch to the previous tab.", ("native_browser_tab", {"action": "prev"})),
            (
                "Change the account.",
                ("native_browser_action", {"action": "change_account"}),
            ),
            (
                "Go to Robotics and Programming class.",
                (
                    "native_pick_result",
                    {
                        "target": "Robotics and Programming",
                        "scope": "course",
                        "kind": "item",
                    },
                ),
            ),
            (
                "Open Classwork.",
                ("native_pick_result", {"target": "Classwork", "kind": "item"}),
            ),
            (
                "Open the first assignment.",
                (
                    "native_pick_result",
                    {"index": 1, "kind": "item", "scope": "assignment"},
                ),
            ),
        ]
        for phrase, expected in seq:
            list(
                ultron_brain.reply_events(
                    conv, [{"role": "user", "content": phrase}], local_only=True
                )
            )
            assert calls[-1] == expected, (phrase, calls[-1], expected)

        exp = list(
            ultron_brain.reply_events(
                conv,
                [{"role": "user", "content": "Explain this assignment."}],
                local_only=True,
            )
        )
        exp_txt = "".join(e for e in exp if isinstance(e, str))
        assert "kinematic solver" in exp_txt

        # Verify web-browsing refusal from LLM is blocked cleanly
        def fake_chat_stream(_convo):
            if False:
                yield ""
            return {
                "content": "I cannot access external websites or navigate to specific classes like Google Classroom. I can only use my built-in tools and do not have permission to browse the internet."
            }

        monkeypatch.setattr(ultron_brain, "_chat_stream", fake_chat_stream)
        monkeypatch.setattr(ultron_brain, "_local_only", lambda _v=None: True)
        ev_ref = list(
            ultron_brain._reply_events_inner(
                conv,
                [
                    {
                        "role": "user",
                        "content": "Please open the portal website and look at courses",
                    }
                ],
                local_only=True,
            )
        )
        out_ref = "".join(e for e in ev_ref if isinstance(e, str))
        assert "cannot access external websites" not in out_ref.lower()
        assert "permission to browse" not in out_ref.lower()
    finally:
        task_context.clear_context(conv)


def test_classroom_avatar_not_account_list_and_main_hyperlink_beats_collapsed_rail() -> (
    None
):
    from ultron.server import native_browser

    items = [
        {
            "name": "Google Account: Student User (student@karunya.edu.in)",
            "type": "Button",
            "x": 1851,
            "y": 149,
            "w": 40,
            "h": 40,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "25DC214-Robotics and Programming-2026-2-B3 Batch 3",
            "type": "MenuItem",
            "url": "",
            "x": 47,
            "y": 466,
            "w": 40,
            "h": 24,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "25DC214-Robotics and Programming-2026-2-B3 Batch 3",
            "type": "Hyperlink",
            "url": "https://classroom.google.com/c/ODk0MDEyOTkzMDc2",
            "x": 558,
            "y": 310,
            "w": 240,
            "h": 36,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Classwork",
            "type": "ListItem",
            "url": "",
            "x": 316,
            "y": 219,
            "w": 90,
            "h": 40,
            "visible": True,
            "enabled": True,
        },
    ]
    assert (
        native_browser.extract_account_list(
            items, url="https://classroom.google.com/u/2/h", title="Home - Classroom"
        )
        == []
    )
    picked = native_browser.match_named_target(
        items, "Robotics and Programming class", scope="course"
    )
    assert picked["status"] == "unique" and picked["target"] is not None
    assert picked["target"]["type"] == "Hyperlink" and picked["target"]["x"] == 558
    cw = native_browser.match_named_target(items, "Classwork")
    assert cw["status"] == "unique" and cw["target"]["name"] == "Classwork"
    assign_items = [
        {
            "name": "No due date 1",
            "type": "Button",
            "x": 400,
            "y": 300,
            "visible": True,
            "enabled": True,
        },
        {
            "name": "Week 3 Assignment: Kinematics",
            "type": "Hyperlink",
            "x": 450,
            "y": 380,
            "visible": True,
            "enabled": True,
        },
    ]
    a1 = native_browser.select_ordinal_from_container(
        assign_items,
        index=1,
        scope="assignment",
        url="https://classroom.google.com/w/1/t/all",
    )
    assert a1["status"] == "unique" and "Kinematics" in a1["target"]["name"]
