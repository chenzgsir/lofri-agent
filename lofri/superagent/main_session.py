"""Persistent Main Session / Router loop (P7.3).

Explicit candidates are decided by a model through the same narrow surface as
DSH's main session: a candidate card plus a `route` tool. Inferred candidates
stay on the deterministic/LLM-assessor Eval path so a router cannot accept
proactive work outside the policy.

The Main Session is persisted in `sa_main_sessions` / `sa_main_messages`; it is
not a generic chat endpoint. The loop decides queued candidates, records route
decisions, and falls back to the existing `auto_route` path when no model or no
valid tool call is available.
"""

from __future__ import annotations

import json
from typing import Any

from lofri.errors import NotFoundError
from lofri.llm.client import LLMClient
from lofri.store import repo_router as repo
from lofri.superagent.router import RouterEngine

ROUTER_SYSTEM = (
    "You are the Main Session (Router) of a ticket system. Decide queued "
    "candidates only. Use route with one item per candidate and kind "
    "accept, attach, stop or ignore. Use read to inspect a ticket, thread or "
    "candidate when context is missing. Use note for routing constraints and "
    "reply only when a human-facing update is required. Accept explicit requests as new tickets; "
    "do not invent implementation plans or requirements. Ignore discussion "
    "that asks for no work. An inferred candidate must not be accepted here; "
    "it is assessed by Eval. Keep replies short. If no candidate needs a "
    "decision, answer DONE."
)

READ_TOOL = {
    "type": "function",
    "function": {
        "name": "read",
        "description": "Read one ticket, thread or candidate resource.",
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["ticket", "thread", "candidate"],
                },
                "id": {"type": "string"},
            },
            "required": ["kind", "id"],
        },
    },
}

NOTE_TOOL = {
    "type": "function",
    "function": {
        "name": "note",
        "description": "Append a short routing note or explicit human constraint to a ticket.",
        "parameters": {
            "type": "object",
            "properties": {
                "ticket_id": {"type": "string"},
                "note": {"type": "string", "maxLength": 500},
            },
            "required": ["ticket_id", "note"],
        },
    },
}

REPLY_TOOL = {
    "type": "function",
    "function": {
        "name": "reply",
        "description": "Reply through the ticket's Source channel; dry-run by default.",
        "parameters": {
            "type": "object",
            "properties": {
                "ticket_id": {"type": "string"},
                "body": {"type": "string", "maxLength": 2000},
            },
            "required": ["ticket_id", "body"],
        },
    },
}

ROUTE_TOOL = {
    "type": "function",
    "function": {
        "name": "route",
        "description": "Record routing decisions for explicit candidates.",
        "parameters": {
            "type": "object",
            "properties": {
                "decisions": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 20,
                    "items": {
                        "type": "object",
                        "properties": {
                            "candidate_id": {"type": "string"},
                            "kind": {
                                "type": "string",
                                "enum": ["accept", "attach", "stop", "ignore"],
                            },
                            "ticket_id": {"type": "string"},
                            "reason": {"type": "string"},
                            "note": {"type": "string"},
                        },
                        "required": ["candidate_id", "kind"],
                    },
                }
            },
            "required": ["decisions"],
        },
    },
}


