"""Worker child process entry point.

Two modes:

* ``agent`` (default): a real ReAct loop. The child asks the supervisor for
  ``llm.chat`` and ``tool.exec``; the parent owns credentials, the database and
  the workspace sandbox. The child holds no secrets and no DB connection.
* ``fake``: deterministic 3-step script used by older tests/demos.

The child is the process that a real ``kill -9`` hits; every completed step is
already checkpointed by the parent, so a restarted worker resumes from history.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any

from lofri import __version__
from lofri.rpc.protocol import read, send

EXIT_OK = 0
EXIT_PROTOCOL = 2


class ChildSession:
    def __init__(self, stdin: Any, stdout: Any) -> None:
        self.stdin = stdin
        self.stdout = stdout
        self._next_id = 0
        self._steers: list[tuple[str, bool]] = []

    def _send(self, message: dict[str, Any]) -> None:
        send(self.stdout, message)

    def take_steers(self) -> list[tuple[str, bool]]:
        steers, self._steers = self._steers, []
        return steers

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        self._send({"t": "req", "id": request_id, "method": method, "params": params or {}})
        while True:
            message = read(self.stdin)
            if message is None:
                raise SystemExit(EXIT_PROTOCOL)
            kind = message.get("t")
            if kind == "ping":
                self._send({"t": "pong", "ts": message.get("ts")})
                continue
            if kind == "steer":
                content = message.get("content")
                if content is not None:
                    self._steers.append((str(content), bool(message.get("persisted"))))
                continue
            if kind == "res" and message.get("id") == request_id:
                if not message.get("ok"):
                    raise RuntimeError(f"RPC {method} failed: {message.get('error')}")
                result = message.get("result")
                return result if isinstance(result, dict) else {}
            # Ignore unrelated frames (forward-compatible).


    def say(self, message: dict[str, Any]) -> None:
        self._send(message)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lofri.runner", description="Lofri worker process")
    parser.add_argument("--thread", default="", help="Thread id (diagnostics only).")
    parser.add_argument("--mode", choices=("agent", "fake"), default="agent")
    parser.add_argument("--crash-at", type=int, default=None, help="Hard-exit at this step.")
    parser.add_argument("--hang-at", type=int, default=None, help="Sleep forever at this step.")
    parser.add_argument("--sleep", type=float, default=0.0, help="Seconds to sleep per step.")
    return parser


def _interrupt_if_requested(args: argparse.Namespace, step_no: int) -> None:
    if args.hang_at == step_no:
        time.sleep(3600)
    if args.crash_at == step_no:
        # Emulate kill -9: no cleanup, no flush, no finally blocks.
        os._exit(9)


def _parse_arguments(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {"_parse_error": raw[:200]}
    return parsed if isinstance(parsed, dict) else {"_value": parsed}


def _pending_tool_calls(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    answered = {
        message.get("tool_call_id") for message in messages if message.get("role") == "tool"
    }
    pending: list[dict[str, Any]] = []
    for message in messages:
        if message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            if call.get("id") not in answered:
                pending.append(call)
    return pending


def _execute_tool_call(
    session: ChildSession, call: dict[str, Any], step_id: str
) -> dict[str, Any]:
    function = call.get("function") or {}
    result = session.call(
        "tool.exec",
        {
            "tool": function.get("name", ""),
            "args": _parse_arguments(function.get("arguments")),
            "step_id": step_id,
            "tool_call_id": call.get("id"),
        },
    )
    return result


def _finish(session: ChildSession, summary: str) -> int:
    session.call("thread.complete", {"summary": summary})
    session.say({"t": "bye", "status": "completed"})
    return EXIT_OK


def _drain_steers(session: ChildSession, messages: list[dict[str, Any]]) -> None:
    for content, persisted in session.take_steers():
        if not persisted:
            session.call("message.append", {"role": "user", "content": content})
        messages.append({"role": "user", "content": content})


def run_agent(session: ChildSession, args: argparse.Namespace) -> int:
    boot = session.call("bootstrap")
    messages: list[dict[str, Any]] = list(boot.get("messages") or [])
    max_steps = int(boot.get("max_steps", 12))
    step_no = int(boot.get("start_step", 1)) - 1

    while step_no < max_steps:
        _drain_steers(session, messages)
        pending = _pending_tool_calls(messages)
        if pending:
            for call in pending:
                step_no += 1
                if step_no > max_steps:
                    break
                begin = session.call("step.begin", {"step_no": step_no, "phase": "tool"})
                _interrupt_if_requested(args, step_no)
                result = _execute_tool_call(session, call, str(begin.get("step_id", "")))
                messages.append(result.get("message", {"role": "tool", "content": "{}"}))
                session.call(
                    "step.finish",
                    {"step_no": step_no, "attempt": begin.get("attempt", 1)},
                )
                tool_result = result.get("result") or {}
                if tool_result.get("finish"):
                    return _finish(session, str(tool_result.get("summary", "")))
            continue

        step_no += 1
        begin = session.call("step.begin", {"step_no": step_no, "phase": "llm"})
        _interrupt_if_requested(args, step_no)
        response = session.call("llm.chat", {"step_id": begin.get("step_id")})
        session.call(
            "step.finish",
            {
                "step_no": step_no,
                "attempt": begin.get("attempt", 1),
                "status": "succeeded",
            },
        )
        message = response.get("message") or {}
        messages.append(message)
        if not message.get("tool_calls"):
            return _finish(session, str(message.get("content") or ""))

    session.call(
        "thread.suspend",
        {"reason": f"max steps reached ({max_steps}); artifacts kept for resume"},
    )
    session.say({"t": "bye", "status": "suspended"})
    return EXIT_OK


def run_fake(session: ChildSession, args: argparse.Namespace) -> int:
    boot = session.call("bootstrap")
    start_step = int(boot.get("start_step", 1))
    total_steps = int(boot.get("total_steps", 3))
    messages: list[dict[str, Any]] = list(boot.get("messages") or [])

    for step_no in range(start_step, total_steps + 1):
        _drain_steers(session, messages)
        phase = "tool" if step_no == 2 else "llm"
        begin = session.call("step.begin", {"step_no": step_no, "phase": phase})
        _interrupt_if_requested(args, step_no)

        if step_no == 2:
            session.call(
                "artifact.write",
                {
                    "step_id": begin.get("step_id", ""),
                    "name": "hello.txt",
                    "content": "written by lofri worker process\n",
                },
            )
        if args.sleep > 0:
            time.sleep(args.sleep)
        session.call(
            "step.finish",
            {"step_no": step_no, "attempt": int(begin.get("attempt", 1))},
        )

    session.call("thread.complete", {"summary": f"worker completed {total_steps} steps"})
    session.say({"t": "bye", "status": "completed"})
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    stdin = sys.stdin
    stdout = sys.stdout
    for stream in (stdin, stdout):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", newline="\n")

    session = ChildSession(stdin, stdout)
    session.say(
        {"t": "hello", "pid": os.getpid(), "version": __version__, "thread": args.thread}
    )
    if args.mode == "agent":
        return run_agent(session, args)
    return run_fake(session, args)


if __name__ == "__main__":
    raise SystemExit(main())
