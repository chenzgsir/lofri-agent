"""Cheap, bounded project introspection for the simple-mode project panel."""

from __future__ import annotations

from pathlib import Path
from typing import Any

_IGNORED = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".lofri-threads",
    "dist",
    "build",
    ".idea",
    ".vscode",
}


def file_tree(root: Path, *, depth: int = 2, limit: int = 200) -> tuple[list[dict], bool]:
    """Return nested directory entries; `truncated` marks the entry cap."""
    budget: dict[str, Any] = {"left": limit, "cut": False}

    def walk(path: Path, level: int) -> list[dict]:
        if level > depth or budget["left"] <= 0:
            budget["cut"] = True
            return []
        try:
            children = sorted(
                path.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())
            )
        except OSError:
            return []
        nodes: list[dict] = []
        for child in children:
            if child.name in _IGNORED:
                continue
            if budget["left"] <= 0:
                budget["cut"] = True
                break
            try:
                is_dir = child.is_dir()
                size = None if is_dir else child.stat().st_size
            except OSError:
                continue
            budget["left"] -= 1
            node: dict[str, Any] = {
                "name": child.name,
                "dir": is_dir,
                "size": size,
            }
            if is_dir:
                node["children"] = walk(child, level + 1)
            nodes.append(node)
        return nodes

    if not root.is_dir():
        return [], False
    return walk(root, 1), budget["cut"]


def summarise(rows: list[Any]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    retries = 0
    tokens = 0
    usd = 0.0
    for row in rows:
        status = str(row["status"])
        counts[status] = counts.get(status, 0) + 1
        retries += max(0, int(row["attempt"] or 0))
        tokens += int(row["used_tokens"] or 0)
        usd += float(row["used_usd"] or 0)
    total = len(rows)
    completed = counts.get("COMPLETED", 0)
    active = sum(
        counts.get(key, 0)
        for key in ("PENDING", "RUNNING", "WAITING_APPROVAL", "WAITING_INPUT", "SUSPENDED")
    )
    return {
        "threads": total,
        "rounds": total + retries,
        "completed": completed,
        "failed": counts.get("FAILED", 0),
        "cancelled": counts.get("CANCELLED", 0),
        "active": active,
        "tokens": tokens,
        "usd": round(usd, 6),
        "progress": round(completed / total, 4) if total else 0.0,
    }
