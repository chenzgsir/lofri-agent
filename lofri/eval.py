"""Deterministic golden-task evaluation (M10).

These are runtime invariants, not model-quality benchmarks: scripted LLM turns
exercise persistence, approval parking/resume, review artifacts, and MCP tool
routing. They are safe to run in CI without network/model keys.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lofri.config import Settings
from lofri.llm.client import LLMResponse, LLMUsage, ScriptedLLM
from lofri.runner.supervisor import WorkerSupervisor
from lofri.service.thread_service import ThreadService
from lofri.store import Database, apply_migrations

REPO_ROOT = Path(__file__).resolve().parents[1]
DEMO_MCP_SERVER = REPO_ROOT / "tests" / "fixtures" / "mcp_demo_server.py"


@dataclass
class EvalResult:
    name: str
    ok: bool
    detail: str
    tokens: int = 0
    latency_ms: int = 0


def _usage() -> LLMUsage:
    return LLMUsage(prompt_tokens=5, completion_tokens=5, total_tokens=10)


def _call(name: str, args: dict[str, Any], call_id: str) -> LLMResponse:
    return LLMResponse(
        message={
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
            ],
        },
        usage=_usage(),
    )


def _finish(summary: str) -> LLMResponse:
    return _call("finish", {"summary": summary}, "call_finish")


def _env(root: Path, name: str) -> tuple[Settings, Database, ThreadService, Path]:
    home = root / name / "home"
    workspace = root / name / "workspace"
    settings = Settings(home=home, db_name="eval.db", llm_provider="scripted", _env_file=None)  # type: ignore[call-arg]
    settings.ensure_dirs()
    db = Database(settings.db_path)
    apply_migrations(db)
    service = ThreadService(db)
    service.ensure_project("eval", workspace)
    return settings, db, service, workspace


def _thread(service: ThreadService, goal: str) -> str:
    return service.create_thread(project_name="eval", title="eval", goal=goal)


def _supervisor(
    service: ThreadService, settings: Settings, thread_id: str, responses: list[LLMResponse]
) -> WorkerSupervisor:
    return WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=10,
        heartbeat_s=1.0,
        timeout_s=30.0,
        lease_ttl_s=20.0,
        llm=ScriptedLLM(responses),
        settings=settings,
    )


def _task_fs_write(root: Path) -> EvalResult:
    settings, db, service, _workspace = _env(root, "fs-write")
    try:
        thread_id = _thread(service, "write then finish")
        status = _supervisor(
            service,
            settings,
            thread_id,
            [
                _call("fs_write", {"path": "hello.txt", "content": "eval"}, "call_write"),
                _finish("written"),
            ],
        ).run()
        artifacts = [row["name"] for row in service.list_artifacts(thread_id)]
        thread = service.get_thread(thread_id)
        ok = status == "COMPLETED" and "hello.txt" in artifacts
        return EvalResult("fs_write", ok, f"status={status} artifacts={artifacts}",
                          int(thread["used_tokens"]) if thread else 0)
    finally:
        db.close()


def _task_approval_resume(root: Path) -> EvalResult:
    settings, db, service, _workspace = _env(root, "approval")
    try:
        thread_id = _thread(service, "shell then finish")
        responses = [
            _call("shell_exec", {"command": "echo eval-ok"}, "call_shell"),
            _finish("done"),
        ]
        first = _supervisor(service, settings, thread_id, responses).run()
        if first != "WAITING_APPROVAL":
            return EvalResult("approval_resume", False, f"expected WAITING_APPROVAL, got {first}")
        approvals = service.list_approvals(status="pending")
        if not approvals:
            return EvalResult("approval_resume", False, "no pending approval")
        service.decide_approval(str(approvals[0]["id"]), decision="approve", reviewer="eval")
        second = _supervisor(service, settings, thread_id, responses).run()
        messages = service.list_messages(thread_id)
        tool_text = "\n".join(
            message.get("content") or "" for message in messages if message["role"] == "tool"
        )
        thread = service.get_thread(thread_id)
        ok = second == "COMPLETED" and "eval-ok" in tool_text
        return EvalResult(
            "approval_resume",
            ok,
            f"first={first} second={second}",
            int(thread["used_tokens"]) if thread else 0,
        )
    finally:
        db.close()


def _task_review_submit(root: Path) -> EvalResult:
    settings, db, service, _workspace = _env(root, "review")
    try:
        thread_id = _thread(service, "review then finish")
        review = {
            "verdict": "request_changes",
            "summary": "eval review",
            "comments": [
                {
                    "file": "calc.py",
                    "line": 3,
                    "severity": "major",
                    "message": "empty input",
                }
            ],
            "test_suggestions": ["add empty-input test"],
        }
        status = _supervisor(
            service,
            settings,
            thread_id,
            [_call("review_submit", review, "call_review"), _finish("reviewed")],
        ).run()
        artifacts = [row["name"] for row in service.list_artifacts(thread_id)]
        thread = service.get_thread(thread_id)
        ok = status == "COMPLETED" and {"review.json", "review.md"} <= set(artifacts)
        return EvalResult(
            "review_submit",
            ok,
            f"status={status} artifacts={artifacts}",
            int(thread["used_tokens"]) if thread else 0,
        )
    finally:
        db.close()


def _task_mcp(root: Path) -> EvalResult:
    if not DEMO_MCP_SERVER.is_file():
        return EvalResult("mcp_tool", False, "demo MCP server fixture missing")
    settings, db, service, _workspace = _env(root, "mcp")
    try:
        (settings.home / "mcp.json").write_text(
            json.dumps(
                {
                    "servers": [
                        {
                            "name": "demo",
                            "command": sys.executable,
                            "args": [str(DEMO_MCP_SERVER)],
                            "tools": ["add"],
                            "approval": False,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        thread_id = _thread(service, "mcp then finish")
        status = _supervisor(
            service,
            settings,
            thread_id,
            [
                _call("mcp_demo_add", {"a": 2, "b": 3}, "call_mcp"),
                _finish("mcp done"),
            ],
        ).run()
        messages = service.list_messages(thread_id)
        tool_text = "\n".join(
            message.get("content") or "" for message in messages if message["role"] == "tool"
        )
        thread = service.get_thread(thread_id)
        ok = status == "COMPLETED" and '"content": "5"' in tool_text
        return EvalResult(
            "mcp_tool",
            ok,
            f"status={status}",
            int(thread["used_tokens"]) if thread else 0,
        )
    finally:
        db.close()


TASKS: list[Callable[[Path], EvalResult]] = [
    _task_fs_write,
    _task_approval_resume,
    _task_review_submit,
    _task_mcp,
]


def run_golden_suite(root: str | Path | None = None) -> list[EvalResult]:
    results: list[EvalResult] = []
    started = time.monotonic()
    if root is None:
        with tempfile.TemporaryDirectory(prefix="lofri-eval-") as tmp:
            return _run_tasks(Path(tmp))
    results = _run_tasks(Path(root))
    del started
    return results


def _run_tasks(root: Path) -> list[EvalResult]:
    results: list[EvalResult] = []
    for task in TASKS:
        started = time.monotonic()
        try:
            result = task(root)
        except Exception as exc:
            result = EvalResult(task.__name__, False, f"{type(exc).__name__}: {exc}")
        result.latency_ms = int((time.monotonic() - started) * 1000)
        results.append(result)
    return results
