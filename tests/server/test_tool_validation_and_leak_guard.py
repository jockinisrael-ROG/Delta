"""Regression tests for tool validation, search query grounding, blocked recovery, and zero internal leaks."""

from __future__ import annotations

import json

from ultron import ultron_desktop as ud
from ultron.server import task_context, ultron_brain, ultron_planner


def _run_reply_text(conv: str, prompt: str, *, local_only: bool = True) -> str:
    return "".join(
        item
        for item in ultron_brain.reply_events(
            conv,
            [{"role": "user", "content": prompt}],
            local_only=local_only,
        )
        if isinstance(item, str)
    ).strip()


def _assert_no_internal_leaks(text: str) -> None:
    forbidden = (
        "STOP repeating",
        "Choose a DIFFERENT tool",
        "BLOCKED:",
        "INCOMPLETE TASK:",
        "REPAIR & REGENERATE:",
        "Validation failed:",
        "native_pick_result(",
        "web_search(",
        "<tool_call>",
        "<external_data",
        "<ui_context",
        '{"query":',
    )
    low = text.lower()
    for token in forbidden:
        assert token.lower() not in low, f"Leaked internal text {token!r} in: {text!r}"


def test_open_google_and_youtube_never_trigger_search(monkeypatch):
    calls: list[tuple[str, dict]] = []
    conv = "reg-nav-only"
    task_context.clear_context(conv)
    # Seed stale search context from an earlier request to confirm clean reset.
    task_context.update_context(
        conv,
        current_query="latest provider information 2026 CMS",
        last_target="old result",
        pending_actions=["stale step"],
    )

    def fake_run(c: str, name: str, args: dict, said: str = "") -> str:
        calls.append((name, dict(args)))
        return f"Opened {args.get('url', '')}."

    monkeypatch.setattr(ultron_brain, "_run_tool", fake_run)

    r1 = _run_reply_text(conv, "Open Google.")
    r2 = _run_reply_text(conv, "Open YouTube.")

    assert [(n, {k: v.lower() for k, v in a.items()}) for n, a in calls] == [
        ("native_open_site", {"url": "google"}),
        ("native_open_site", {"url": "youtube"}),
    ]
    _assert_no_internal_leaks(r1)
    _assert_no_internal_leaks(r2)
    assert "cms" not in r1.lower() and "cms" not in r2.lower()


def test_search_latest_ai_news_is_grounded_and_blocks_random_queries(monkeypatch):
    executed: list[tuple[str, dict]] = []
    conv = "reg-ai-search"
    task_context.clear_context(conv)

    def fake_raw(c: str, name: str, args: dict, said: str = "") -> str:
        executed.append((name, dict(args)))
        return f"Searched for {args.get('query') or args.get('url_or_search')}"

    monkeypatch.setattr(ultron_brain, "_run_tool_raw", fake_raw)
    res_good = _run_reply_text(conv, "Search for the latest AI news.")
    assert executed
    assert any(
        "latest ai news" in str(a.get("query") or a.get("url_or_search") or "").lower()
        for _, a in executed
    )
    _assert_no_internal_leaks(res_good)

    # Now validate directly that hallucinated/unrelated queries like "latest provider information 2026 CMS" are rejected!
    obj = ultron_planner.classify_task_objective("Open my Downloads folder.")
    ok, internal_hint, user_msg = ultron_planner.validate_tool_call(
        "Open my Downloads folder.",
        obj,
        "web_search",
        {"query": "latest provider information 2026 CMS"},
    )
    assert ok is False
    assert internal_hint
    assert user_msg and "search" in user_msg.lower()

    # Also even on a real search request, completely ungrounded acronyms/topics must be rejected!
    obj_ai = ultron_planner.classify_task_objective("Search for the latest AI news.")
    ok2, _, _ = ultron_planner.validate_tool_call(
        "Search for the latest AI news.",
        obj_ai,
        "web_search",
        {"query": "latest provider information 2026 CMS"},
    )
    assert ok2 is False


def test_read_my_pdf_uses_only_pdf_tool_no_web_search(monkeypatch):
    calls: list[tuple[str, dict]] = []
    conv = "reg-read-pdf"
    task_context.clear_context(conv)

    def fake_raw(c: str, name: str, args: dict, said: str = "") -> str:
        calls.append((name, dict(args)))
        return '<external_data source="pdf notes.pdf">[Page 1] Kinematics equations.</external_data>'

    monkeypatch.setattr(ultron_brain, "_run_tool_raw", fake_raw)
    monkeypatch.setattr(
        ultron_brain,
        "_call_in_local_ctx",
        lambda _lo, _fn, *_a, **_kw: {
            "role": "assistant",
            "content": "The PDF covers kinematics equations on Page 1.",
        },
    )

    out = _run_reply_text(conv, "Read my PDF.")
    assert [n for n, _ in calls] == ["study_read_pdf"]
    assert "kinematics" in out.lower()
    _assert_no_internal_leaks(out)


