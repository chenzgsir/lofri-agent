"""Bounded cross-run continuation of one Thread.

A rule never restarts the goal or approves a pending tool call. It only observes
stop states and, when all limits still allow it, grants another budget slice and
requeues the same Thread.
"""

from __future__ import annotations

from typing import Any

from lofri.errors import ConflictError, LofriError, NotFoundError
from lofri.events.models import Event, EventType
from lofri.service.thread_service import ThreadService
from lofri.store import (
    Database,
    repo_approvals,
    repo_events,
    repo_iterations,
    repo_messages,
    repo_threads,
)

ALLOWED_STATUSES = frozenset({"SUSPENDED", "COMPLETED", "WAITING_APPROVAL"})
DEFAULT_STATUSES = "SUSPENDED,COMPLETED,WAITING_APPROVAL"
CONTINUATION_PROMPT = (
    "上一轮工作已结束。基于本线程已有的结论和产物继续推进原目标：先读上一轮报告或产物，"
    "只做尚未完成的部分；若目标已达成且没有可验证的下一步，在总结中明确写出 CONVERGED 后结束。"
)


def _parse_statuses(raw: str) -> set[str]:
    values = {item.strip().upper() for item in raw.split(",") if item.strip()}
    unknown = values - ALLOWED_STATUSES
    if not values or unknown:
        raise ConflictError(
            f"invalid iteration statuses: {raw!r}; allowed: {sorted(ALLOWED_STATUSES)}"
        )
    return values


