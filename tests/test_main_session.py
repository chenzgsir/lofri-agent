from __future__ import annotations

import json
from pathlib import Path

import pytest

from lofri.llm.client import LLMResponse
from lofri.service.thread_service import ThreadService
from lofri.store.db import Database
from lofri.superagent import SuperagentService
from lofri.superagent.effects import EffectRunner
from lofri.superagent.main_session import MainSession
from lofri.superagent.router import RouterEngine


class _FakeRouterLLM:
    name = "fake"
    model = "fake"

    def __init__(self, candidate_id: str) -> None:
        self.candidate_id = candidate_id

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        del messages, tools
        return LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_route",
                        "type": "function",
                        "function": {
                            "name": "route",
                            "arguments": json.dumps(
                                {
                                    "decisions": [
                                        {
                                            "candidate_id": self.candidate_id,
                                            "kind": "accept",
                                            "reason": "explicit request",
                                        }
                                    ]
                                }
                            ),
                        },
                    }
                ],
            }
        )


class _ScriptedRouterLLM:
    name = "fake"
    model = "fake"

    def __init__(self, candidate_id: str, first_kind: str = "candidate") -> None:
        self.calls = 0
        self.candidate_id = candidate_id
        self.first_kind = first_kind

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        del messages, tools
        self.calls += 1
        if self.calls == 1:
            return LLMResponse(
                message={
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_read",
                            "type": "function",
                            "function": {
                                "name": "read",
                                "arguments": json.dumps(
                                    {
                                        "kind": self.first_kind,
                                        "id": self.candidate_id
                                        if self.first_kind == "candidate"
                                        else "tkt_missing",
                                    }
                                ),
                            },
                        }
                    ],
                }
            )
        return LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_route",
                        "type": "function",
                        "function": {
                            "name": "route",
                            "arguments": json.dumps(
                                {
                                    "decisions": [
                                        {
                                            "candidate_id": self.candidate_id,
                                            "kind": "accept",
                                            "reason": "explicit request",
                                        }
                                    ]
                                }
                            ),
                        },
                    }
                ],
            }
        )


class _NoteThenRouteLLM:
    name = "fake"
    model = "fake"

    def __init__(self, candidate_id: str, ticket_id: str) -> None:
        self.calls = 0
        self.candidate_id = candidate_id
        self.ticket_id = ticket_id

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        del messages, tools
        self.calls += 1
        if self.calls == 1:
            return LLMResponse(
                message={
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_note",
                            "type": "function",
                            "function": {
                                "name": "note",
                                "arguments": json.dumps(
                                    {
                                        "ticket_id": self.ticket_id,
                                        "note": "keep the existing scope",
                                    }
                                ),
                            },
                        }
                    ],
                }
            )
        return LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_route",
                        "type": "function",
                        "function": {
                            "name": "route",
                            "arguments": json.dumps(
                                {
                                    "decisions": [
                                        {
                                            "candidate_id": self.candidate_id,
                                            "kind": "accept",
                                            "reason": "explicit request",
                                        }
                                    ]
                                }
                            ),
                        },
                    }
                ],
            }
        )


@pytest.fixture()
def router(db: Database, service: ThreadService) -> RouterEngine:
    return RouterEngine(db, SuperagentService(db, service))


def _candidate(
    router: RouterEngine, service: ThreadService, tmp_path: Path, index: int = 1
) -> str:
    service.ensure_project("demo", tmp_path / "workspace")
    source_id = router.service.ensure_source("github", "main/repo")
    policy = router.service.create_policy("observe", [])
    router.service.set_source_policy(source_id, policy, allowed=["alice"])
    thread_id = router.service.create_thread(
        source_id, f"main/repo#{index}", "Main session"
    )
    trigger_id = router.service.ingest_trigger(
        thread_id,
        external_id=f"main-{index}",
        kind="issues",
        actor="alice",
        payload={"title": "Implement this", "body": "Please implement it"},
    )["trigger_id"]
    return router.enqueue_candidate(trigger_id, strength="explicit")["candidate_id"]


