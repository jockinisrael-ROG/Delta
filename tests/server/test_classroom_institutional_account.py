"""Regression tests for institutional Karunya Google Classroom account selection & verification."""

from __future__ import annotations

import importlib.util
import json

import pytest

from ultron.server import native_browser, task_context, ultron_brain


def _build_chrome_fixture(tmp_path, *, include_karunya: bool = True):
    ud = tmp_path / "ChromeUserData"
    ud.mkdir(parents=True)
    local_state = {
        "profile": {
            "info_cache": {
                "Default": {
                    "name": "jockin",
                    "user_name": "personal@gmail.com",
                    "gaia_name": "Student User",
                    "hosted_domain": "NO_HOSTED_DOMAIN",
                    "active_time": 2000.0,
                },
                "Profile 4": {
                    "name": "karunya.edu.in",
                    "user_name": "otherstudent@karunya.edu.in",
                    "gaia_name": "OTHER STUDENT",
                    "hosted_domain": "karunya.edu.in",
                    "active_time": 1000.0,
                },
            }
        }
    }
    (ud / "Local State").write_text(json.dumps(local_state), encoding="utf-8")

    (ud / "Default").mkdir()
    default_accounts = [{"email": "personal@gmail.com", "full_name": "Student User"}]
    if include_karunya:
        default_accounts.append(
            {
                "email": "student@karunya.edu.in",
                "full_name": "Student User",
                "hosted_domain": "karunya.edu.in",
            }
        )
    (ud / "Default" / "Preferences").write_text(
        json.dumps({"account_info": default_accounts}), encoding="utf-8"
    )

    (ud / "Profile 4").mkdir()
    (ud / "Profile 4" / "Preferences").write_text(
        json.dumps(
            {
                "account_info": [
                    {
                        "email": "otherstudent@karunya.edu.in",
                        "full_name": "OTHER STUDENT",
                        "hosted_domain": "karunya.edu.in",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    return ud


def test_inspect_chrome_profiles_picks_owners_karunya_account_and_persists_safely(
    tmp_path, monkeypatch
):
    ud = _build_chrome_fixture(tmp_path, include_karunya=True)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setattr(native_browser, "chrome_user_data_dir", lambda: ud)
    monkeypatch.setattr(native_browser, "get_config_dir", lambda: cfg)

    res = native_browser.resolve_classroom_account()
    assert res["signed_in"] is True
    assert res["preferred_email"] == "student@karunya.edu.in"
    assert res["preferred_profile"] == "Default"

    saved_file = cfg / "classroom-account.json"
    assert saved_file.exists()
    raw = saved_file.read_text(encoding="utf-8").lower()
    assert "student@karunya.edu.in" in raw
    for forbidden in ("password", "token", "secret", "cookie", "refresh"):
        assert forbidden not in raw


@pytest.mark.skipif(
    importlib.util.find_spec("uiautomation") is None,
    reason="requires optional packages: uiautomation",
)
def test_open_gcr_from_personal_account_switches_to_karunya_and_verifies_courses(
    tmp_path, monkeypatch
):
    ud = _build_chrome_fixture(tmp_path, include_karunya=True)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setattr(native_browser, "chrome_user_data_dir", lambda: ud)
    monkeypatch.setattr(native_browser, "get_config_dir", lambda: cfg)

    monkeypatch.setattr(
        native_browser.desktop_bridge, "maybe_forward", lambda *a, **kw: (False, None)
    )
    monkeypatch.setattr(
        native_browser.desktop_bridge,
        "session_environment",
        lambda: {
            "is_interactive_default": True,
            "window_station": "WinSta0",
            "desktop_name": "Default",
        },
    )
    monkeypatch.setattr(
        native_browser.desktop_bridge,
        "verify_window",
        lambda _h: {
            "exists": True,
            "same_console_session": True,
            "title": "Home - Classroom",
        },
    )
    from ultron.server import desktop_control

    monkeypatch.setattr(
        native_browser, "_ensure_browser", lambda *a: (1234, "chrome", "Google Chrome")
    )
    monkeypatch.setattr(desktop_control, "focus", lambda _h: None)
    monkeypatch.setattr(desktop_control, "click_at", lambda *_a: None)
    monkeypatch.setattr(desktop_control, "press", lambda *_a: None)
    monkeypatch.setattr(native_browser.time, "sleep", lambda _s: None)

    nav_history: list[str] = []
    # 1st nav lands erroneously on personal account Classroom; 2nd nav switches via AccountChooser; 3rd verifies Karunya courses!
    step = {"n": 0}

    def fake_nav(_hwnd: int, target_url: str):
        nav_history.append(target_url)
        step["n"] += 1
        if step["n"] == 1:
            return "https://classroom.google.com/u/0/h", "Home - Classroom"
        if "AccountChooser" in target_url:
            step["switched"] = True
            return "https://classroom.google.com/u/1/h", "Home - Classroom"
        return "https://classroom.google.com/u/1/h", "Home - Classroom"

    def fake_docs(_wctrl, **_kw):
        if not step.get("switched"):
            return [
                {
                    "name": "Google Account: Student User (personal@gmail.com)",
                    "type": "Button",
                    "x": 1850,
                    "y": 110,
                    "visible": True,
                    "enabled": True,
                },
            ]
        return [
            {
                "name": "Google Account: Student User (student@karunya.edu.in)",
                "type": "Button",
                "x": 1850,
                "y": 110,
                "visible": True,
                "enabled": True,
            },
            {
                "name": "Robotics and Programming",
                "type": "Hyperlink",
                "x": 420,
                "y": 320,
                "visible": True,
                "enabled": True,
            },
            {
                "name": "Artificial Intelligence Lab",
                "type": "Hyperlink",
                "x": 760,
                "y": 320,
                "visible": True,
                "enabled": True,
            },
        ]

    import uiautomation as auto

    monkeypatch.setattr(native_browser, "_navigate_address_bar", fake_nav)
    monkeypatch.setattr(
        native_browser,
        "_read_address_bar",
        lambda _w: (
            "https://classroom.google.com/u/1/h"
            if step.get("switched")
            else "https://classroom.google.com/u/0/h"
        ),
    )
    monkeypatch.setattr(native_browser, "_walk_document_items", fake_docs)
    monkeypatch.setattr(native_browser, "_walk_visible_text", lambda *_a, **_kw: "")
    monkeypatch.setattr(auto, "ControlFromHandle", lambda _h: object())

    conv = "test-gcr-switch"
    task_context.clear_context(conv)
    out = native_browser.run(
        "native_open_site", {"url": "gcr", "conv_id": conv}, "Open GCR"
    )

    assert any(
        "AccountChooser" in u and "student%40karunya.edu.in" in u for u in nav_history
    )
    assert "student@karunya.edu.in" in out
    assert "2 classes visible" in out
    ctx = task_context.get_context(conv)
    assert ctx["account_verified"] is True
    assert ctx["active_account"] == "student@karunya.edu.in"
    assert [c["name"] for c in ctx["list_items"]] == [
        "Robotics and Programming",
        "Artificial Intelligence Lab",
    ]

    # Reopening Classroom preserves Karunya preference cleanly without re-prompting.
    out2 = native_browser.run(
        "native_open_site",
        {"url": "classroom.google.com", "conv_id": conv},
        "Open Google Classroom",
    )
    assert "student@karunya.edu.in" in out2
    assert nav_history[-1].endswith("authuser=student%40karunya.edu.in")


def test_all_classroom_phrases_route_to_karunya_classroom(monkeypatch):
    seen_calls: list[tuple[str, dict]] = []

    def fake_run(c: str, name: str, args: dict, said: str = "") -> str:
        seen_calls.append((name, dict(args)))
        return "Opened Google Classroom under your Karunya account (student@karunya.edu.in)."

    monkeypatch.setattr(ultron_brain, "_run_tool", fake_run)
    for phrase in (
        "Open Google Classroom.",
        "Open GCR.",
        "Check my assignments.",
        "Open my classes.",
        "Check my college coursework.",
    ):
        res = "".join(
            it
            for it in ultron_brain.reply_events(
                "cls-phrases", [{"role": "user", "content": phrase}], local_only=True
            )
            if isinstance(it, str)
        )
        assert "karunya" in res.lower(), phrase
    assert len(seen_calls) == 5
    assert all(n == "native_open_site" for n, _ in seen_calls)


@pytest.mark.skipif(
    importlib.util.find_spec("uiautomation") is None,
    reason="requires optional packages: uiautomation",
)
def test_signed_out_karunya_account_refuses_personal_fallback_and_resumes(
    tmp_path, monkeypatch
):
    # Only personal@gmail.com is signed in in Default (karunya account signed out + no saved classmate fallback).
    ud = _build_chrome_fixture(tmp_path, include_karunya=False)
    # Remove classmate Profile 4 too so Karunya account is truly signed out
    ls_path = ud / "Local State"
    ls_data = json.loads(ls_path.read_text(encoding="utf-8"))
    ls_data["profile"]["info_cache"].pop("Profile 4", None)
    ls_path.write_text(json.dumps(ls_data), encoding="utf-8")

    cfg = tmp_path / "cfg"
    cfg.mkdir()
    # Save owner's previously preferred institutional email to simulate signed-out session
    (cfg / "classroom-account.json").write_text(
        json.dumps(
            {
                "preferred_email": "student@karunya.edu.in",
                "preferred_profile": "Default",
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(native_browser, "chrome_user_data_dir", lambda: ud)
    monkeypatch.setattr(native_browser, "get_config_dir", lambda: cfg)
    monkeypatch.setattr(
        native_browser.desktop_bridge, "maybe_forward", lambda *a, **kw: (False, None)
    )
    monkeypatch.setattr(
        native_browser.desktop_bridge,
        "session_environment",
        lambda: {
            "is_interactive_default": True,
            "window_station": "WinSta0",
            "desktop_name": "Default",
        },
    )
    monkeypatch.setattr(
        native_browser, "_ensure_browser", lambda *a: (1234, "chrome", "Google Chrome")
    )

    nav_called = {"n": 0}
    monkeypatch.setattr(
        native_browser,
        "_navigate_address_bar",
        lambda *_a: nav_called.__setitem__("n", nav_called["n"] + 1) or ("", ""),
    )

    conv = "test-gcr-signedout"
    task_context.clear_context(conv)
    out = native_browser.run(
        "native_open_site",
        {"url": "classroom.google.com", "conv_id": conv},
        "Open Google Classroom",
    )
    assert "not signed in" in out.lower()
    assert "personal gmail" in out.lower()
    assert nav_called["n"] == 0
    ctx = task_context.get_context(conv)
    assert ctx["auth_required"] is True
    assert ctx["account_verified"] is False

    # User manually signs in to Karunya account in Chrome, then says "Continue".
    ud2 = _build_chrome_fixture(tmp_path / "relogin", include_karunya=True)
    monkeypatch.setattr(native_browser, "chrome_user_data_dir", lambda: ud2)
    import uiautomation as auto

    monkeypatch.setattr(
        native_browser,
        "_navigate_address_bar",
        lambda _h, _u: ("https://classroom.google.com/u/1/h", "Home - Classroom"),
    )
    monkeypatch.setattr(
        native_browser,
        "_read_address_bar",
        lambda _w: "https://classroom.google.com/u/1/h",
    )
    monkeypatch.setattr(
        native_browser,
        "_walk_document_items",
        lambda _w, **_k: [
            {
                "name": "Google Account: Student User (student@karunya.edu.in)",
                "type": "Button",
                "x": 1850,
                "y": 110,
                "visible": True,
                "enabled": True,
            },
            {
                "name": "Robotics and Programming",
                "type": "Hyperlink",
                "x": 420,
                "y": 320,
                "visible": True,
                "enabled": True,
            },
        ],
    )
    from ultron.server import desktop_control

    monkeypatch.setattr(native_browser, "_walk_visible_text", lambda *_a, **_kw: "")
    monkeypatch.setattr(auto, "ControlFromHandle", lambda _h: object())
    monkeypatch.setattr(desktop_control, "focus", lambda _h: None)
    monkeypatch.setattr(native_browser.time, "sleep", lambda _s: None)

    resumed = "".join(
        it
        for it in ultron_brain.reply_events(
            conv, [{"role": "user", "content": "Continue"}], local_only=True
        )
        if isinstance(it, str)
    )
    assert "student@karunya.edu.in" in resumed
    assert "1 classes visible" in resumed
    assert task_context.get_context(conv)["auth_required"] is False
    assert task_context.get_context(conv)["account_verified"] is True
