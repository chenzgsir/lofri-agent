"""Tool runtime executed by the supervisor (parent). Paths stay inside the workspace."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from lofri.errors import LofriError
from lofri.sandbox import SandboxUnavailable, resolve_sandbox
from lofri.service.goal_scope import goal_paths, is_restricted
from lofri.service.thread_service import ThreadService
from lofri.tools import office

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
            "description": "Read a UTF-8 file inside the project workspace; optional line range.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path."},
                    "offset": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "1-based start line (optional).",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 2000,
                        "description": "Max lines to return (optional).",
                    },
                },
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
            "name": "fs_search",
            "description": "Search text/regex under a workspace path; returns file/line/text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string", "description": "Optional file/dir path."},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 200},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fs_edit",
            "description": "Replace an exact unique string in a workspace file (precise edit).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_string": {"type": "string"},
                    "new_string": {"type": "string"},
                },
                "required": ["path", "old_string", "new_string"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "shell_exec",
            "description": (
                "Run a shell command in the workspace using the host default shell "
                "(cmd.exe on Windows, /bin/sh on POSIX). Project-approved test commands "
                "may run without approval; other commands require approval."
            ),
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
            "name": "async_exec",
            "description": (
                "Start a shell command without blocking, then query, wait for, or stop it. "
                "Starting uses the same approval and sandbox policy as shell_exec."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["start", "status", "wait", "stop"],
                    },
                    "command": {"type": "string"},
                    "timeout_s": {"type": "integer", "minimum": 1, "maximum": 300},
                    "job_id": {"type": "string"},
                    "wait_s": {"type": "integer", "minimum": 1, "maximum": 300},
                },
                "required": ["action"],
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
                    "base": {
                        "type": "string",
                        "description": "Base ref for diff/log, e.g. main.",
                    },
                    "head": {
                        "type": "string",
                        "description": "Head ref for diff/log, default HEAD.",
                    },
                    "path": {
                        "type": "string",
                        "description": "Optional file path filter for diff/log.",
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "review_submit",
            "description": "Submit structured PR review; writes review.json + review.md.",
            "parameters": {
                "type": "object",
                "properties": {
                    "verdict": {
                        "type": "string",
                        "enum": ["approve", "request_changes", "comment"],
                    },
                    "summary": {"type": "string"},
                    "comments": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "file": {"type": "string"},
                                "line": {"type": "integer"},
                                "severity": {
                                    "type": "string",
                                    "enum": ["blocker", "major", "minor"],
                                },
                                "message": {"type": "string"},
                                "suggestion": {"type": "string"},
                            },
                            "required": ["file", "severity", "message"],
                        },
                    },
                    "test_suggestions": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["verdict", "summary", "comments"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "slides_create",
            "description": "Create a PPTX deck directly; one tool call, no shell or pip.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative .pptx path."},
                    "title": {"type": "string"},
                    "slides": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "bullets": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                },
                            },
                            "required": ["title"],
                        },
                    },
                },
                "required": ["path", "title", "slides"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "doc_create",
            "description": (
                "Create a DOCX document directly; one tool call. "
                "Each section may include a table with headers and rows."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "title": {"type": "string"},
                    "sections": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "heading": {"type": "string"},
                                "body": {"type": "string"},
                                "table": {
                                    "type": "object",
                                    "properties": {
                                        "headers": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                        "rows": {
                                            "type": "array",
                                            "items": {
                                                "type": "array",
                                                "items": {"type": "string"},
                                            },
                                        },
                                    },
                                },
                            },
                        },
                    },
                },
                "required": ["path", "title", "sections"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sheet_create",
            "description": "Create an XLSX workbook directly; one tool call.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "sheets": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "rows": {
                                    "type": "array",
                                    "items": {
                                        "type": "array",
                                        "items": {},
                                    },
                                },
                            },
                            "required": ["name"],
                        },
                    },
                },
                "required": ["path", "sheets"],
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


_REF_RE = re.compile(r"^[A-Za-z0-9_./@{}~^:-]+$")


def _thread_goal(service: ThreadService, thread_id: str) -> str:
    row = service.get_thread(thread_id)
    if row is None:
        return ""
    try:
        value = json.loads(str(row["input_json"] or "{}"))
    except (TypeError, ValueError, KeyError):
        return ""
    return str(value.get("goal") or "") if isinstance(value, dict) else ""


def _env_python(service: ThreadService, thread_id: str) -> Path | None:
    env = _env_vars(service, thread_id)
    if not env:
        return None
    python = Path(env["VIRTUAL_ENV"]) / (
        "Scripts/python.exe" if os.name == "nt" else "bin/python"
    )
    return python if python.exists() else None


def _env_vars(service: ThreadService, thread_id: str) -> dict[str, str] | None:
    row = service.get_thread(thread_id)
    if row is None:
        return None
    try:
        env_dir = row["env_dir"]
    except (IndexError, KeyError):
        env_dir = None
    if not env_dir:
        return None
    env_path = Path(str(env_dir))
    scripts = env_path / ("Scripts" if os.name == "nt" else "bin")
    current = os.environ.get("PATH", "")
    return {
        "VIRTUAL_ENV": str(env_path),
        "PATH": str(scripts) + (os.pathsep + current if current else ""),
    }


def _enforce_goal_path(
    service: ThreadService, thread_id: str, relative: str
) -> None:
    """When a goal explicitly restricts changes, only allow paths named in it."""
    goal = _thread_goal(service, thread_id)
    if not is_restricted(goal):
        return
    allowed = goal_paths(goal)
    if not allowed:
        return
    normalized = relative.strip().replace("\\", "/").lstrip("./")
    if any(
        normalized == path or normalized.startswith(path.rstrip("/") + "/")
        for path in allowed
    ):
        return
    raise ToolError(
        f"goal restricts changes to {', '.join(allowed)}; "
        f"refusing to write {relative!r}"
    )



def _safe_ref(value: Any) -> str:
    ref = str(value or "").strip()
    if not ref:
        return ""
    if ref.startswith("-") or not _REF_RE.match(ref):
        raise ToolError(f"invalid git ref: {ref!r}")
    return ref


def _git_path_args(workspace: Path, value: Any) -> list[str]:
    raw = str(value or "").strip()
    if not raw:
        return []
    target = _resolve(workspace, raw)
    return ["--", target.relative_to(workspace).as_posix()]


def _sandbox_for(service: ThreadService, thread_id: str) -> Any:
    try:
        return resolve_sandbox(service.get_project_policy(thread_id))
    except SandboxUnavailable as exc:
        raise ToolError(str(exc)) from exc


def _decorate(result: dict[str, Any], sandbox: Any) -> dict[str, Any]:
    result.setdefault("sandbox", sandbox.name)
    if sandbox.warning:
        result.setdefault("sandbox_warning", sandbox.warning)
    return result


_VERDICTS = {"approve", "request_changes", "comment"}
_SEVERITIES = {"blocker", "major", "minor"}


def _submit_review(
    service: ThreadService,
    thread_id: str,
    step_id: str | None,
    workspace: Path,
    args: dict[str, Any],
    *,
    owner: str | None = None,
) -> dict[str, Any]:
    verdict = str(args.get("verdict", "")).strip()
    if verdict not in _VERDICTS:
        raise ToolError(f"verdict must be one of {sorted(_VERDICTS)}")
    summary = str(args.get("summary", "")).strip()
    if not summary:
        raise ToolError("summary is required")
    raw_comments = args.get("comments")
    if not isinstance(raw_comments, list):
        raise ToolError("comments must be a list")
    comments: list[dict[str, Any]] = []
    for item in raw_comments:
        if not isinstance(item, dict):
            raise ToolError("each comment must be an object")
        severity = str(item.get("severity", "")).strip()
        if severity not in _SEVERITIES:
            raise ToolError(f"invalid severity: {severity!r}")
        message = str(item.get("message", "")).strip()
        if not message:
            raise ToolError("comment message is required")
        comment: dict[str, Any] = {
            "file": str(item.get("file", "")).strip(),
            "severity": severity,
            "message": message[:4000],
        }
        line = item.get("line")
        if isinstance(line, int) and line > 0:
            comment["line"] = line
        suggestion = item.get("suggestion")
        if suggestion:
            comment["suggestion"] = str(suggestion)[:2000]
        comments.append(comment)
    suggestions = args.get("test_suggestions") or []
    if not isinstance(suggestions, list):
        raise ToolError("test_suggestions must be a list")
    review = {
        "version": 1,
        "verdict": verdict,
        "summary": summary[:4000],
        "comments": comments,
        "test_suggestions": [str(item)[:1000] for item in suggestions],
    }
    payload = json.dumps(review, ensure_ascii=False, indent=2)
    markdown = _render_review_md(review)
    artifacts: list[dict[str, Any]] = []
    for name, content in (("review.json", payload), ("review.md", markdown)):
        target = _resolve(workspace, name)
        target.write_text(content, encoding="utf-8")
        artifact_id = service.write_artifact(
            thread_id, step_id, name, content, owner=owner
        )
        artifacts.append({"id": artifact_id, "name": name})
    return {
        "ok": True,
        "verdict": verdict,
        "comments": len(comments),
        "artifacts": artifacts,
    }


def _render_review_md(review: dict[str, Any]) -> str:
    lines = [
        "# PR 预评审",
        "",
        f"## 结论：{review['verdict']}",
        "",
        review["summary"],
        "",
        "## 风险与问题",
        "",
    ]
    grouped: dict[str, list[dict[str, Any]]] = {"blocker": [], "major": [], "minor": []}
    for comment in review["comments"]:
        grouped[comment["severity"]].append(comment)
    for severity in ("blocker", "major", "minor"):
        items = grouped[severity]
        if not items:
            continue
        lines.append(f"### {severity}")
        lines.append("")
        for comment in items:
            location = comment["file"] + (f":{comment['line']}" if comment.get("line") else "")
            line = f"- `{location}` — {comment['message']}"
            if comment.get("suggestion"):
                line += f"（建议：{comment['suggestion']}）"
            lines.append(line)
        lines.append("")
    lines.append("## 测试建议")
    lines.append("")
    if review["test_suggestions"]:
        lines.extend(f"- {item}" for item in review["test_suggestions"])
    else:
        lines.append("- 无")
    lines.append("")
    return "\n".join(lines)


def execute_tool(
    service: ThreadService,
    thread_id: str,
    step_id: str | None,
    name: str,
    args: dict[str, Any],
    *,
    owner: str | None = None,
) -> dict[str, Any]:
    workspace = _workspace(service, thread_id)
    name = _TOOL_ALIASES.get(name, name)

    if name in {"fs_write", "fs_edit"}:
        _enforce_goal_path(service, thread_id, str(args.get("path", "")))

    if name == "fs_read":
        path = str(args.get("path", ""))
        target = _resolve(workspace, path)
        if not target.is_file():
            return {"ok": False, "error": f"file not found: {path}"}
        data = target.read_bytes()
        offset = args.get("offset")
        limit = args.get("limit")
        if offset is not None or limit is not None:
            start = max(int(offset or 1) - 1, 0)
            count = min(max(int(limit or 200), 1), 2000)
            lines = data.decode("utf-8", errors="replace").splitlines(keepends=True)
            chunk = "".join(lines[start : start + count])
            return {
                "ok": True,
                "path": target.relative_to(workspace).as_posix(),
                "content": chunk[:MAX_READ_BYTES],
                "start_line": start + 1,
                "end_line": min(start + count, len(lines)),
                "total_lines": len(lines),
                "truncated": start + count < len(lines),
            }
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
        artifact_id = service.write_artifact(
            thread_id, step_id, relative, content, owner=owner
        )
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

    if name == "fs_search":
        pattern = str(args.get("pattern", ""))
        if not pattern:
            raise ToolError("pattern is required")
        try:
            regex = re.compile(pattern)
        except re.error as exc:
            raise ToolError(f"invalid regex: {exc}") from exc
        root = _resolve(workspace, str(args.get("path") or "."))
        max_results = min(max(int(args.get("max_results") or 50), 1), 200)
        skip = {".git", ".venv", "node_modules", "__pycache__", "dist", ".mypy_cache"}
        matches: list[dict[str, Any]] = []
        files = [root] if root.is_file() else sorted(root.rglob("*"))
        truncated = False
        for candidate in files:
            if not candidate.is_file() or skip.intersection(candidate.parts):
                continue
            try:
                raw = candidate.read_bytes()[:MAX_READ_BYTES]
                if b"\x00" in raw:
                    continue
                text = raw.decode("utf-8", errors="replace")
            except OSError:
                continue
            for number, line in enumerate(text.splitlines(), start=1):
                if regex.search(line):
                    matches.append(
                        {
                            "file": candidate.relative_to(workspace).as_posix(),
                            "line": number,
                            "text": line[:500],
                        }
                    )
                    if len(matches) >= max_results:
                        truncated = True
                        break
            if truncated:
                break
        return {"ok": True, "matches": matches, "truncated": truncated}

    if name == "fs_edit":
        path = str(args.get("path", ""))
        old = str(args.get("old_string", ""))
        new = str(args.get("new_string", ""))
        if not old:
            raise ToolError("old_string is required")
        target = _resolve(workspace, path)
        if not target.is_file():
            return {"ok": False, "error": f"file not found: {path}"}
        current = target.read_text(encoding="utf-8", errors="replace")
        occurrences = current.count(old)
        if occurrences == 0:
            return {"ok": False, "error": "old_string not found"}
        if occurrences > 1:
            return {
                "ok": False,
                "error": f"old_string is not unique ({occurrences} matches); add more context",
            }
        updated = current.replace(old, new, 1)
        encoded = updated.encode("utf-8")
        if len(encoded) > MAX_WRITE_BYTES:
            raise ToolError(f"content too large ({len(encoded)} bytes)")
        target.write_bytes(encoded)
        relative = target.relative_to(workspace).as_posix()
        artifact_id = service.write_artifact(
            thread_id, step_id, relative, updated, owner=owner
        )
        return {
            "ok": True,
            "path": relative,
            "replacements": 1,
            "bytes": len(encoded),
            "artifact_id": artifact_id,
        }

    if name in {"slides_create", "doc_create", "sheet_create"}:
        path = str(args.get("path", ""))
        _enforce_goal_path(service, thread_id, path)
        target = _resolve(workspace, path)
        relative = target.relative_to(workspace).as_posix()
        env_python = _env_python(service, thread_id)
        payload = dict(args)
        if env_python is not None:
            payload_path = ""
            with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False, encoding="utf-8"
            ) as handle:
                handle.write(json.dumps(payload, ensure_ascii=False))
                payload_path = handle.name
            try:
                completed = subprocess.run(
                    [
                        str(env_python),
                        str(Path(__file__).with_name("office_worker.py")),
                        "--kind",
                        name.replace("_create", ""),
                        "--payload",
                        payload_path,
                        "--out",
                        str(target),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=120,
                    check=False,
                )
            finally:
                Path(payload_path).unlink(missing_ok=True)
            if completed.returncode != 0:
                raise ToolError(
                    "office worker failed: "
                    + (completed.stdout or completed.stderr)[-500:]
                )
            parsed = json.loads(completed.stdout.strip().splitlines()[-1])
            if not parsed.get("ok"):
                raise ToolError(str(parsed.get("error") or "office worker failed"))
            data = target.read_bytes()
            meta = {key: value for key, value in parsed.items() if key != "ok"}
        else:
            try:
                if name == "slides_create":
                    data, meta = office.create_slides(
                        title=str(args.get("title", "")),
                        slides=list(args.get("slides") or []),
                    )
                elif name == "doc_create":
                    data, meta = office.create_document(
                        title=str(args.get("title", "")),
                        sections=list(args.get("sections") or []),
                    )
                else:
                    data, meta = office.create_workbook(
                        sheets=list(args.get("sheets") or [])
                    )
            except office.OfficeError as exc:
                raise ToolError(str(exc)) from exc
        artifact_id = service.write_artifact_bytes_at(
            thread_id, step_id, relative, data, owner=owner
        )
        return {
            "ok": True,
            "path": relative,
            "bytes": len(data),
            "artifact_id": artifact_id,
            **meta,
        }

    if name == "shell_exec":
        command = str(args.get("command", ""))
        timeout_s = max(1, min(int(args.get("timeout_s", 60) or 60), 300))
        sandbox = _sandbox_for(service, thread_id)
        env = _env_vars(service, thread_id)
        # A provisioned venv is a host filesystem object: a Linux container cannot
        # execute it, and injecting its Windows PATH breaks every command lookup.
        container = sandbox.name == "docker"
        result = sandbox.run(
            command,
            cwd=workspace,
            timeout_s=timeout_s,
            allow_network=False,
            env=None if container else env,
        )
        if container and env:
            result["env_warning"] = (
                "project env is not applied inside the docker sandbox; bake the "
                "dependencies into the image (lofri project set <name> --image ...)"
            )
        return _decorate(result, sandbox)

    if name == "git":
        action = str(args.get("action", "status"))
        sandbox = _sandbox_for(service, thread_id)
        base = ["git"]
        allow_network = action == "push"
        if action == "status":
            result = sandbox.run(
                base + ["status", "--short", "--branch"],
                cwd=workspace,
                timeout_s=60,
                allow_network=allow_network,
            )
            return _decorate(result, sandbox)
        if action == "diff":
            base_ref = _safe_ref(args.get("base"))
            head_ref = _safe_ref(args.get("head")) or "HEAD"
            ref_args = [f"{base_ref}...{head_ref}"] if base_ref else []
            path_args = _git_path_args(workspace, args.get("path"))
            result = sandbox.run(
                base + ["diff", *ref_args, *path_args],
                cwd=workspace,
                timeout_s=60,
                allow_network=allow_network,
            )
            return _decorate(result, sandbox)
        if action == "log":
            base_ref = _safe_ref(args.get("base"))
            head_ref = _safe_ref(args.get("head")) or "HEAD"
            ref_args = [f"{base_ref}..{head_ref}"] if base_ref else []
            path_args = _git_path_args(workspace, args.get("path"))
            result = sandbox.run(
                base + ["log", "--oneline", "-n", "10", *ref_args, *path_args],
                cwd=workspace,
                timeout_s=60,
                allow_network=allow_network,
            )
            return _decorate(result, sandbox)
        if action == "commit":
            message = str(args.get("message") or "lofri: commit from agent")
            staged = sandbox.run(
                base + ["add", "-A"], cwd=workspace, timeout_s=60, allow_network=allow_network
            )
            if not staged.get("ok"):
                return _decorate(staged, sandbox)
            result = sandbox.run(
                base + ["commit", "-m", message],
                cwd=workspace,
                timeout_s=60,
                allow_network=allow_network,
            )
            result["staged"] = staged
            return _decorate(result, sandbox)
        if action == "push":
            result = sandbox.run(
                base + ["push"], cwd=workspace, timeout_s=120, allow_network=True
            )
            return _decorate(result, sandbox)
        return {"ok": False, "error": f"unsupported git action: {action}"}

    if name == "review_submit":
        return _submit_review(
            service, thread_id, step_id, workspace, args, owner=owner
        )

    if name == "finish":
        return {
            "ok": True,
            "finish": True,
            "summary": str(args.get("summary", "")),
        }

    raise ToolError(f"unknown tool: {name}")


def start_async_shell(
    service: ThreadService, thread_id: str, args: dict[str, Any]
) -> Any:
    command = str(args.get("command", ""))
    if not command.strip():
        raise ToolError("empty command")
    timeout_s = max(1, min(int(args.get("timeout_s", 60) or 60), 300))
    workspace = _workspace(service, thread_id)
    sandbox = _sandbox_for(service, thread_id)
    env = _env_vars(service, thread_id)
    container = sandbox.name == "docker"
    process = sandbox.start(
        command,
        cwd=workspace,
        allow_network=False,
        env=None if container else env,
    )
    process.timeout_s = timeout_s
    process.env_warning = (
        "project env is not applied inside the docker sandbox; bake the dependencies into the image"
        if container and env
        else None
    )
    return process


def tool_result_content(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False)
