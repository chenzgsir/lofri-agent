"""Worker supervisor: owns the lease, spawns the worker subprocess, checkpoints via RPC.

Design notes
------------
* The parent is the only DB writer. The child asks for checkpoints, never opens
  SQLite itself.
* Heartbeats: the parent pings the child and renews the thread lease. A child
  that stops answering is killed and left as RUNNING for ``recover``.
* A worker that exits non-zero is a crash: state stays RUNNING (lease retained)
  so recovery can interrupt in-flight steps and requeue the thread.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from contextlib import suppress
from pathlib import Path
from typing import Any

from lofri.config import Settings, get_settings
from lofri.context import trim_messages
from lofri.errors import (
    ConflictError,
    LeaseLost,
    RpcError,
    WorkerCrashed,
    WorkerError,
    WorkerParked,
    WorkerTimeout,
)
from lofri.events.models import EventType
from lofri.ids import new_id
from lofri.llm.client import LLMClient, build_llm
from lofri.mcp_client import MCPManager, MCPTool, load_mcp_config
from lofri.service.command_risk import is_safe_read_only_command
from lofri.service.policy import ToolDecision
from lofri.service.state_machine import TERMINAL
from lofri.service.thread_service import ThreadService
from lofri.tools.runtime import TOOL_SCHEMAS, execute_tool, tool_result_content

REPO_ROOT = Path(__file__).resolve().parents[2]
_CHILD_CMD = ["-m", "lofri.runner"]
SYSTEM_PROMPT = (
    "You are Lofri, a local-first coding agent. Work only inside the project workspace. "
    "Use fs_read (with offset/limit for large files), fs_search and fs_list for inspection; "
    "use fs_edit for precise edits and fs_write only for new/full files. If the goal "
    "names an exact path or says to modify only one file, write only that path; never "
    "create a workspace-root copy. Do not use shell commands to rewrite files. "
    "Prefer fs_read/fs_list for file verification instead of shell_exec (od/stat/python). "
    "Use shell_exec only for tests, lint, builds or other commands, "
    "and never dump environment variables or secrets. Make the smallest necessary change, run "
    "the relevant tests, and call finish with a concise summary. Do not commit or push unless "
    "the user explicitly asks."
)


class WorkerSupervisor:
    def __init__(
        self,
        service: ThreadService,
        thread_id: str,
        *,
        steps: int = 3,
        crash_after: int | None = None,
        hang_at: int | None = None,
        sleep_s: float = 0.0,
        heartbeat_s: float = 5.0,
        timeout_s: float = 30.0,
        lease_ttl_s: float = 30.0,
        mode: str = "agent",
        max_steps: int = 12,
        llm: LLMClient | None = None,
        python: str | None = None,
        cwd: Path | None = None,
        owner: str | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.service = service
        self.thread_id = thread_id
        self.steps = steps
        self.crash_after = crash_after
        self.hang_at = hang_at
        self.sleep_s = sleep_s
        self.heartbeat_s = heartbeat_s
        self.timeout_s = timeout_s
        self.lease_ttl_s = lease_ttl_s
        self.mode = mode
        self.max_steps = max_steps
        self.settings = settings or get_settings()
        if llm is None and mode == "agent":
            llm = build_llm(self.settings)
        self.llm = llm
        self.python = python or sys.executable
        self.cwd = cwd or REPO_ROOT
        self.owner = owner or new_id("run")
        self._mcp: MCPManager | None = None
        self._tool_schemas: list[dict[str, Any]] = list(TOOL_SCHEMAS)

        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._send_lock = threading.Lock()
        self._stderr: deque[str] = deque(maxlen=100)
        self._last_activity = 0.0
        self._last_ping = 0.0
        self._exit_code: int | None = None
        self._exit_recorded = False

    # ------------------------------------------------------------------ public
    def run(self) -> str:
        try:
            return self._run()
        finally:
            self._cleanup()

    # ------------------------------------------------------------------- inner
    def _run(self) -> str:
        thread = self.service.get_thread(self.thread_id)
        if thread is None:
            raise WorkerError(f"thread not found: {self.thread_id}")
        status = str(thread["status"])
        if status in TERMINAL:
            raise ConflictError(f"thread is already {status}")
        if status != "PENDING":
            raise ConflictError(f"thread is {status}; run `lofri recover --force` first")

        self._start_mcp()
        if not self.service.claim(self.thread_id, self.owner, ttl_s=self.lease_ttl_s):
            raise ConflictError("another worker holds the lease")

        self._spawn()
        self._append_event(
            EventType.WORKER_STARTED,
            {"pid": self._proc.pid if self._proc else None, "owner": self.owner},
        )
        now = time.monotonic()
        self._last_activity = now
        self._last_ping = now

        try:
            while True:
                now = time.monotonic()
                inactive = now - self._last_activity
                if inactive > self.timeout_s:
                    raise WorkerTimeout(self.timeout_s)
                wait = min(self.heartbeat_s, self.timeout_s - inactive)
                try:
                    line = self._lines.get(timeout=max(0.01, wait))
                except queue.Empty:
                    self._heartbeat(now)
                    continue
                if line is None:
                    break
                self._last_activity = time.monotonic()
                self._handle_line(line)
        except WorkerParked as parked:
            self._kill()
            self._exit_code = self._proc.poll() if self._proc is not None else None
            self._append_event(
                EventType.WORKER_EXITED,
                {
                    "reason": "parked_for_approval",
                    "approval_id": parked.approval_id,
                    "stderr": list(self._stderr)[-5:],
                },
            )
            self._exit_recorded = True
            return "WAITING_APPROVAL"

        self._wait_for_exit()
        self._append_event(
            EventType.WORKER_EXITED,
            {"exit_code": self._exit_code, "stderr": list(self._stderr)[-5:]},
        )
        self._exit_recorded = True
        if self._exit_code != 0:
            raise WorkerCrashed(self._exit_code or -1, "\n".join(self._stderr))
        thread = self.service.get_thread(self.thread_id)
        if thread is None or thread["status"] not in {"COMPLETED", "SUSPENDED"}:
            status_text = thread["status"] if thread is not None else "missing"
            raise WorkerError(f"worker exited without completing the thread (status={status_text})")
        return str(thread["status"])

    def _start_mcp(self) -> None:
        configs = load_mcp_config(self.settings.home)
        if not configs:
            return
        manager = MCPManager(configs)
        manager.start()
        self._mcp = manager
        self._tool_schemas = [*TOOL_SCHEMAS, *manager.schemas()]

    def _exec_mcp_tool(
        self,
        tool: MCPTool,
        args: dict[str, Any],
        step_id: str | None,
        tool_call_id: str | None,
    ) -> dict[str, Any]:
        existing = self.service.get_tool_call(tool_call_id)
        if existing is not None and existing["status"] == "denied":
            denied = {"ok": False, "error": "denied by user"}
            return {
                "result": denied,
                "message": {
                    "role": "tool",
                    "content": tool_result_content(denied),
                    "tool_call_id": tool_call_id,
                },
            }
        approved = existing is not None and existing["status"] == "approved"
        if not approved and tool.requires_approval:
            decision = ToolDecision(
                kind="approval",
                risk="external",
                reason=f"MCP tool {tool.server}/{tool.name} requires approval",
            )
            approval_id = self.service.park_tool_call(
                self.thread_id,
                step_id,
                tool.openai_name,
                args,
                tool_call_id,
                decision,
            )
            raise WorkerParked(approval_id)
        if self._mcp is None:
            raise WorkerError("MCP manager is not running")
        result = self._mcp.call_tool(tool, args)
        self.service.record_tool_result(
            self.thread_id,
            tool_call_id,
            tool.openai_name,
            args,
            "external",
            result,
        )
        message = self.service.append_message(
            self.thread_id,
            role="tool",
            content=tool_result_content(result),
            tool_call_id=tool_call_id,
        )
        self.service.append_event(
            self.thread_id,
            EventType.TOOL_CALL_RESULT,
            actor="supervisor",
            step_id=step_id,
            payload={
                "tool": tool.openai_name,
                "ok": result.get("ok", True),
                "sandbox": f"mcp:{tool.server}",
            },
        )
        return {"result": result, "message": message}

    def _spawn(self) -> None:
        command = [self.python, *_CHILD_CMD, "--thread", self.thread_id, "--mode", self.mode]
        if self.crash_after is not None:
            command += ["--crash-at", str(self.crash_after)]
        if self.hang_at is not None:
            command += ["--hang-at", str(self.hang_at)]
        if self.sleep_s:
            command += ["--sleep", str(self.sleep_s)]
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        self._proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            cwd=str(self.cwd),
            env=env,
        )
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        try:
            for line in self._proc.stdout:
                self._lines.put(line.rstrip("\n"))
        finally:
            self._lines.put(None)

    def _read_stderr(self) -> None:
        if self._proc is None or self._proc.stderr is None:
            return
        for line in self._proc.stderr:
            self._stderr.append(line.rstrip("\n"))

    def _handle_line(self, line: str) -> None:
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RpcError(f"invalid frame from worker: {line[:200]!r}") from exc
        kind = message.get("t")
        if kind in {"hello", "pong", "bye"}:
            return
        if kind == "req":
            self._handle_request(message)
            return
        raise RpcError(f"unexpected frame type: {kind!r}")

    def _handle_request(self, message: dict[str, Any]) -> None:
        request_id = message.get("id")
        method = str(message.get("method", ""))
        params = message.get("params") or {}
        try:
            result = self._dispatch(method, params)
        except WorkerParked:
            raise
        except Exception as exc:  # keep child honest, then fail the run
            self._reply(request_id, ok=False, error=f"{type(exc).__name__}: {exc}")
            raise WorkerError(f"checkpoint {method} failed: {exc}") from exc
        self._reply(request_id, ok=True, result=result)

    def _dispatch(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "bootstrap":
            return {
                "start_step": self.service.last_finished_step(self.thread_id) + 1,
                "total_steps": self.steps,
                "max_steps": self.max_steps,
                "mode": self.mode,
                "messages": self.service.list_messages(self.thread_id),
                "tools": self._tool_schemas if self.mode == "agent" else [],
            }
        if method == "step.begin":
            step_id, attempt = self.service.begin_step(
                self.thread_id,
                int(params["step_no"]),
                phase=str(params.get("phase", "llm")),
            )
            return {"step_id": step_id, "attempt": attempt}
        if method == "step.finish":
            self.service.finish_step(
                self.thread_id,
                int(params["step_no"]),
                int(params.get("attempt", 1)),
                status=str(params.get("status", "succeeded")),
            )
            return {}
        if method == "artifact.write":
            artifact_id = self.service.write_artifact(
                self.thread_id,
                params.get("step_id"),
                str(params["name"]),
                str(params["content"]),
            )
            return {"artifact_id": artifact_id}
        if method == "message.append":
            message = self.service.append_message(
                self.thread_id,
                role=str(params["role"]),
                content=params.get("content"),
                tool_calls=params.get("tool_calls"),
                tool_call_id=params.get("tool_call_id"),
            )
            return {"message": message}
        if method == "llm.chat":
            if self.llm is None:
                raise RpcError("no LLM client configured for this supervisor")
            llm_step_id = params.get("step_id")
            messages = self.service.list_messages(self.thread_id)
            messages, trimmed = trim_messages(
                messages, max_chars=self.settings.context_max_chars
            )
            messages = [{"role": "system", "content": SYSTEM_PROMPT}, *messages]
            if trimmed:
                self.service.append_event(
                    self.thread_id,
                    EventType.CONTEXT_COMPACTED,
                    actor="supervisor",
                    payload={
                        "messages": len(messages),
                        "max_chars": self.settings.context_max_chars,
                    },
                )
            self.service.append_event(
                self.thread_id,
                EventType.LLM_REQUEST,
                actor="supervisor",
                step_id=llm_step_id,
                payload={"model": self.llm.model, "messages": len(messages)},
            )
            response = self.llm.chat(messages, self._tool_schemas)
            self.service.append_message(
                self.thread_id,
                role="assistant",
                content=response.message.get("content"),
                tool_calls=response.message.get("tool_calls"),
            )
            self.service.record_usage(
                self.thread_id,
                llm_step_id,
                model=self.llm.model,
                prompt_tokens=response.usage.prompt_tokens,
                completion_tokens=response.usage.completion_tokens,
                total_tokens=response.usage.total_tokens,
                latency_ms=response.latency_ms,
            )
            return {
                "message": response.message,
                "usage": {
                    "prompt_tokens": response.usage.prompt_tokens,
                    "completion_tokens": response.usage.completion_tokens,
                    "total_tokens": response.usage.total_tokens,
                },
                "finish_reason": response.finish_reason,
                "latency_ms": response.latency_ms,
            }
        if method == "tool.exec":
            tool_name = str(params["tool"])
            args = params.get("args") or {}
            if not isinstance(args, dict):
                raise RpcError("tool args must be an object")
            tool_call_id = params.get("tool_call_id")
            tool_step_id = params.get("step_id")
            mcp_tool = self._mcp.resolve(tool_name) if self._mcp is not None else None
            if mcp_tool is not None:
                return self._exec_mcp_tool(mcp_tool, args, tool_step_id, tool_call_id)
            existing = self.service.get_tool_call(tool_call_id)
            if existing is not None and existing["status"] == "denied":
                denied = {"ok": False, "error": "denied by user"}
                return {
                    "result": denied,
                    "message": {
                        "role": "tool",
                        "content": tool_result_content(denied),
                        "tool_call_id": tool_call_id,
                    },
                }
            approved = existing is not None and existing["status"] == "approved"
            if not approved:
                decision = self.service.evaluate_tool(self.thread_id, tool_name, args)
                if decision.kind == "approval":
                    if (
                        tool_name == "shell_exec"
                        and is_safe_read_only_command(
                            str(args.get("command") or "")
                        )
                    ):
                        approved = True
                        risk = "read"
                    else:
                        approval_id = self.service.park_tool_call(
                            self.thread_id,
                            tool_step_id,
                            tool_name,
                            args,
                            tool_call_id,
                            decision,
                        )
                        raise WorkerParked(approval_id)
                if decision.kind == "deny":
                    denied = {"ok": False, "error": decision.reason}
                    message = self.service.append_message(
                        self.thread_id,
                        role="tool",
                        content=tool_result_content(denied),
                        tool_call_id=tool_call_id,
                    )
                    self.service.record_tool_denied(
                        self.thread_id,
                        tool_call_id,
                        tool_name,
                        args,
                        decision.risk,
                        decision.reason,
                    )
                    self.service.append_event(
                        self.thread_id,
                        EventType.TOOL_CALL_DENIED,
                        actor="supervisor",
                        step_id=tool_step_id,
                        payload={"tool": tool_name, "reason": decision.reason},
                    )
                    return {"result": denied, "message": message}
                risk = decision.risk
            else:
                risk = str(existing["risk"]) if existing is not None else "read"

            result = execute_tool(
                self.service,
                self.thread_id,
                tool_step_id,
                tool_name,
                args,
            )
            self.service.record_tool_result(
                self.thread_id,
                tool_call_id,
                tool_name,
                args,
                risk,
                result,
            )
            message = self.service.append_message(
                self.thread_id,
                role="tool",
                content=tool_result_content(result),
                tool_call_id=tool_call_id,
            )
            self.service.append_event(
                self.thread_id,
                EventType.TOOL_CALL_RESULT,
                actor="supervisor",
                step_id=tool_step_id,
                payload={
                    "tool": tool_name,
                    "ok": result.get("ok", True),
                    "sandbox": result.get("sandbox"),
                },
            )
            return {"result": result, "message": message}
        if method == "message.append":
            message = self.service.append_message(
                self.thread_id,
                role=str(params.get("role", "user")),
                content=str(params.get("content", "")),
            )
            return {"message": message}
        if method == "thread.complete":
            status = self.service.complete(
                self.thread_id, actor="worker", summary=str(params.get("summary", ""))
            )
            return {"status": status}
        if method == "thread.fail":
            status = self.service.fail(
                self.thread_id, str(params.get("error", "worker failed")), actor="worker"
            )
            return {"status": status}
        if method == "thread.suspend":
            status = self.service.suspend(
                self.thread_id,
                str(params.get("reason", "suspended by worker")),
                actor="worker",
            )
            return {"status": status}
        raise RpcError(f"unknown RPC method: {method}")

    def _reply(
        self,
        request_id: Any,
        *,
        ok: bool,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        message: dict[str, Any] = {"t": "res", "id": request_id, "ok": ok}
        if ok:
            message["result"] = result or {}
        else:
            message["error"] = error or "unknown error"
        self._send(message)

    def _send(self, message: dict[str, Any]) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        with self._send_lock:
            try:
                self._proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                raise WorkerError(f"failed to send to worker: {exc}") from exc

    def steer(self, content: str) -> None:
        """Inject a user message into the running worker's next step."""
        if not content:
            return
        self._send({"t": "steer", "content": content})

    def _heartbeat(self, now: float) -> None:
        if now - self._last_ping < self.heartbeat_s:
            return
        self._last_ping = now
        self._send({"t": "ping", "ts": now})
        if not self.service.heartbeat(self.thread_id, self.owner, ttl_s=self.lease_ttl_s):
            self._kill()
            raise LeaseLost(f"lease lost for {self.thread_id}")

    def _wait_for_exit(self) -> None:
        assert self._proc is not None
        try:
            self._exit_code = self._proc.wait(timeout=10)
        except subprocess.TimeoutExpired as exc:
            self._kill()
            raise WorkerError("worker did not exit after clean shutdown") from exc

    def _append_event(self, event_type: EventType, payload: dict[str, Any]) -> None:
        self.service.append_event(
            self.thread_id,
            event_type,
            actor="supervisor",
            payload=payload,
        )

    def _kill(self) -> None:
        if self._proc is None:
            return
        if self._proc.poll() is None:
            with suppress(OSError):
                self._proc.kill()
        with suppress(subprocess.TimeoutExpired):
            self._proc.wait(timeout=5)

    def _cleanup(self) -> None:
        proc = self._proc
        if proc is not None:
            if proc.poll() is None:
                self._kill()
            if not self._exit_recorded:
                self._exit_recorded = True
                if self._exit_code is None:
                    self._exit_code = proc.poll()
                self._append_event(
                    EventType.WORKER_EXITED,
                    {
                        "exit_code": self._exit_code,
                        "stderr": list(self._stderr)[-5:],
                        "reason": "supervisor_cleanup",
                    },
                )
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                close = getattr(stream, "close", None)
                if close is not None:
                    with suppress(OSError):
                        close()
        if self._mcp is not None:
            self._mcp.stop()
            self._mcp = None