def test_main_session_routes_explicit_candidate(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    candidate_id = _candidate(router, service, tmp_path)
    llm = _FakeRouterLLM(candidate_id)
    session = MainSession(router.db, router, llm=llm)
    results = session.run_once()
    assert results and results[0]["kind"] == "accept"
    assert results[0]["ticket_id"]
    assert router.list_candidates()[0]["state"] == "decided"
    assert router.list_route_decisions()[0]["kind"] == "accept"
    assert router.service.list_tickets()[0]["id"] == results[0]["ticket_id"]
    messages = router.main_session()["messages"]
    assert any(item["role"] == "assistant" for item in messages)
    assert any(item["role"] == "tool" for item in messages)


def test_main_session_reads_context_before_route(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    candidate_id = _candidate(router, service, tmp_path)
    llm = _ScriptedRouterLLM(candidate_id)
    session = MainSession(router.db, router, llm=llm)
    results = session.run_once()
    assert results and results[0]["kind"] == "accept"
    messages = router.main_session()["messages"]
    assert any(
        item["role"] == "tool"
        and (item.get("payload") or {}).get("tool") == "read"
        for item in messages
    )


def test_main_session_notes_ticket_before_route(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    service.ensure_project("demo", tmp_path / "workspace")
    source_id = router.service.create_source("github", "note/repo")
    policy = router.service.create_policy("observe", [])
    router.service.set_source_policy(source_id, policy, allowed=["alice"])
    thread_id = router.service.create_thread(source_id, "note/repo#1", "Note")
    first = router.service.ingest_trigger(
        thread_id,
        external_id="note-1",
        kind="issues",
        actor="alice",
        payload={"title": "Original", "body": "original work"},
    )["trigger_id"]
    ticket_id = router.service.evaluate(first)["ticket_id"]
    second = router.service.ingest_trigger(
        thread_id,
        external_id="note-2",
        kind="issue_comment",
        actor="alice",
        payload={"title": "Follow-up", "body": "add a note"},
    )["trigger_id"]
    candidate_id = router.enqueue_candidate(second, strength="explicit")["candidate_id"]
    session = MainSession(
        router.db, router, llm=_NoteThenRouteLLM(candidate_id, ticket_id)
    )
    session.run_once()
    detail = router.service.ticket_detail(ticket_id)
    assert any(
        event["type"] == "ticket.note"
        and (event.get("payload") or {}).get("note") == "keep the existing scope"
        for event in detail["events"]
    )


def test_main_session_falls_back_without_llm(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    _candidate_id = _candidate(router, service, tmp_path)
    session = MainSession(router.db, router, llm=None)
    results = session.run_once()
    assert results and results[0]["kind"] == "accept"
    assert router.list_candidates()[0]["state"] == "decided"


class _RecordingRouterLLM:
    name = "fake"
    model = "fake"

    def __init__(self) -> None:
        self.seen: list[list[dict]] = []

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        del tools
        self.seen.append([dict(item) for item in messages])
        card = json.loads(messages[-1]["content"])
        return LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_route",
                        "type": "function",
                        "function": {
                            "name": "route",
                            "arguments": json.dumps(
                                {
                                    "decisions": [
                                        {
                                            "candidate_id": card["candidate"]["id"],
                                            "kind": "accept",
                                            "reason": "explicit request",
                                        }
                                    ]
                                }
                            ),
                        },
                    }
                ],
            }
        )


def test_main_session_replays_history_across_candidates(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    first = _candidate(router, service, tmp_path, index=1)
    llm = _RecordingRouterLLM()
    session = MainSession(router.db, router, llm=llm)
    session.run_once()
    _candidate(router, service, tmp_path, index=2)
    session.run_once()

    assert len(llm.seen) == 2
    replayed = llm.seen[1]
    assert replayed[0]["role"] == "system"
    assert replayed[-1]["role"] == "user"
    assert any(first in str(item.get("content")) for item in replayed[1:-1])
    assert all(item["role"] != "tool" for item in replayed)


def test_main_session_replays_worker_reports_as_untrusted_context(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    first = _candidate(router, service, tmp_path, index=1)
    llm = _RecordingRouterLLM()
    session = MainSession(router.db, router, llm=llm)
    session.run_once()
    candidate = next(item for item in router.list_candidates() if item["id"] == first)
    ticket_id = router.service.evaluate(candidate["trigger_id"])["ticket_id"]
    assignment = router.service.assign_ticket(ticket_id, project_name="demo")
    router.service.report(
        assignment["assignment_id"], kind="ready", summary="documentation updated"
    )
    EffectRunner(router.db, router, launch=lambda _thread_id: None).run_due()
    assert any(
        "Worker report ready: documentation updated" in str(item.get("content"))
        for item in router.main_session()["messages"]
    )

    _candidate(router, service, tmp_path, index=2)
    session.run_once()

    report = "Worker report ready: documentation updated"
    assert len(llm.seen) == 2
    assert any(
        item["role"] == "user" and report in item["content"]
        for item in llm.seen[1]
    )
    assert [item["role"] for item in llm.seen[1]].count("system") == 1


def test_main_session_trims_history_to_char_budget(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    _candidate(router, service, tmp_path, index=1)
    llm = _RecordingRouterLLM()
    session = MainSession(router.db, router, llm=llm, history_char_budget=1)
    session.run_once()
    _candidate(router, service, tmp_path, index=2)
    session.run_once()
    assert len(llm.seen[1]) == 2


def test_candidate_card_carries_recent_decisions(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    _candidate(router, service, tmp_path, index=1)
    llm = _RecordingRouterLLM()
    session = MainSession(router.db, router, llm=llm)
    session.run_once()
    _candidate(router, service, tmp_path, index=2)
    session.run_once()
    card = json.loads(llm.seen[1][-1]["content"])
    assert card["recent_decisions"]
    assert card["recent_decisions"][0]["kind"] == "accept"