class IterationService:
    def __init__(self, db: Database, threads: ThreadService) -> None:
        self.db = db
        self.threads = threads

    # ------------------------------------------------------------------ rules
    def enable(
        self,
        thread_id: str,
        *,
        max_iterations: int = 5,
        statuses: str = DEFAULT_STATUSES,
        budget_increment_tokens: int = 50_000,
        budget_increment_usd: float = 0.0,
        max_steps_increment: int = 50,
        max_cumulative_tokens: int = 0,
        max_cumulative_usd: float = 0.0,
        convergence_markers: str = "",
        max_consecutive_failures: int = 2,
        reset: bool = False,
        actor: str = "user",
    ) -> dict[str, Any]:
        if self.threads.get_thread(thread_id) is None:
            raise NotFoundError(f"thread not found: {thread_id}")
        _parse_statuses(statuses)
        if max_iterations < 0 or max_consecutive_failures < 1:
            raise ConflictError(
                "max_iterations must be >= 0 (0 means unlimited); "
                "max_consecutive_failures must be >= 1"
            )
        payload = {
            "max_iterations": max_iterations,
            "statuses": statuses,
            "budget_increment_tokens": budget_increment_tokens,
            "budget_increment_usd": budget_increment_usd,
            "max_steps_increment": max_steps_increment,
            "max_cumulative_tokens": max_cumulative_tokens,
            "max_cumulative_usd": max_cumulative_usd,
            "convergence_markers": convergence_markers,
            "max_consecutive_failures": max_consecutive_failures,
            "reset": reset,
        }
        with self.db.transaction() as conn:
            repo_iterations.create_rule(
                conn,
                thread_id=thread_id,
                max_iterations=max_iterations,
                statuses=statuses,
                budget_increment_tokens=budget_increment_tokens,
                budget_increment_usd=budget_increment_usd,
                max_steps_increment=max_steps_increment,
                max_cumulative_tokens=max_cumulative_tokens,
                max_cumulative_usd=max_cumulative_usd,
                convergence_markers=convergence_markers,
                max_consecutive_failures=max_consecutive_failures,
            )
            if reset:
                repo_iterations.update_rule(
                    conn,
                    thread_id,
                    iteration=0,
                    cumulative_tokens=0,
                    cumulative_usd=0.0,
                    consecutive_failures=0,
                    last_step_no=0,
                    last_status="",
                )
            repo_iterations.set_state(conn, thread_id, state="active", stop_reason="")
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.ITERATION_ENABLED,
                actor=actor,
                payload=payload,
            )
        return self.status(thread_id)

    def status(self, thread_id: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            rule = repo_iterations.get_rule(conn, thread_id)
            thread = repo_threads.get_thread(conn, thread_id)
        if rule is None:
            raise NotFoundError(f"iteration rule not found for thread: {thread_id}")
        return {
            "thread_id": thread_id,
            "thread_status": str(thread["status"]) if thread is not None else "UNKNOWN",
            "state": rule["state"],
            "statuses": rule["statuses"],
            "iteration": int(rule["iteration"]),
            "max_iterations": int(rule["max_iterations"]),
            "cumulative_tokens": int(rule["cumulative_tokens"]),
            "max_cumulative_tokens": int(rule["max_cumulative_tokens"]),
            "cumulative_usd": float(rule["cumulative_usd"]),
            "max_cumulative_usd": float(rule["max_cumulative_usd"]),
            "convergence_markers": rule["convergence_markers"],
            "consecutive_failures": int(rule["consecutive_failures"]),
            "max_consecutive_failures": int(rule["max_consecutive_failures"]),
            "stop_reason": rule["stop_reason"],
            "last_step_no": int(rule["last_step_no"]),
            "last_status": rule["last_status"],
            "last_iteration_at": rule["last_iteration_at"],
        }

    def is_continuous(self, thread_id: str) -> bool:
        with self.db.transaction() as conn:
            rule = repo_iterations.get_rule(conn, thread_id)
        return rule is not None and str(rule["state"]) in {"active", "paused"}

    def list_rules(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            return [
                {
                    "thread_id": row["thread_id"],
                    "thread_status": row["thread_status"],
                    "thread_title": row["thread_title"],
                    "state": row["state"],
                    "iteration": int(row["iteration"]),
                    "max_iterations": int(row["max_iterations"]),
                    "stop_reason": row["stop_reason"],
                }
                for row in repo_iterations.list_rules(conn, limit=limit)
            ]

    def set_state(
        self, thread_id: str, *, state: str, reason: str = "", actor: str = "user"
    ) -> dict[str, Any]:
        if state not in {"active", "paused", "stopped"}:
            raise ConflictError(f"invalid iteration state: {state!r}")
        with self.db.transaction() as conn:
            if repo_iterations.get_rule(conn, thread_id) is None:
                raise NotFoundError(f"iteration rule not found for thread: {thread_id}")
            repo_iterations.set_state(conn, thread_id, state=state, stop_reason=reason)
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.ITERATION_STOPPED,
                actor=actor,
                payload={"state": state, "reason": reason},
            )
        return self.status(thread_id)

    def converge(
        self, thread_id: str, *, reason: str = "converged", actor: str = "user"
    ) -> dict[str, Any]:
        return self.set_state(thread_id, state="stopped", reason=reason, actor=actor)

    # ------------------------------------------------------------------ engine
    def tick(self) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            candidates = [
                (row["thread_id"], _parse_statuses(str(row["statuses"])), row["current_status"])
                for row in repo_iterations.list_active(conn)
            ]
        results: list[dict[str, Any]] = []
        for thread_id, statuses, current in candidates:
            if current not in statuses:
                continue
            outcome = self._continue(thread_id)
            if outcome is not None:
                results.append(outcome)
        return results

    def _converged(self, conn: Any, rule: Any, thread: Any) -> bool:
        markers = [
            marker.strip()
            for marker in str(rule["convergence_markers"] or "").split(",")
            if marker.strip()
        ]
        if not markers:
            return False
        texts = [str(thread["summary"] or "")]
        texts.extend(repo_messages.latest_contents(conn, str(thread["id"]), limit=10))
        return any(marker in text for marker in markers for text in texts)

    @staticmethod
    def _projected(event: Event | None, field: str, default: int | float) -> int | float:
        if event is None:
            return default
        value = event.payload.get(field)
        return value if isinstance(value, (int, float)) else default

    def _budget_delta(self, conn: Any, thread: Any, rule: Any) -> tuple[int, float, int]:
        exhausted = repo_events.latest_event(
            conn, str(thread["id"]), EventType.BUDGET_EXHAUSTED.value
        )
        used_tokens = int(thread["used_tokens"])
        budget_tokens = int(thread["budget_tokens"])
        projected_tokens = int(self._projected(exhausted, "projected_tokens", 0))
        wanted_tokens = budget_tokens + int(rule["budget_increment_tokens"])
        wanted_tokens = max(wanted_tokens, used_tokens + projected_tokens + 1)
        delta_tokens = max(0, wanted_tokens - budget_tokens)

        increment_usd = float(rule["budget_increment_usd"])
        projected_usd = float(self._projected(exhausted, "projected_usd", 0.0))
        if increment_usd <= 0 and projected_usd <= 0:
            delta_usd = 0.0
        else:
            used_usd = float(thread["used_usd"])
            budget_usd = float(thread["budget_usd"])
            wanted_usd = max(
                budget_usd + increment_usd, used_usd + projected_usd + 1e-9
            )
            delta_usd = max(0.0, wanted_usd - budget_usd)

        max_steps = int(thread["max_steps"])
        step_increment = int(rule["max_steps_increment"])
        delta_steps = (
            max(step_increment, int(thread["last_step_no"]) + 1 - max_steps)
            if max_steps > 0 and step_increment > 0
            else 0
        )
        return delta_tokens, delta_usd, delta_steps

    def _stop(self, conn: Any, thread_id: str, rule: Any, reason: str) -> dict[str, Any]:
        repo_iterations.set_state(conn, thread_id, state="stopped", stop_reason=reason)
        repo_events.append_event(
            conn,
            thread_id=thread_id,
            type=EventType.ITERATION_STOPPED,
            actor="iteration",
            payload={"reason": reason, "iteration": int(rule["iteration"])},
        )
        return {"thread_id": thread_id, "action": "stopped", "reason": reason}

    def _fail(
        self, conn: Any, thread_id: str, rule: Any, reason: str
    ) -> dict[str, Any]:
        failures = int(rule["consecutive_failures"]) + 1
        paused = failures >= int(rule["max_consecutive_failures"])
        repo_iterations.record_failure(
            conn,
            thread_id,
            consecutive_failures=failures,
            stop_reason=reason,
            pause=paused,
        )
        repo_events.append_event(
            conn,
            thread_id=thread_id,
            type=EventType.ITERATION_FAILED,
            actor="iteration",
            payload={"reason": reason, "consecutive_failures": failures, "paused": paused},
        )
        return {
            "thread_id": thread_id,
            "action": "failed",
            "reason": reason,
            "consecutive_failures": failures,
            "paused": paused,
        }

    def _transient_llm_retry(self, conn: Any, thread_id: str) -> bool:
        error = repo_events.latest_event(conn, thread_id, EventType.LLM_ERROR.value)
        claimed = repo_events.latest_event(
            conn, thread_id, EventType.SCHEDULER_CLAIMED.value
        )
        if error is None or (claimed is not None and error.seq <= claimed.seq):
            return False
        return (
            error.payload.get("error_code") == "llm_transient_exhausted"
            and error.payload.get("retryable") is True
        )

    def _continue(self, thread_id: str) -> dict[str, Any] | None:
        with self.db.transaction() as conn:
            rule = repo_iterations.get_rule(conn, thread_id)
            thread = repo_threads.get_thread(conn, thread_id)
            if rule is None or thread is None or rule["state"] != "active":
                return None
            status = str(thread["status"])
            if status not in _parse_statuses(str(rule["statuses"])):
                return None

            iteration = int(rule["iteration"])
            max_iterations = int(rule["max_iterations"])
            if max_iterations > 0 and iteration >= max_iterations:
                return self._stop(conn, thread_id, rule, "max_iterations")
            if self._converged(conn, rule, thread):
                return self._stop(conn, thread_id, rule, "converged")

            delta_tokens, delta_usd, delta_steps = self._budget_delta(conn, thread, rule)
            cap_tokens = int(rule["max_cumulative_tokens"])
            cap_usd = float(rule["max_cumulative_usd"])
            if cap_tokens > 0 and int(rule["cumulative_tokens"]) + delta_tokens > cap_tokens:
                return self._stop(conn, thread_id, rule, "cumulative_tokens")
            if cap_usd > 0 and float(rule["cumulative_usd"]) + delta_usd > cap_usd:
                return self._stop(conn, thread_id, rule, "cumulative_usd")

            if status == "WAITING_APPROVAL" and repo_approvals.list_approvals(
                conn, status="pending", thread_id=thread_id
            ):
                if rule["last_status"] == "WAITING_APPROVAL":
                    return None
                repo_iterations.record_success(
                    conn,
                    thread_id,
                    iteration=iteration + 1,
                    cumulative_tokens=int(rule["cumulative_tokens"]),
                    cumulative_usd=float(rule["cumulative_usd"]),
                    last_step_no=int(thread["last_step_no"]),
                    last_status=status,
                )
                repo_events.append_event(
                    conn,
                    thread_id=thread_id,
                    type=EventType.ITERATION_CONTINUED,
                    actor="iteration",
                    payload={"action": "awaiting_approval", "iteration": iteration + 1},
                )
                return {
                    "thread_id": thread_id,
                    "action": "awaiting_approval",
                    "iteration": iteration + 1,
                }

            transient_llm_retry = status == "SUSPENDED" and self._transient_llm_retry(
                conn, thread_id
            )
            # A controlled model outage is a retry, not evidence of agent stagnation.
            if (
                not transient_llm_retry
                and status != "COMPLETED"
                and iteration > 0
                and int(rule["last_step_no"]) > 0
                and int(thread["last_step_no"]) <= int(rule["last_step_no"])
            ):
                return self._fail(conn, thread_id, rule, "no_progress")

            try:
                if status in {"SUSPENDED", "COMPLETED"}:
                    self.threads.update_budget(
                        thread_id,
                        budget_tokens=int(thread["budget_tokens"]) + delta_tokens
                        if delta_tokens
                        else None,
                        budget_usd=float(thread["budget_usd"]) + delta_usd
                        if delta_usd
                        else None,
                        max_steps=int(thread["max_steps"]) + delta_steps
                        if delta_steps
                        else None,
                        actor="iteration",
                    )
                    if status == "SUSPENDED":
                        self.threads.resume(thread_id, actor="iteration")
                    else:
                        self.threads.transition(
                            thread_id,
                            "iterate",
                            actor="iteration",
                            extra={"iteration": iteration + 1},
                        )
                        self.threads.append_message(
                            thread_id, role="user", content=CONTINUATION_PROMPT
                        )
                        repo_events.append_event(
                            conn,
                            thread_id=thread_id,
                            type=EventType.MESSAGE_APPENDED,
                            actor="iteration",
                            payload={"role": "user", "reason": "iteration_continuation"},
                        )
                elif status == "WAITING_APPROVAL":
                    self.threads.transition(thread_id, "iterate", actor="iteration")
                else:
                    return None
            except LofriError as exc:
                return self._fail(conn, thread_id, rule, f"{type(exc).__name__}: {exc}")

            repo_iterations.record_success(
                conn,
                thread_id,
                iteration=iteration + 1,
                cumulative_tokens=int(rule["cumulative_tokens"]) + delta_tokens,
                cumulative_usd=float(rule["cumulative_usd"]) + delta_usd,
                last_step_no=int(thread["last_step_no"]),
                last_status=status,
            )
            payload = {
                "action": "requeued",
                "from_status": status,
                "iteration": iteration + 1,
                "delta_tokens": delta_tokens,
                "delta_usd": delta_usd,
                "delta_steps": delta_steps,
            }
            if transient_llm_retry:
                payload["transient_llm_retry"] = True
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.ITERATION_CONTINUED,
                actor="iteration",
                payload=payload,
            )
            return {
                "thread_id": thread_id,
                "action": "requeued",
                "from_status": status,
                "iteration": iteration + 1,
            }
