import base64
from pathlib import Path

import pytest

from lofri.service import attachments
from lofri.service.project_detail import file_tree, summarise


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode("ascii")


def test_prepare_sanitizes_parent_and_drive_parts() -> None:
    decoded = attachments.prepare([("evil.txt", "../a/../../C:/evil.txt", _b64("hi"))])
    relative, data = decoded[0]
    assert relative.as_posix() == "a/evil.txt"
    assert data == b"hi"


def test_prepare_rejects_invalid_base64() -> None:
    with pytest.raises(attachments.AttachmentError):
        attachments.prepare([("bad.bin", "bad.bin", "***")])


def test_prepare_rejects_too_many_files(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(attachments, "MAX_FILES", 2)
    with pytest.raises(attachments.AttachmentError):
        attachments.prepare(
            [("a", "a", _b64("1")), ("b", "b", _b64("2")), ("c", "c", _b64("3"))]
        )


def test_prepare_rejects_oversize(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(attachments, "MAX_BYTES", 4)
    with pytest.raises(attachments.AttachmentError):
        attachments.prepare([("a", "a", _b64("12345"))])


def test_write_returns_workspace_relative_paths(tmp_path: Path) -> None:
    saved = attachments.save(
        tmp_path, [("note.txt", "sub/note.txt", _b64("hello"))]
    )
    assert saved == ["attachments/sub/note.txt"]
    assert (tmp_path / "attachments" / "sub" / "note.txt").read_text() == "hello"


def test_file_tree_ignores_noise_and_caps_limit(tmp_path: Path) -> None:
    (tmp_path / "top.txt").write_text("hello")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.js").write_text("x")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("print(1)")
    files, truncated = file_tree(tmp_path, depth=2, limit=200)
    names = [node["name"] for node in files]
    assert "node_modules" not in names
    assert "top.txt" in names
    assert "pkg" in names
    assert truncated is False

    limited, cut = file_tree(tmp_path, depth=2, limit=1)
    assert len(limited) == 1
    assert cut is True


def test_summarise_aggregates_statuses_and_cost() -> None:
    rows = [
        {"status": "COMPLETED", "attempt": 1, "used_tokens": 100, "used_usd": 0.5},
        {"status": "RUNNING", "attempt": 0, "used_tokens": 20, "used_usd": 0.1},
        {"status": "FAILED", "attempt": 2, "used_tokens": 0, "used_usd": 0.0},
    ]
    stats = summarise(rows)
    assert stats["threads"] == 3
    assert stats["rounds"] == 3 + 3
    assert stats["completed"] == 1
    assert stats["failed"] == 1
    assert stats["active"] == 1
    assert stats["tokens"] == 120
    assert stats["usd"] == 0.6
    assert stats["progress"] == round(1 / 3, 4)
