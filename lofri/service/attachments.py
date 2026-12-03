"""Persist simple-mode attachments inside a thread workspace, never outside it."""

from __future__ import annotations

import base64
import binascii
from pathlib import Path

MAX_FILES = 40
MAX_BYTES = 25 * 1024 * 1024


class AttachmentError(ValueError):
    pass


def _relative(name: str, path: str, index: int) -> Path:
    raw = (path or name or f"file-{index}").replace("\\", "/")
    parts = [
        part
        for part in raw.split("/")
        if part not in {"", ".", ".."} and ":" not in part
    ]
    if not parts:
        raise AttachmentError(f"invalid attachment path: {path or name}")
    return Path(*parts)


def prepare(items: list[tuple[str, str, str]]) -> list[tuple[Path, bytes]]:
    """Validate and decode items: (name, relative path, base64 content)."""
    decoded: list[tuple[Path, bytes]] = []
    total = 0
    for index, (name, path, content) in enumerate(items, start=1):
        if len(decoded) >= MAX_FILES:
            raise AttachmentError(f"too many attachments (max {MAX_FILES})")
        try:
            data = base64.b64decode(content, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise AttachmentError(f"invalid base64 for {name or path}: {exc}") from exc
        total += len(data)
        if total > MAX_BYTES:
            raise AttachmentError(f"attachments exceed {MAX_BYTES // (1024 * 1024)} MB")
        decoded.append((_relative(name, path, index), data))
    return decoded


def write(workspace: Path, decoded: list[tuple[Path, bytes]]) -> list[str]:
    root = (workspace / "attachments").resolve()
    saved: list[str] = []
    for relative, data in decoded:
        target = (root / relative).resolve()
        if target != root and root not in target.parents:
            raise AttachmentError(f"attachment escapes workspace: {relative}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        saved.append(target.relative_to(workspace).as_posix())
    return saved


def save(workspace: Path, items: list[tuple[str, str, str]]) -> list[str]:
    return write(workspace, prepare(items))
