"""Tool runtime executed by the supervisor (parent). Paths stay inside the workspace."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from lofri.errors import LofriError
from lofri.service.thread_service import ThreadService

MAX_READ_BYTES = 64 * 1024
MAX_WRITE_BYTES = 256 * 1024
MAX_LIST_ENTRIES = 200

# Tool names must match provider patterns such as ^[a-zA-Z0-9_-]+$ (dots are
# rejected by some gateways). Keep old dotted names as read aliases.
_TOOL_ALIASES = {
    "fs.read": "fs_read",
    "fs.write": "fs_write",
    "fs.list": "fs_list",
}


class ToolError(LofriError):
    pass


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "fs_read",
            "description": "Read a UTF-8 text file inside the project workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Relative path."}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fs_write",
            "description": "Create or overwrite a UTF-8 text file inside the project workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path."},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fs_list",
            "description": "List files in a workspace directory (recursive, capped).",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "default": "."}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": "Finish the task and report a short summary. Call once at the end.",
            "parameters": {
                "type": "object",
                "properties": {"summary": {"type": "string"}},
                "required": ["summary"],
            },
        },
    },
]


def _workspace(service: ThreadService, thread_id: str) -> Path:
    row = service.get_thread(thread_id)
    if row is None:
        raise ToolError(f"thread not found: {thread_id}")
    workspace = Path(str(row["workspace_dir"])).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    return workspace


def _resolve(workspace: Path, relative: str) -> Path:
    relative = relative.strip() or "."
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ToolError(f"path escapes workspace: {relative!r}")
    target = (workspace / candidate).resolve()
    if target != workspace and workspace not in target.parents:
        raise ToolError(f"path escapes workspace: {relative!r}")
    return target


def execute_tool(
    service: ThreadService,
    thread_id: str,
    step_id: str | None,
    name: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    workspace = _workspace(service, thread_id)
    name = _TOOL_ALIASES.get(name, name)

    if name == "fs_read":
        path = str(args.get("path", ""))
        target = _resolve(workspace, path)
        if not target.is_file():
            return {"ok": False, "error": f"file not found: {path}"}
        data = target.read_bytes()
        truncated = len(data) > MAX_READ_BYTES
        text = data[:MAX_READ_BYTES].decode("utf-8", errors="replace")
        return {
            "ok": True,
            "path": target.relative_to(workspace).as_posix(),
            "content": text,
            "truncated": truncated,
        }

    if name == "fs_write":
        path = str(args.get("path", ""))
        content = str(args.get("content", ""))
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_WRITE_BYTES:
            raise ToolError(f"content too large ({len(encoded)} bytes)")
        target = _resolve(workspace, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(encoded)
        relative = target.relative_to(workspace).as_posix()
        artifact_id = service.write_artifact(thread_id, step_id, relative, content)
        return {"ok": True, "path": relative, "bytes": len(encoded), "artifact_id": artifact_id}

    if name == "fs_list":
        path = str(args.get("path", "."))
        target = _resolve(workspace, path)
        if not target.is_dir():
            return {"ok": False, "error": f"directory not found: {path}"}
        entries = sorted(
            item.relative_to(workspace).as_posix()
            for item in target.rglob("*")
            if item.is_file()
        )[:MAX_LIST_ENTRIES]
        return {"ok": True, "path": path, "files": entries}

    if name == "finish":
        return {
            "ok": True,
            "finish": True,
            "summary": str(args.get("summary", "")),
        }

    raise ToolError(f"unknown tool: {name}")


def tool_result_content(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False)
