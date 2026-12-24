from __future__ import annotations

from ultron.server import native_browser, task_context, ultron_brain


def test_browser_commands_are_strictly_separated_and_clear_stale_search(monkeypatch):
    calls: list[tuple[str, dict]] = []

    def fake_run_tool(conv, name, args, said=""):
        calls.append((name, dict(args)))
        if name == "native_open_site":
            url = (
                native_browser._normalize_url(args["url"])
                or f"https://resolved.{args['url'].replace(' ', '').lower()}.edu/"
            )
            task_context.update_context(
                conv,
                current_url=url,
                current_site="google.com",
                current_query="",
                last_results=[],
            )
            return f"Opened {url} in Chrome."
        if name == "native_browser_search":
            q = args["query"]
            site = args.get("site", "google.com")
            task_context.update_context(
                conv,
                current_url=f"https://www.{site}/search?q={q}",
                current_site=site,
                current_query=q,
            )
            return f"Search results for '{q}' on {site} are open in Chrome."
        if name == "native_browser_action":
            return f"Done {args['action']}."
        return "ok"

    monkeypatch.setattr(ultron_brain, "_run_tool", fake_run_tool)
    conv = "test-browser-priority"

    # Seed stale Karunya University search context BEFORE opening Google
    task_context.update_context(
        conv,
        active_browser="chrome",
        current_site="google.com",
        current_url="https://www.google.com/search?q=Karunya+University",
        current_query="Karunya University",
        current_tab="Karunya University - Google Search",
        last_results=[{"name": "Karunya", "url": "https://www.karunya.edu/"}],
    )

    # 1. "Open Google." must open exact Google homepage, NEVER reuse Karunya query
    out1 = list(
        ultron_brain.reply_events(
            conv,
            [
                {"role": "user", "content": "Search for Karunya University"},
                {
                    "role": "assistant",
                    "content": "Search results for Karunya University open.",
                },
                {"role": "user", "content": "Open Google."},
            ],
            local_only=True,
        )
    )
    assert calls[-1][0] == "native_open_site"
    assert calls[-1][1]["url"].lower() == "google"
    assert "new_tab" not in calls[-1][1]
    assert "Karunya" not in "".join(x for x in out1 if isinstance(x, str))
    assert task_context.get_context(conv)["current_query"] == ""

    # 2. "Search Google for Karunya University." & "Search for Karunya University on Google."
    list(
        ultron_brain.reply_events(
            conv,
            [{"role": "user", "content": "Search Google for Karunya University."}],
            local_only=True,
        )
    )
    assert calls[-1] == (
        "native_browser_search",
        {"query": "Karunya University", "site": "google.com"},
    )

    list(
        ultron_brain.reply_events(
            conv,
            [{"role": "user", "content": "Search for Karunya University on Google."}],
            local_only=True,
        )
    )
    assert calls[-1] == (
        "native_browser_search",
        {"query": "Karunya University", "site": "google.com"},
    )

    # 3. "Open YouTube." must open YouTube homepage cleanly
    list(
        ultron_brain.reply_events(
            conv, [{"role": "user", "content": "Open YouTube."}], local_only=True
        )
    )
    assert calls[-1][0] == "native_open_site"
    assert calls[-1][1]["url"].lower() == "youtube"

    # Even right after YouTube, "Search for Python tutorials." searches Google, not YouTube
    list(
        ultron_brain.reply_events(
            conv,
            [{"role": "user", "content": "Search for Python tutorials."}],
            local_only=True,
        )
    )
    assert calls[-1] == (
        "native_browser_search",
        {"query": "Python tutorials", "site": "google.com"},
    )

    # Explicit in-site search targets current site
    list(
        ultron_brain.reply_events(
            conv,
            [{"role": "user", "content": "Search within this website for robotics."}],
            local_only=True,
        )
    )
    assert calls[-1] == (
        "native_browser_action",
        {"action": "type_search", "text": "robotics"},
    )

    # 4. "Open the Karunya University official website."
    list(
        ultron_brain.reply_events(
            conv,
            [
                {
                    "role": "user",
                    "content": "Open the Karunya University official website.",
                }
            ],
            local_only=True,
        )
    )
    assert calls[-1] == (
        "native_open_site",
        {"url": "Karunya University", "official_site": True},
    )

    # 5. "Go back."
    list(
        ultron_brain.reply_events(
            conv, [{"role": "user", "content": "Go back."}], local_only=True
        )
    )
    assert calls[-1] == ("native_browser_action", {"action": "back"})

    # 6. "Open Google in a new tab."
    list(
        ultron_brain.reply_events(
            conv,
            [{"role": "user", "content": "Open Google in a new tab."}],
            local_only=True,
        )
    )
    assert calls[-1][0] == "native_open_site"
    assert calls[-1][1]["url"].lower() == "google" and calls[-1][1]["new_tab"] is True


def test_navigate_address_bar_rejects_stale_search_url_when_opening_google_root(
    monkeypatch,
):
    # Simulate Chrome initially on Karunya search page, then navigating to google.com root on 2nd read
    class FakeBridge:
        @staticmethod
        def verify_window(hwnd):
            return {"exists": True, "same_console_session": True, "title": "Google"}

    monkeypatch.setattr(native_browser, "desktop_bridge", FakeBridge)

    urls = iter(
        [
            "https://www.google.com/search?q=Karunya+University",  # before_url read
            "https://www.google.com/search?q=Karunya+University",  # poll 0: still stale! MUST NOT break!
            "https://www.google.com/",  # poll 1: real google root loaded!
        ]
    )

    class FakeAuto:
        class UIAutomationInitializerInThread:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        @staticmethod
        def ControlFromHandle(hwnd):
            return object()

    import sys

    monkeypatch.setitem(sys.modules, "uiautomation", FakeAuto)
    monkeypatch.setattr(
        native_browser,
        "_read_address_bar",
        lambda _w: next(urls, "https://www.google.com/"),
    )

    from ultron.server import desktop_control

    keys_pressed: list[str] = []
    typed: list[str] = []
    monkeypatch.setattr(desktop_control, "focus", lambda h: True)
    monkeypatch.setattr(desktop_control, "press", lambda k: keys_pressed.append(k))
    monkeypatch.setattr(desktop_control, "type_text", lambda t: typed.append(t))

    live_url, title = native_browser._navigate_address_bar(
        1234, "https://www.google.com/"
    )
    assert live_url == "https://www.google.com/"
    assert "Karunya" not in live_url
    assert typed == ["https://www.google.com/"]
    assert "backspace" in keys_pressed  # clears prior search text / autocomplete
    assert "delete" in keys_pressed  # strips inline omnibox history suggestions


def test_official_site_resolver_picks_primary_edu_domain(monkeypatch):
    monkeypatch.setattr(
        ultron_brain,
        "web_search",
        lambda q: [
            {
                "title": "Karunya Institute - Wikipedia",
                "link": "https://en.wikipedia.org/wiki/Karunya",
            },
            {"title": "Karunya Official Site", "link": "https://www.karunya.edu/"},
            {
                "title": "Shiksha review",
                "link": "https://www.shiksha.com/university/karunya",
            },
        ],
    )
    resolved = native_browser._resolve_official_site_url("Karunya University")
    assert resolved == "https://www.karunya.edu/"
