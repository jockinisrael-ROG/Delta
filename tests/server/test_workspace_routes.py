from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron.server import ultron_brain


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    return TestClient(app)


def test_workspace_files_lists_allowed_folder_and_filters(
    tmp_path: Path, monkeypatch
) -> None:
    dl = tmp_path / "Downloads"
    dl.mkdir()
    (dl / "notes.pdf").write_bytes(b"%PDF-1.4 test")
    (dl / "photo.png").write_bytes(b"png")
    (dl / "sub").mkdir()
    (dl / ".hidden").write_bytes(b"secret")

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(ultron_brain, "_check", lambda *a, **kw: None)

    client = _make_client()
    resp = client.get("/v1/ultron/workspace/files?folder=Downloads")
    assert resp.status_code == 200
    data = resp.json()
    assert data["folder"] == "Downloads"
    names = [f["name"] for f in data["files"]]
    assert "sub" in names and "notes.pdf" in names and "photo.png" in names
    assert ".hidden" not in names
    assert data["files"][0]["is_dir"] is True  # dirs sort first

    # Query filter
    q_resp = client.get("/v1/ultron/workspace/files?folder=Downloads&query=notes")
    assert q_resp.status_code == 200
    assert [f["name"] for f in q_resp.json()["files"]] == ["notes.pdf"]

    # Disallowed folder falls back to Downloads safely
    bad_folder = client.get("/v1/ultron/workspace/files?folder=../../etc")
    assert bad_folder.status_code == 200
    assert bad_folder.json()["folder"] == "Downloads"


def test_workspace_documents_filters_by_extension(tmp_path: Path, monkeypatch) -> None:
    docs = tmp_path / "Documents"
    docs.mkdir()
    dl = tmp_path / "Downloads"
    dl.mkdir()
    (docs / "report.docx").write_bytes(b"docx")
    (docs / "~$temp.docx").write_bytes(b"lock")
    (dl / "slides.pptx").write_bytes(b"pptx")
    (dl / "archive.zip").write_bytes(b"zip")

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(ultron_brain, "_check", lambda *a, **kw: None)

    client = _make_client()
    all_docs = client.get("/v1/ultron/workspace/documents")
    assert all_docs.status_code == 200
    names = [d["name"] for d in all_docs.json()["documents"]]
    assert set(names) == {"report.docx", "slides.pptx"}

    pptx = client.get("/v1/ultron/workspace/documents?ext=pptx")
    assert pptx.status_code == 200
    assert [d["name"] for d in pptx.json()["documents"]] == ["slides.pptx"]


def test_workspace_open_blocks_traversal_and_opens_valid_file(
    tmp_path: Path, monkeypatch
) -> None:
    dl = tmp_path / "Downloads"
    dl.mkdir()
    target = dl / "hello.txt"
    target.write_text("hi", encoding="utf-8")

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(ultron_brain, "_check", lambda *a, **kw: None)

    client = _make_client()
    for bad in (
        {"name": "../secret.txt", "folder": "Downloads"},
        {"name": "a/b.txt", "folder": "Downloads"},
        {"name": "a\\b.txt", "folder": "Downloads"},
        {"name": "hello.txt", "folder": "System32"},
    ):
        assert client.post("/v1/ultron/workspace/open", json=bad).status_code == 400

    assert (
        client.post(
            "/v1/ultron/workspace/open",
            json={"name": "missing.txt", "folder": "Downloads"},
        ).status_code
        == 404
    )

    with patch("os.name", "nt"), patch("os.startfile", create=True) as mock_start:
        ok = client.post(
            "/v1/ultron/workspace/open",
            json={"name": "hello.txt", "folder": "Downloads"},
        )
        assert ok.status_code == 200
        assert ok.json()["ok"] is True
        mock_start.assert_called_once()


def test_browser_state_exposes_non_secret_institutional_metadata(monkeypatch) -> None:
    monkeypatch.setattr(ultron_brain, "_check", lambda *a, **kw: None)

    fake_ctx = {
        "active_browser": "chrome",
        "current_tab": "Classes",
        "current_url": "https://classroom.google.com/u/1/",
        "account_verified": True,
        "auth_required": False,
        "selected_container": "course_list",
        "list_items": [
            {
                "index": 1,
                "name": "Robotics and Programming",
                "url": "https://classroom.google.com/u/1/c/1",
            }
        ],
    }
    fake_pref = {
        "preferred_email": "student@karunya.edu.in",
        "preferred_profile": "Profile 1",
        "institution": "Karunya University",
    }

    with (
        patch("ultron.server.task_context.get_context", return_value=fake_ctx),
        patch(
            "ultron.server.native_browser.get_preferred_classroom_account",
            return_value=fake_pref,
        ),
    ):
        resp = _make_client().get("/v1/ultron/browser/state")

    assert resp.status_code == 200
    body = resp.json()
    assert body["active_browser"] == "chrome"
    assert body["preferred_account"] == "student@karunya.edu.in"
    assert body["institution"] == "Karunya University"
    assert body["account_verified"] is True
    assert len(body["list_items"]) == 1
