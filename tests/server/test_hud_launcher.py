from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import httpx

from ultron import ultron_desktop as ud


def test_is_hud_matches_redesigned_delta_title_and_prefers_ipv4() -> None:
    seen_urls: list[str] = []

    def fake_get(url: str, timeout: float = 1.5):
        seen_urls.append(url)
        return SimpleNamespace(
            text="<!DOCTYPE html><html><head><title>DELTA — Autonomous Desktop AI Assistant</title></head></html>"
        )

    with patch.object(ud.httpx, "get", side_effect=fake_get):
        assert ud._is_hud(5173) is True
        assert ud._hud_origin(5173) == "http://127.0.0.1:5173"
    assert seen_urls[0] == "http://127.0.0.1:5173/"


def test_is_hud_accepts_short_titles_and_rejects_unrelated_pages() -> None:
    for ok_html in (
        "<title>DELTA</title>",
        "<title>DELTA - Assistant</title>",
        "<title>Ultron</title>",
        "<title>DELTA — Autonomous Desktop AI Assistant</title>",
    ):
        with patch.object(ud.httpx, "get", return_value=SimpleNamespace(text=ok_html)):
            assert ud._is_hud(5173) is True, ok_html

    for bad_html in (
        "<title>Delta Air Lines</title>",
        "<title>My Vite App</title>",
        "<html><body>nothing</body></html>",
    ):
        with patch.object(ud.httpx, "get", return_value=SimpleNamespace(text=bad_html)):
            assert ud._is_hud(5173) is False, bad_html


def test_hud_origin_falls_back_to_localhost_if_ipv4_fails() -> None:
    def fake_get(url: str, timeout: float = 1.5):
        if "127.0.0.1" in url:
            raise httpx.ConnectError("refused")
        return SimpleNamespace(
            text="<title>DELTA — Autonomous Desktop AI Assistant</title>"
        )

    with patch.object(ud.httpx, "get", side_effect=fake_get):
        assert ud._hud_origin(5173) == "http://localhost:5173"


def test_matches_hud_window_ignores_chrome_tabs_and_tool_windows() -> None:
    # Standalone Edge app windows match
    assert ud._matches_hud_window(
        "msedge.exe",
        "Chrome_WidgetWin_1",
        "DELTA — Autonomous Desktop AI Assistant",
        0x100,
    )
    assert ud._matches_hud_window("msedge.exe", "Chrome_WidgetWin_1", "DELTA", 0x100)
    # Normal Chrome tab ("delta - Google Chrome") must NEVER be hijacked
    assert not ud._matches_hud_window(
        "chrome.exe", "Chrome_WidgetWin_1", "delta - Google Chrome", 0x100
    )
    # Floating orb / tool windows must be ignored
    assert not ud._matches_hud_window(
        "msedge.exe",
        "Chrome_WidgetWin_1",
        "DELTA — Autonomous Desktop AI Assistant",
        0x00000080,
    )
    # Unrelated Edge tabs must be ignored
    assert not ud._matches_hud_window(
        "msedge.exe", "Chrome_WidgetWin_1", "Delta Air Lines - Edge", 0x100
    )


def test_open_hud_activates_existing_window_without_spawning_duplicate() -> None:
    with (
        patch.object(ud, "_find_hud_window", return_value=12345),
        patch.object(ud, "_activate_window", return_value=(True, True)) as mock_act,
        patch.object(ud.subprocess, "Popen") as mock_popen,
    ):
        ud.open_hud(block=True)

    mock_act.assert_called_once_with(12345)
    mock_popen.assert_not_called()


def test_open_hud_spawns_edge_once_when_closed_and_activates_new_hwnd() -> None:
    seq = iter([0, 0, 54321])
    with (
        patch.object(ud, "_find_hud_window", side_effect=lambda: next(seq, 54321)),
        patch.object(
            ud, "_resolve_hud_url", return_value="http://127.0.0.1:5173/ultron"
        ),
        patch.object(ud, "_activate_window", return_value=(True, True)) as mock_act,
        patch.object(
            ud,
            "EDGE",
            ud.Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        ),
        patch.object(ud.subprocess, "Popen") as mock_popen,
    ):
        ud.open_hud(block=True)

    mock_popen.assert_called_once()
    args = mock_popen.call_args[0][0]
    assert "--app=http://127.0.0.1:5173/ultron" in args
    assert "--new-window" in args
    mock_act.assert_called_once_with(54321)
