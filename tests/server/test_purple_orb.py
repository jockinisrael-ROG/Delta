from __future__ import annotations

import importlib.util

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron import ultron_desktop
from ultron.server import sentinel_mode, ultron_brain


def test_sentinel_mode_always_locks_to_purple_orb(tmp_path, monkeypatch):
    look_file = tmp_path / "ultron-look.json"
    look_file.write_text('{"look": "humanoid"}', encoding="utf-8")
    monkeypatch.setattr(sentinel_mode, "_FILE", look_file)

    assert sentinel_mode.look() == "orb"
    assert sentinel_mode.presence()["look"] == "orb"

    sentinel_mode.set_look("humanoid")
    assert sentinel_mode.look() == "orb"
    assert "humanoid" not in look_file.read_text(encoding="utf-8")

    msg = sentinel_mode.run("sentinel_mode", {"on": True}, "change to humanoid")
    assert "purple" in msg.lower() and "orb" in msg.lower()
    assert sentinel_mode.look() == "orb"

    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    client = TestClient(app, base_url="http://127.0.0.1")
    res = client.post("/v1/ultron/sentinel?on=true")
    assert res.status_code == 200
    assert res.json()["look"] == "orb"


@pytest.mark.skipif(
    importlib.util.find_spec("PIL") is None, reason="requires optional packages: PIL"
)
def test_desktop_orb_frames_and_tray_colors_are_purple():
    for st in ("idle", "hearing", "thinking", "speaking", "error"):
        frames = ultron_desktop.orb_frames(st, 96)
        assert frames
        arr = np.array(frames[0], dtype=np.float32)
        mask = arr[..., 3] > 30
        assert np.any(mask)
        mean_r = float(arr[mask, 0].mean())
        mean_g = float(arr[mask, 1].mean())
        mean_b = float(arr[mask, 2].mean())
        # Purple channel signature: strong blue + moderate red, low green
        assert mean_b > mean_r > mean_g, (st, mean_r, mean_g, mean_b)

    for st in ("idle", "follow", "hearing", "thinking", "speaking"):
        r, g, b = ultron_desktop.UltronApp.COLORS[st]
        assert b > r > g, (st, r, g, b)


@pytest.mark.skipif(
    importlib.util.find_spec("PIL") is None, reason="requires optional packages: PIL"
)
def test_desktop_orb_clean_circular_silhouette_and_zero_stray_border_pixels():
    for st in ("idle", "hearing", "thinking", "speaking", "error"):
        frames = ultron_desktop.orb_frames(st, 128)
        arr = np.array(frames[0], dtype=np.float32)
        h, w, _ = arr.shape
        yy, xx = np.mgrid[0:h, 0:w]
        rr = np.hypot(xx - (w - 1) * 0.5, yy - (h - 1) * 0.5) / (w * 0.5)
        # Outer rim well away from sphere (~96%+ of half-width): must be completely transparent
        outer = rr >= 0.96
        assert float(arr[outer, 3].max()) == 0.0, (
            f"{st}: stray pixel outside orb boundary"
        )
        # Translucent outer halo (0 < alpha < 120) must be bright violet glow, NOT a black outline ring
        halo = (arr[..., 3] > 8) & (arr[..., 3] < 120)
        assert np.any(halo)
        assert float(arr[halo, 2].mean()) > 120.0


def test_desktop_widget_uses_per_pixel_ulw_alpha_and_clean_delta_label():
    import subprocess
    import sys

    code = (
        "import numpy as np\n"
        "from ultron import ultron_desktop\n"
        "app = ultron_desktop.UltronApp.__new__(ultron_desktop.UltronApp)\n"
        "app.s = {'widget': True, 'widget_pos': [300, 300]}\n"
        "app.state = 'idle'\n"
        "app.done = False\n"
        "app.mouth = type('M', (), {'speaking': False})()\n"
        "app._tr_lock = ultron_desktop.threading.Lock()\n"
        "app._tr = {'seq': 0, 'stage': 'idle', 'role': 'user', 'text': '', 'user_text': '', 'updated_at': 0.0, 'expires_at': 0.0}\n"
        "app.toggle_widget = lambda *_: None\n"
        "w = ultron_desktop.Widget(app)\n"
        "try:\n"
        "    w.win.update_idletasks()\n"
        "    frame = ultron_desktop.orb_frames('idle', w.SIZE)[0]\n"
        "    w._present_orb_frame(frame, 0.96)\n"
        "    assert w._ulw_active is True\n"
        "    lbl = np.array(w._label_img, dtype=np.float32)\n"
        "    assert lbl.shape == (w.LABEL_H, w.SIZE, 4)\n"
        "    assert float(lbl[0, :, 3].max()) < 40.0\n"
        "    vis = lbl[..., 3] > 128\n"
        "    assert np.any(vis)\n"
        "    assert float(lbl[vis, 2].mean()) > float(lbl[vis, 0].mean()) > float(lbl[vis, 1].mean())\n"
        "finally:\n"
        "    app.done = True\n"
        "    w._frame()\n"
    )
    res = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=20
    )
    assert res.returncode == 0, res.stderr or res.stdout
