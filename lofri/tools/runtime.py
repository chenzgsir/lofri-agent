"""Tool runtime executed by the supervisor (parent). Paths stay inside the workspace."""

from __future__ import annotations

import json
import subprocess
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
            "name": "shell_exec",
            "description": "Run a shell command in the workspace. Requires approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "timeout_s": {"type": "integer", "minimum": 1, "maximum": 300},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git",
            "description": "Git action: status/diff/log (read) or commit/push (approval).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["status", "diff", "log", "commit", "push"],
                    },
                    "message": {"type": "string", "description": "Commit message."},
                },
                "required": ["action"],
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


def _truncate(text: str, limit: int = 8192) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…[truncated {len(text) - limit} chars]"


def _run(
    command: str | list[str], workspace: Path, timeout_s: int, *, shell: bool
) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            command,
            shell=shell,
            cwd=str(workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"timeout after {timeout_s}s"}
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": completed.returncode == 0,
        "returncode": completed.returncode,
        "stdout": _truncate(completed.stdout or ""),
        "stderr": _truncate(completed.stderr or ""),
    }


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

    if name == "shell_exec":
        command = str(args.get("command", ""))
        timeout_s = max(1, min(int(args.get("timeout_s", 60) or 60), 300))
        return _run(command, workspace, timeout_s, shell=True)

    if name == "git":
        action = str(args.get("action", "status"))
        base = ["git", "-C", str(workspace)]
        if action == "status":
            return _run(base + ["status", "--short", "--branch"], workspace, 60, shell=False)
        if action == "diff":
            return _run(base + ["diff"], workspace, 60, shell=False)
        if action == "log":
            return _run(base + ["log", "--oneline", "-n", "10"], workspace, 60, shell=False)
        if action == "commit":
            message = str(args.get("message") or "lofri: commit from agent")
            staged = _run(base + ["add", "-A"], workspace, 60, shell=False)
            if not staged.get("ok"):
                return staged
            result = _run(base + ["commit", "-m", message], workspace, 60, shell=False)
            result["staged"] = staged
            return result
        if action == "push":
            return _run(base + ["push"], workspace, 120, shell=False)
        return {"ok": False, "error": f"unsupported git action: {action}"}

    if name == "finish":
        return {
            "ok": True,
            "finish": True,
            "summary": str(args.get("summary", "")),
        }

    raise ToolError(f"unknown tool: {name}")


def tool_result_content(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False)