def test_open_downloads_folder_uses_only_explorer_no_web_search(monkeypatch):
    calls: list[tuple[str, dict]] = []
    conv = "reg-downloads"
    task_context.clear_context(conv)

    monkeypatch.setattr(
        ultron_brain,
        "_run_tool_raw",
        lambda c, n, a, s="": (
            calls.append((n, dict(a))) or "Opened File Explorer (Downloads)."
        ),
    )

    out = _run_reply_text(conv, "Open my Downloads folder.")
    assert calls == [("open_app", {"name": "File Explorer", "path": "Downloads"})]
    assert "downloads" in out.lower()
    _assert_no_internal_leaks(out)


def test_google_classroom_latest_assignment_never_calls_web_search(monkeypatch):
    executed: list[tuple[str, dict]] = []
    conv = "reg-classroom"
    task_context.clear_context(conv)

    # Simulate local model erroneously attempting web_search first, then replanning to native_open_site
    turn = {"n": 0}

    def fake_stream(*_a, **_kw):
        turn["n"] += 1
        if turn["n"] == 1:
            if False:
                yield ""
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "web_search",
                            "arguments": json.dumps(
                                {"query": "latest provider information 2026 CMS"}
                            ),
                        },
                    }
                ],
            }
        if turn["n"] == 2:
            if False:
                yield ""
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c2",
                        "type": "function",
                        "function": {
                            "name": "native_open_site",
                            "arguments": json.dumps(
                                {"url": "https://classroom.google.com"}
                            ),
                        },
                    }
                ],
            }
        if False:
            yield ""
        return {
            "role": "assistant",
            "content": "Opened Google Classroom.",
            "tool_calls": None,
        }

    monkeypatch.setattr(ultron_brain, "_chat_stream", lambda *a, **kw: fake_stream())
    monkeypatch.setattr(
        ultron_brain,
        "_run_tool_raw",
        lambda c, n, a, s="": (
            executed.append((n, dict(a))) or "Opened classroom.google.com."
        ),
    )
    monkeypatch.setattr(ultron_planner, "incomplete_plan_nudge", lambda *a, **kw: None)

    out = _run_reply_text(conv, "Find the latest assignment in Google Classroom.")
    # web_search must never reach _run_tool_raw; native_open_site ran (plus optional auto-observe read).
    names = [n for n, _ in executed]
    assert "web_search" not in names
    assert "native_open_site" in names
    _assert_no_internal_leaks(out)


def test_blocked_search_and_unavailable_tool_never_leak_internal_instructions(
    monkeypatch,
):
    conv = "reg-blocked-search"
    task_context.clear_context(conv)

    # Case 1: Model repeatedly tries blocked web_search with fabricated query until stopped.
    def fake_blocked_stream(*_a, **_kw):
        if False:
            yield ""
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "cb",
                    "type": "function",
                    "function": {
                        "name": "web_search",
                        "arguments": json.dumps(
                            {"query": "latest provider information 2026 CMS"}
                        ),
                    },
                }
            ],
        }

    monkeypatch.setattr(
        ultron_brain, "_chat_stream", lambda *a, **kw: fake_blocked_stream()
    )

    events_blocked = list(
        ultron_brain.reply_events(
            conv,
            [{"role": "user", "content": "Check my schedule"}],
            local_only=True,
        )
    )
    user_text_blocked = "".join(e for e in events_blocked if isinstance(e, str)).strip()
    assert user_text_blocked
    _assert_no_internal_leaks(user_text_blocked)
    assert "cms" not in user_text_blocked.lower()

    # Case 2: Unavailable/unknown tool returns clean natural-language explanation without tool internals.
    turn_u = {"n": 0}

    def fake_unknown_stream(*_a, **_kw):
        turn_u["n"] += 1
        if turn_u["n"] == 1:
            if False:
                yield ""
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "cu",
                        "type": "function",
                        "function": {
                            "name": "nonexistent_tool",
                            "arguments": '{"foo": "bar"}',
                        },
                    }
                ],
            }
        if False:
            yield ""
        # Even if model parrots internal phrasing, output sanitizer must strip it cleanly.
        return {
            "role": "assistant",
            "content": 'STOP repeating nonexistent_tool — {"query": "bad"} I could not run that action.',
            "tool_calls": None,
        }

    monkeypatch.setattr(
        ultron_brain, "_chat_stream", lambda *a, **kw: fake_unknown_stream()
    )
    out_unavail = _run_reply_text("reg-unavail", "Run quantum flux check")
    _assert_no_internal_leaks(out_unavail)
    assert "nonexistent_tool" not in out_unavail
    assert '{"foo"' not in out_unavail
    assert (
        ud._persona(
            "STOP repeating web_search — it is BLOCKED on this page. Choose a DIFFERENT tool right now."
        )
        == ""
    )
