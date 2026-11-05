"""Worker child process entry point.

The child owns no database and no credentials. It asks the parent (supervisor)
to checkpoint every step over JSONL RPC, which keeps all state transitions in
one transactional owner. This is the process that a real ``kill -9`` hits.
"""

from __future__ import annotations

import argparse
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

    def _send(self, message: dict[str, Any]) -> None:
        send(self.stdout, message)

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
            if kind == "res" and message.get("id") == request_id:
                if not message.get("ok"):
                    raise RuntimeError(f"RPC {method} failed: {message.get('error')}")
                result = message.get("result")
                return result if isinstance(result, dict) else {}
            # Ignore unrelated frames (forward-compatible).


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lofri.runner", description="Lofri worker process")
    parser.add_argument("--thread", default="", help="Thread id (diagnostics only).")
    parser.add_argument("--crash-at", type=int, default=None, help="Hard-exit at this step.")
    parser.add_argument("--hang-at", type=int, default=None, help="Sleep forever at this step.")
    parser.add_argument("--sleep", type=float, default=0.0, help="Seconds to sleep per step.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    stdin = sys.stdin
    stdout = sys.stdout
    for stream in (stdin, stdout):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", newline="\n")

    session = ChildSession(stdin, stdout)
    session._send({"t": "hello", "pid": os.getpid(), "version": __version__, "thread": args.thread})

    boot = session.call("bootstrap")
    start_step = int(boot.get("start_step", 1))
    total_steps = int(boot.get("total_steps", 3))

    for step_no in range(start_step, total_steps + 1):
        phase = "tool" if step_no == 2 else "llm"
        begin = session.call("step.begin", {"step_no": step_no, "phase": phase})
        step_id = str(begin.get("step_id", ""))

        if args.hang_at == step_no:
            # Simulate a wedged process that stops answering heartbeats.
            time.sleep(3600)
        if args.crash_at == step_no:
            # Emulate kill -9: no cleanup, no flush, no finally blocks.
            os._exit(9)

        if step_no == 2:
            session.call(
                "artifact.write",
                {
                    "step_id": step_id,
                    "name": "hello.txt",
                    "content": "written by lofri worker process\n",
                },
            )
        if args.sleep > 0:
            time.sleep(args.sleep)
        session.call(
            "step.finish",
            {"step_no": step_no, "attempt": int(begin.get("attempt", 1)), "status": "succeeded"},
        )

    session.call("thread.complete", {"summary": f"worker completed {total_steps} steps"})
    session._send({"t": "bye", "status": "completed"})
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
