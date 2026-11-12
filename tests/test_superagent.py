from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from lofri.errors import ConflictError, IllegalTransition, NotFoundError
from lofri.llm.client import LLMResponse
from lofri.service.thread_service import ThreadService
from lofri.store.db import Database
from lofri.superagent import (
    AssignmentState,
    KeywordAssessor,
    LLMAssessor,
    SuperagentService,
    TicketStage,
    TicketState,
)
from lofri.superagent.state import (
    ReportKind,
    assignment_transition,
    report_effect,
    ticket_transition,
)


@pytest.fixture()
def sa(db: Database, service: ThreadService) -> SuperagentService:
    return SuperagentService(db, service)


def _seed(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> tuple[str, str, str]:
    service.ensure_project("demo", tmp_path / "workspace")
    sa.create_policy(mode="observe", rules=[])
    source_id = sa.create_source("github", "owner/repo")
    thread_id = sa.create_thread(source_id, "owner/repo#1", "Issue #1")
    trigger_id = sa.ingest_trigger(
        thread_id,
        external_id="evt-1",
        kind="issue",
        actor="alice",
        payload={"title": "Fix the bug"},
    )["trigger_id"]
    return source_id, thread_id, trigger_id


def test_migration_creates_superagent_tables(db: Database) -> None:
    names = db.table_names()
    for name in (
        "sa_sources",
        "sa_triggers",
        "sa_threads",
        "sa_evals",
        "sa_decisions",
        "sa_mandates",
        "sa_tickets",
        "sa_subscriptions",
        "sa_assignments",
        "sa_reports",
    ):
        assert name in names


def test_trigger_to_ticket_to_assignment_and_ready(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _source, thread_id, trigger_id = _seed(sa, service, tmp_path)
    result = sa.evaluate(trigger_id, decision="accept", strength="explicit")
    ticket_id = result["ticket_id"]
    assert ticket_id is not None

    ticket = sa.get_ticket(ticket_id)
    assert ticket["state"] == TicketState.OPEN.value
    assert ticket["stage"] == TicketStage.WORKING_QUEUED.value

    assignment = sa.assign_ticket(ticket_id, project_name="demo")
    assert assignment["state"] == AssignmentState.RUNNING.value
    executor = service.get_thread(assignment["executor_thread_id"])
    assert executor is not None
    assert executor["project_name"] == "demo"

    progress = sa.report(assignment["assignment_id"], kind="progress", summary="working")
    assert progress["ticket_state"] == TicketState.OPEN.value
    assert progress["stage"] == TicketStage.WORKING.value

    ready = sa.report(
        assignment["assignment_id"], kind="ready", summary="done"
    )
    assert ready["ticket_state"] == TicketState.ENDED.value
    assert ready["outcome"] == "completed"

    detail = sa.ticket_detail(ticket_id)
    assert detail["ticket"]["state"] == TicketState.ENDED.value
    assert detail["assignments"][0]["state"] == AssignmentState.ENDED.value
    assert detail["subscriptions"][0]["thread_id"] == thread_id
    assert len(detail["reports"]) == 2


def test_reply_ticket_uses_source_channel(
    sa: SuperagentService,
    service: ThreadService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_id = sa.create_source(
        "github",
        "owner/reply",
        {"repo": "owner/reply", "channel_dry_run": True},
    )
    thread_id = sa.create_thread(source_id, "owner/reply#7", "Reply #7")
    trigger_id = sa.ingest_trigger(
        thread_id,
        external_id="reply-1",
        kind="issues",
        actor="alice",
        payload={
            "title": "Reply",
            "repo": "owner/reply",
            "number": 7,
            "body": "please reply",
        },
    )["trigger_id"]
    ticket_id = sa.evaluate(trigger_id)["ticket_id"]
    calls: list[dict] = []

    def fake_comment(**kwargs):
        calls.append(kwargs)
        return {"ok": True, "dry_run": True}

    monkeypatch.setattr("lofri.superagent.service.add_issue_comment", fake_comment)
    outbound = sa.reply_ticket(ticket_id, "Router result")
    assert outbound["status"] == "dry_run"
    assert calls and calls[0]["repo"] == "owner/reply"
    assert calls[0]["issue_number"] == 7
    assert calls[0]["dry_run"] is True
    assert sa.list_outbound(ticket_id)[0]["id"] == outbound["id"]


def test_report_executor_blocks_unexpected_workspace_file(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    workspace = tmp_path / "audit-workspace"
    service.ensure_project("audit", workspace)
    subprocess.run(["git", "init", "-q", str(workspace)], check=True)
    source_id = sa.create_source("github", "audit/repo")
    thread_id = sa.create_thread(source_id, "audit/repo#1", "Audit")
    trigger_id = sa.ingest_trigger(
        thread_id,
        external_id="audit-1",
        kind="issues",
        actor="alice",
        payload={
            "title": "Create docs/expected.md",
            "body": (
                "Create docs/expected.md containing exactly ok. "
                "Do not modify any other file."
            ),
        },
    )["trigger_id"]
    ticket_id = sa.evaluate(trigger_id)["ticket_id"]
    assignment = sa.assign_ticket(ticket_id, project_name="audit")
    (workspace / "unexpected.md").write_text("extra", encoding="utf-8")
    sa.report_executor(
        str(assignment["executor_thread_id"]), "COMPLETED", "done"
    )
    detail = sa.ticket_detail(ticket_id)
    assert detail["reports"][-1]["kind"] == "blocked"
    assert detail["ticket"]["stage"] == "person/answer"
    assert detail["attentions"] and detail["attentions"][0]["status"] == "open"


def test_trigger_ingest_is_idempotent(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _source, thread_id, trigger_id = _seed(sa, service, tmp_path)
    again = sa.ingest_trigger(
        thread_id, external_id="evt-1", kind="issue", actor="alice"
    )
    assert again["trigger_id"] == trigger_id
    assert again["created"] is False
    assert len(sa.list_triggers(thread_id)) == 1


def test_accepting_same_trigger_twice_returns_one_ticket(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _source, _thread_id, trigger_id = _seed(sa, service, tmp_path)
    first = sa.evaluate(trigger_id, decision="accept", strength="explicit")
    second = sa.evaluate(trigger_id, decision="accept", strength="explicit")
    assert first["ticket_id"] == second["ticket_id"]
    assert len(sa.list_tickets()) == 1


def test_assignment_creation_failure_does_not_leave_pending_assignment(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _source, _thread_id, trigger_id = _seed(sa, service, tmp_path)
    ticket_id = sa.evaluate(trigger_id)["ticket_id"]
    with pytest.raises(NotFoundError):
        sa.assign_ticket(ticket_id, project_name="missing-project")
    detail = sa.ticket_detail(ticket_id)
    assert detail["assignments"][0]["state"] == AssignmentState.ENDED.value
    retry = sa.assign_ticket(ticket_id, project_name="demo")
    assert retry["state"] == AssignmentState.RUNNING.value


def test_stop_decision_does_not_create_ticket(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _source, _thread_id, trigger_id = _seed(sa, service, tmp_path)
    result = sa.evaluate(trigger_id, decision="stop", strength="explicit")
    assert result["ticket_id"] is None
    assert sa.list_tickets() == []


def test_blocked_report_keeps_ticket_open(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _source, _thread_id, trigger_id = _seed(sa, service, tmp_path)
    ticket_id = sa.evaluate(trigger_id)["ticket_id"]
    assignment = sa.assign_ticket(ticket_id, project_name="demo")
    blocked = sa.report(
        assignment["assignment_id"], kind="blocked", summary="need access"
    )
    assert blocked["ticket_state"] == TicketState.OPEN.value
    assert blocked["stage"] == TicketStage.PERSON_BLOCKED.value
    detail = sa.ticket_detail(ticket_id)
    assert detail["assignments"][0]["state"] == AssignmentState.ENDED.value


def test_ended_ticket_can_resume_and_assign_again(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _source, thread_id, trigger_id = _seed(sa, service, tmp_path)
    ticket_id = sa.evaluate(trigger_id)["ticket_id"]
    first = sa.assign_ticket(ticket_id, project_name="demo")
    sa.report(first["assignment_id"], kind="ready", summary="done")
    assert sa.get_ticket(ticket_id)["state"] == TicketState.ENDED.value

    sa.ingest_trigger(
        thread_id,
        external_id="evt-2",
        kind="comment",
        actor="bob",
        payload={"title": "Follow-up"},
    )
    resumed = sa.resume_ticket(ticket_id)
    assert resumed["state"] == TicketState.OPEN.value
    assert resumed["stage"] == TicketStage.WORKING_QUEUED.value

    second = sa.assign_ticket(ticket_id, project_name="demo")
    assert second["executor_thread_id"] != first["executor_thread_id"]
    assert len(sa.ticket_detail(ticket_id)["assignments"]) == 2


def test_retry_after_blocked_creates_new_assignment(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _source, _thread_id, trigger_id = _seed(sa, service, tmp_path)
    ticket_id = sa.evaluate(trigger_id)["ticket_id"]
    first = sa.assign_ticket(ticket_id, project_name="demo")
    sa.report(first["assignment_id"], kind="blocked", summary="need access")
    assert sa.get_ticket(ticket_id)["stage"] == TicketStage.PERSON_BLOCKED.value
    retried = sa.retry_ticket(ticket_id)
    assert retried["assignment_id"] != first["assignment_id"]
    assert sa.get_ticket(ticket_id)["stage"] == TicketStage.WORKING.value


def test_recover_running_assignment_keeps_ticket_retryable(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _source, _thread_id, trigger_id = _seed(sa, service, tmp_path)
    ticket_id = sa.evaluate(trigger_id)["ticket_id"]
    assignment = sa.assign_ticket(ticket_id, project_name="demo")
    recovered = sa.recover_assignments()
    assert recovered == [assignment["assignment_id"]]
    ticket = sa.get_ticket(ticket_id)
    assert ticket["state"] == TicketState.OPEN.value
    assert ticket["stage"] == TicketStage.PERSON_FAILED.value
    detail = sa.ticket_detail(ticket_id)
    assert detail["assignments"][0]["state"] == AssignmentState.ENDED.value
    retried = sa.retry_ticket(ticket_id)
    assert retried["state"] == AssignmentState.RUNNING.value


def test_assignment_goal_includes_trigger_body_and_acceptance(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    service.ensure_project("demo", tmp_path / "workspace")
    source_id = sa.create_source("github", "owner/goal")
    sa.create_policy("observe", [])
    thread_id = sa.create_thread(source_id, "owner/goal#1", "Goal ticket")
    trigger_id = sa.ingest_trigger(
        thread_id,
        external_id="goal-1",
        kind="issues",
        actor="alice",
        payload={
            "title": "Goal ticket",
            "body": "Add the health check endpoint",
            "acceptance": "GET /health returns 200",
        },
    )["trigger_id"]
    ticket_id = sa.evaluate(trigger_id)["ticket_id"]
    assignment = sa.assign_ticket(ticket_id, project_name="demo")
    messages = service.list_messages(assignment["executor_thread_id"])
    goal = str(messages[0]["content"])
    assert "Add the health check endpoint" in goal
    assert "GET /health returns 200" in goal
    assert "Requirement:" in goal
    assert "Acceptance criteria:" in goal


def test_attention_answer_returns_ticket_to_queue(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _source, _thread_id, trigger_id = _seed(sa, service, tmp_path)
    ticket_id = sa.evaluate(trigger_id)["ticket_id"]
    assignment = sa.assign_ticket(ticket_id, project_name="demo")
    reported = sa.report(
        assignment["assignment_id"],
        kind="blocked",
        summary="need a decision",
        question="Use MySQL or Postgres?",
    )
    attention_id = reported["attention_id"]
    assert attention_id is not None
    assert sa.get_ticket(ticket_id)["stage"] == TicketStage.PERSON_ANSWER.value
    answered = sa.answer_attention(attention_id, answer="Postgres", actor="alice")
    assert answered["status"] == "answered"
    assert sa.get_ticket(ticket_id)["stage"] == TicketStage.WORKING_QUEUED.value


def test_illegal_state_transitions_are_rejected() -> None:
    with pytest.raises(IllegalTransition):
        ticket_transition(TicketState.ENDED, "complete")
    with pytest.raises(IllegalTransition):
        assignment_transition(AssignmentState.ENDED, "end")
    stage, outcome, ends = report_effect(ReportKind.READY)
    assert stage is TicketStage.ENDED
    assert outcome == "completed"
    assert ends is True


class _FakeLLM:
    name = "fake"
    model = "fake"

    def __init__(self, content: str = '{"matched_rules": ["fix-login"]}') -> None:
        self.content = content

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        del messages, tools
        return LLMResponse(message={"role": "assistant", "content": self.content})


class _BrokenLLM:
    name = "broken"
    model = "broken"

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        del messages, tools
        raise RuntimeError("provider down")


def test_llm_assessor_filters_unknown_rule_ids() -> None:
    rules = [{"id": "fix-login", "keywords": ["login"]}, {"id": "docs"}]
    assessor = LLMAssessor(_FakeLLM('{"matched_rules": ["fix-login", "invented"]}'))
    assert assessor.assess(rules, "please fix login") == ["fix-login"]


def test_llm_assessor_falls_back_to_keywords_on_failure() -> None:
    rules = [{"id": "fix-login", "keywords": ["login"]}]
    assessor = LLMAssessor(_BrokenLLM(), fallback=KeywordAssessor())
    assert assessor.assess(rules, "please fix login") == ["fix-login"]


def _seed_inferred(
    sa: SuperagentService, service: ThreadService, tmp_path: Path, mode: str
) -> tuple[str, str]:
    service.ensure_project("demo", tmp_path / "workspace")
    source_id = sa.create_source("github", "owner/inferred")
    policy = sa.create_policy(
        mode, [{"id": "fix-login", "keywords": ["login"]}]
    )
    sa.set_source_policy(
        source_id,
        policy,
        allowed=[],
        admission={"unlisted": "inferred"},
    )
    thread_id = sa.create_thread(source_id, "owner/inferred#1", "Login bug")
    trigger_id = sa.ingest_trigger(
        thread_id,
        external_id="inferred-1",
        kind="issue",
        actor="bob",
        payload={"title": "Login bug", "body": "please fix login"},
    )["trigger_id"]
    return thread_id, trigger_id


def test_inferred_candidate_observe_records_would_accept(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _thread, trigger_id = _seed_inferred(sa, service, tmp_path, "observe")
    result = sa.evaluate_with_policy(trigger_id)
    assert result["decision"] == "ignore"
    assert result["strength"] == "inferred"
    assert result["ticket_id"] is None
    assert "would accept" in result["reason"]
    assert result["matched_rules"] == ["fix-login"]
    assert sa.list_tickets() == []


def test_inferred_candidate_off_ignores(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _thread, trigger_id = _seed_inferred(sa, service, tmp_path, "off")
    result = sa.evaluate_with_policy(trigger_id)
    assert result["decision"] == "ignore"
    assert result["ticket_id"] is None
    assert "mode off" in result["reason"]


def test_inferred_candidate_auto_accepts_and_resume_revalidates(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _thread, trigger_id = _seed_inferred(sa, service, tmp_path, "auto")
    result = sa.evaluate_with_policy(trigger_id)
    assert result["decision"] == "accept"
    assert result["strength"] == "inferred"
    ticket_id = result["ticket_id"]
    assert ticket_id is not None
    assert result["matched_rules"] == ["fix-login"]
    assignment = sa.assign_ticket(ticket_id, project_name="demo")
    sa.report(assignment["assignment_id"], kind="ready", summary="done")

    sa.create_policy("observe", [{"id": "fix-login", "keywords": ["login"]}])
    with pytest.raises(ConflictError, match="mandate no longer valid"):
        sa.resume_ticket(ticket_id)