class MainSession:
    def __init__(
        self,
        db: Any,
        router: RouterEngine,
        *,
        llm: LLMClient | None = None,
        history_limit: int = 40,
        history_char_budget: int = 12000,
    ) -> None:
        self.db = db
        self.router = router
        self.llm = llm
        self.history_limit = history_limit
        self.history_char_budget = history_char_budget

    def _history(self, session_id: str) -> list[dict[str, Any]]:
        """Replay persisted turns under a context budget.

        Tool rows are not replayed: a tool message is only valid next to the
        assistant tool_calls that produced it, and those ids are not persisted.
        Their outcome reaches the model through ``recent_decisions`` instead.
        """
        replay: list[dict[str, Any]] = []
        for row in repo.list_main_messages(self.db.conn, session_id, limit=200):
            role = str(row["role"])
            payload = json.loads(row["payload_json"] or "{}")
            worker_report = role == "system" and payload.get("kind") == "worker_report"
            if role not in {"user", "assistant"} and not worker_report:
                continue
            # Worker-controlled reports are context, never system instructions.
            if worker_report:
                role = "user"
            content = str(row["content"] or "")
            if not content:
                calls = payload.get("tool_calls") or []
                if not calls:
                    continue
                content = json.dumps(calls, ensure_ascii=False, default=str)
            replay.append({"role": role, "content": content[:2000]})
        replay = replay[-self.history_limit :]
        kept: list[dict[str, Any]] = []
        total = 0
        for index, message in enumerate(reversed(replay)):
            total += len(message["content"])
            if index > 0 and total > self.history_char_budget:
                break
            kept.append(message)
        kept.reverse()
        return kept

    def run_once(self, *, max_candidates: int = 10) -> list[dict[str, Any]]:
        candidates = self.router.list_candidates(state="queued", limit=max_candidates)
        results: list[dict[str, Any]] = []
        for candidate in candidates:
            results.append(self.decide_candidate(str(candidate["id"])))
        return results

    def decide_candidate(self, candidate_id: str) -> dict[str, Any]:
        candidate = next(
            (
                item
                for item in self.router.list_candidates(limit=1000)
                if item["id"] == candidate_id
            ),
            None,
        )
        if candidate is None:
            raise ValueError(f"candidate not found: {candidate_id}")
        if candidate.get("state") == "decided":
            return self.router.auto_route(candidate_id)
        if candidate.get("strength") != "explicit":
            return self.router.auto_route(candidate_id)
        try:
            delivered = self.router.deliver_candidate(candidate_id)
        except Exception:
            delivered = candidate
        card = self.router.candidate_card(candidate_id)
        session = self.router.ensure_main_session()
        return self._decide(session, delivered, card)

    def _decide(
        self, session: dict[str, Any], candidate: dict[str, Any], card: dict[str, Any]
    ) -> dict[str, Any]:
        if self.llm is None:
            return self.router.auto_route(str(candidate["id"]))
        card_text = json.dumps(
            {
                "candidate": card["candidate"],
                "title": card["title"],
                "text": card["text"],
                "thread": card["thread"],
                "existing_tickets": self.router.service.list_tickets(limit=20),
                "recent_decisions": self.router.list_route_decisions(limit=10),
            },
            ensure_ascii=False,
            default=str,
        )
        repo.append_main_message(
            self.db.conn,
            session_id=str(session["id"]),
            role="user",
            content=card_text,
            payload={"kind": "candidate", "candidate_id": candidate["id"]},
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": ROUTER_SYSTEM},
            *self._history(str(session["id"])),
        ]
        for _ in range(4):
            try:
                response = self.llm.chat(
                    messages, [ROUTE_TOOL, READ_TOOL, NOTE_TOOL, REPLY_TOOL]
                )
            except Exception:
                return self.router.auto_route(str(candidate["id"]))
            message = dict(response.message)
            if not message.get("role"):
                message["role"] = "assistant"
            calls = message.get("tool_calls") or []
            repo.append_main_message(
                self.db.conn,
                session_id=str(session["id"]),
                role="assistant",
                content=message.get("content"),
                payload={"tool_calls": calls},
            )
            messages.append(message)
            if not calls:
                break
            for call in calls:
                function = call.get("function") or {}
                name = function.get("name")
                if name == "read":
                    try:
                        args = json.loads(function.get("arguments") or "{}")
                        resource = self._read_resource(
                            str(args.get("kind") or ""),
                            str(args.get("id") or ""),
                        )
                    except (ValueError, TypeError, KeyError) as exc:
                        resource = {"error": str(exc)}
                    content = json.dumps(
                        resource, ensure_ascii=False, default=str
                    )[:6000]
                    tool_message = {
                        "role": "tool",
                        "tool_call_id": call.get("id"),
                        "content": content,
                    }
                    messages.append(tool_message)
                    repo.append_main_message(
                        self.db.conn,
                        session_id=str(session["id"]),
                        role="tool",
                        content=content,
                        payload={"tool": "read"},
                    )
                    continue
                if name == "note":
                    try:
                        args = json.loads(function.get("arguments") or "{}")
                        ticket = self.router.service.note_ticket(
                            str(args.get("ticket_id") or ""),
                            str(args.get("note") or ""),
                            actor="router",
                        )
                        result = {"ok": True, "ticket_id": ticket["id"]}
                    except (ValueError, TypeError, KeyError, NotFoundError) as exc:
                        result = {"error": str(exc)}
                    content = json.dumps(result, ensure_ascii=False, default=str)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.get("id"),
                            "content": content,
                        }
                    )
                    repo.append_main_message(
                        self.db.conn,
                        session_id=str(session["id"]),
                        role="tool",
                        content=content,
                        payload={"tool": "note"},
                    )
                    continue
                if name == "reply":
                    try:
                        args = json.loads(function.get("arguments") or "{}")
                        outbound = self.router.service.reply_ticket(
                            str(args.get("ticket_id") or ""),
                            str(args.get("body") or ""),
                            actor="router",
                        )
                        result = {
                            "ok": True,
                            "outbound_id": outbound["id"],
                            "status": outbound["status"],
                        }
                    except (ValueError, TypeError, KeyError, NotFoundError) as exc:
                        result = {"error": str(exc)}
                    content = json.dumps(result, ensure_ascii=False, default=str)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.get("id"),
                            "content": content,
                        }
                    )
                    repo.append_main_message(
                        self.db.conn,
                        session_id=str(session["id"]),
                        role="tool",
                        content=content,
                        payload={"tool": "reply"},
                    )
                    continue
                if name != "route":
                    continue
                try:
                    args = json.loads(function.get("arguments") or "{}")
                    decisions = args.get("decisions") or []
                    normalized = [
                        dict(
                            item,
                            candidate_id=item.get("candidate_id")
                            or candidate["id"],
                        )
                        for item in decisions
                    ]
                    routed = self.router.route_batch(normalized)
                    repo.append_main_message(
                        self.db.conn,
                        session_id=str(session["id"]),
                        role="tool",
                        content=json.dumps(routed, ensure_ascii=False, default=str),
                        payload={"tool": "route"},
                    )
                    results = [item for item in routed if not item.get("refused")]
                    if results:
                        return results[0]
                except (ValueError, TypeError, KeyError):
                    continue
        return self.router.auto_route(str(candidate["id"]))

    def _read_resource(self, kind: str, resource_id: str) -> Any:
        if not resource_id:
            raise ValueError("read requires id")
        if kind == "ticket":
            return self.router.service.ticket_detail(resource_id)
        if kind == "candidate":
            return self.router.candidate_card(resource_id)
        if kind == "thread":
            thread = self.router.service.get_thread(resource_id)
            messages = self.router.service.threads.list_messages(resource_id)
            return {"thread": thread, "messages": messages[-40:]}
        raise ValueError(f"unsupported read kind: {kind}")
