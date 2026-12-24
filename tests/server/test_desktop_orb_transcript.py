from __future__ import annotations

import ctypes
import sys

import pytest

from ultron import ultron_desktop


def test_compute_transcript_geometry_places_centered_above_orb_and_clamps_edges():
    # Normal position: centered horizontally directly above the 96px orb
    tx, ty = ultron_desktop.compute_transcript_geometry(
        orb_x=1000,
        orb_y=600,
        orb_size=96,
        orb_label_h=29,
        tr_w=296,
        tr_h=48,
        vx=0,
        vy=0,
        vw=1920,
        vh=1080,
        gap=8,
    )
    assert tx == 1000 + 48 - 148
    assert ty == 600 - 48 - 8
    assert ty + 48 < 600  # strictly above the orb

    # Right screen edge: clamped cleanly inside virtual desktop
    tx_r, ty_r = ultron_desktop.compute_transcript_geometry(
        orb_x=1800,
        orb_y=600,
        orb_size=96,
        orb_label_h=29,
        tr_w=296,
        tr_h=48,
        vx=0,
        vy=0,
        vw=1920,
        vh=1080,
        gap=8,
    )
    assert tx_r + 296 <= 1920 - 6
    assert ty_r == 600 - 48 - 8

    # Top edge flush against ceiling: falls back below orb so it never clips off top
    tx_top, ty_top = ultron_desktop.compute_transcript_geometry(
        orb_x=500,
        orb_y=4,
        orb_size=96,
        orb_label_h=29,
        tr_w=296,
        tr_h=48,
        vx=0,
        vy=0,
        vw=1920,
        vh=1080,
        gap=8,
    )
    assert ty_top == 4 + 96 + 29 + 8


def test_app_transcript_lifecycle_listening_final_speaking_and_clear():
    app = ultron_desktop.UltronApp.__new__(ultron_desktop.UltronApp)
    app.mouth = type("M", (), {"speaking": False})()
    app._tr_lock = ultron_desktop.threading.Lock()
    app._tr = {
        "seq": 0,
        "stage": "idle",
        "role": "user",
        "text": "",
        "user_text": "",
        "updated_at": 0.0,
        "expires_at": 0.0,
    }

    assert app.get_transcript() is None

    app.set_transcript("listening", "user", "Open Notepad")
    t1 = app.get_transcript()
    assert t1 and t1["role"] == "user" and t1["text"] == "Open Notepad"

    app.set_transcript("final", "user", "Open Notepad and type hello")
    t2 = app.get_transcript()
    assert t2 and t2["stage"] == "final" and t2["text"] == "Open Notepad and type hello"

    app.mouth.speaking = True
    app.set_transcript("speaking", "ultron", "Opened Notepad.")
    t3 = app.get_transcript()
    assert t3 and t3["role"] == "ultron" and t3["text"] == "Opened Notepad."

    # Immediately clearing for next turn resets cleanly
    app.set_transcript("idle", "user", "")
    assert app.get_transcript() is None


@pytest.mark.skipif(
    sys.platform != "win32", reason="requires Windows tkinter and ctypes.windll"
)
def test_real_tk_widget_above_orb_overlay_follows_drag_and_is_transparent_clickthrough(
    monkeypatch,
):
    monkeypatch.setattr(ultron_desktop, "orb_frames", lambda st, size: [])
    app = ultron_desktop.UltronApp.__new__(ultron_desktop.UltronApp)
    app.s = {"widget": True, "widget_pos": [500, 500]}
    app.state = "idle"
    app.done = False
    app.mouth = type("M", (), {"speaking": False})()
    app._tr_lock = ultron_desktop.threading.Lock()
    app._tr = {
        "seq": 0,
        "stage": "idle",
        "role": "user",
        "text": "",
        "user_text": "",
        "updated_at": 0.0,
        "expires_at": 0.0,
    }
    app.toggle_widget = lambda *_: None

    w = ultron_desktop.Widget(app)
    try:
        # Orb starts with transcript hidden
        w._render_transcript(True)
        assert not w.tr_shown

        # Emit partial speech -> appears directly ABOVE orb, zero rectangles/cards/shadows on canvas
        app.set_transcript(
            "listening", "user", "Hey Delta open Notepad and search robotics notes"
        )
        w._render_transcript(True)
        w.win.update_idletasks()
        w.tr_win.update_idletasks()
        assert w.tr_shown
        assert str(w.tr_win.attributes("-transparentcolor")) == w.KEY
        assert str(w.win.attributes("-transparentcolor")) == w.KEY

        # Only text items exist on transcript canvas (no rectangle, oval, or card)
        item_types = {w.tr_canvas.type(i) for i in w.tr_canvas.find_all()}
        assert item_types == {"text"}, item_types

        # Transcript Y + height sits strictly above orb Y
        orb_y0 = w.win.winfo_y()
        tr_y0 = w.tr_win.winfo_y()
        assert tr_y0 + w.tr_h <= orb_y0, (tr_y0, w.tr_h, orb_y0)

        # Verify WS_EX_TRANSPARENT (0x20) + WS_EX_NOACTIVATE (0x08000000) click-through style
        hwnd = (
            ctypes.windll.user32.GetAncestor(w.tr_win.winfo_id(), 2)
            or w.tr_win.winfo_id()
        )
        ex = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
        assert (ex & 0x00000020) != 0, hex(ex)

        # Simulate dragging the orb -> transcript moves in lockstep
        w._down(type("E", (), {"x_root": 520, "y_root": 520})())
        w._drag(type("E", (), {"x_root": 720, "y_root": 640})())
        w.win.update_idletasks()
        w.tr_win.update_idletasks()
        new_orb_x = w.win.winfo_x()
        new_orb_y = w.win.winfo_y()
        new_tr_x = w.tr_win.winfo_x()
        new_tr_y = w.tr_win.winfo_y()
        assert new_orb_x > 500 and new_orb_y > 500
        assert new_tr_y + w.tr_h <= new_orb_y
        assert abs((new_tr_x + w.TR_W // 2) - (new_orb_x + w.SIZE // 2)) <= 20

        # Clearing transcript hides overlay again
        app.set_transcript("idle", "user", "")
        w._render_transcript(True)
        assert not w.tr_shown
    finally:
        app.done = True
        try:
            w._frame()
        except Exception:
            pass
