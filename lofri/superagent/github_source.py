"""GitHub Source intake: turn Issue/PR comment webhooks into Superagent Triggers.

P2 scope: explicit allowlist only. A matching Source with a configured repo
creates a Trigger; an allowlisted actor is accepted as an explicit request and
gets a Ticket + Assignment (Executor Session). The reply is dry-run by default
so tests and local setups never comment on a real repository by accident.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from lofri.errors import LofriError
from lofri.github import GitHubError, add_issue_comment
from lofri.service.thread_service import ThreadService
from lofri.superagent.main_session import MainSession
from lofri.superagent.router import RouterEngine
from lofri.superagent.service import SuperagentService
from lofri.worktree import create_worktree

_ACTIONS = {
    "issues": {"opened", "reopened", "edited"},
    "issue_comment": {"created"},
    "pull_request": {"opened", "closed", "reopened"},
    "pull_request_review_comment": {"created", "edited"},
    "pull_request_review": {"submitted", "edited"},
}


def _handle_pull_request(
    service: SuperagentService, payload: dict[str, Any]
) -> dict[str, Any]:
    """PR lifecycle owns the end of a Ticket: merged/closed ends it, ready does not."""
    action = str(payload.get("action") or "")
    pull = payload.get("pull_request") or {}
    number = pull.get("number") if isinstance(pull, dict) else None
    repo_name = str((payload.get("repository") or {}).get("full_name") or "")
    if not isinstance(number, int) or not repo_name:
        return {"ok": True, "ignored": "pull request number missing"}
    result = service.record_pr_event(
        repo_name, number, action=action, merged=bool(pull.get("merged"))
    )
    return {
        "ok": True,
        "repo": repo_name,
        "number": number,
        "action": action,
        "pull_request": result,
    }


def _issue_fields(
    payload: dict[str, Any], event: str
) -> tuple[dict[str, Any], str, str, str, str] | None:
    action = str(payload.get("action", ""))
    if action not in _ACTIONS.get(event, set()):
        return None
    if event in {"pull_request_review_comment", "pull_request_review"}:
        pull = payload.get("pull_request") or {}
        if not isinstance(pull, dict) or not isinstance(pull.get("number"), int):
            return None
        number = int(pull["number"])
        title = str(pull.get("title") or f"PR #{number}")
        if event == "pull_request_review_comment":
            comment = payload.get("comment") or {}
            user = comment.get("user") or {}
            body = str(comment.get("body") or "")
            external = f"review-comment:{comment.get('id')}"
        else:
            review = payload.get("review") or {}
            user = review.get("user") or {}
            body = str(review.get("body") or "")
            external = f"review:{review.get('id')}"
        actor = str(user.get("login") or "")
        issue = {
            "number": number,
            "title": title,
            "html_url": pull.get("html_url"),
            "body": body,
        }
        return issue, actor, body, title, external

    issue = payload.get("issue") or {}
    if not isinstance(issue, dict) or not isinstance(issue.get("number"), int):
        return None
    actor = ""
    body = str(issue.get("body") or "")
    if event == "issue_comment":
        comment = payload.get("comment") or {}
        if not isinstance(comment, dict):
            return None
        user = comment.get("user") or {}
        actor = str(user.get("login") or "")
        body = str(comment.get("body") or "")
        external = f"comment:{comment.get('id')}"
    else:
        user = issue.get("user") or {}
        actor = str(user.get("login") or "")
        external = f"issue:{issue.get('id')}"
    title = str(issue.get("title") or f"#{issue['number']}")
    return issue, actor, body, title, external


def _resolve_project(
    threads: ThreadService,
    config: dict[str, Any],
    repo: str,
    ticket_id: str,
) -> str:
    """Use a configured project, or create an isolated worktree project per ticket."""
    root = config.get("worktree_root")
    workspace = config.get("repo_workspace")
    if root and workspace:
        target = Path(str(root)) / ticket_id
        branch = f"{config.get('branch_prefix', 'ticket/')}{ticket_id}"
        create_worktree(str(workspace), branch=branch, target=target)
        project_name = f"ticket-{ticket_id}"
        threads.ensure_project(project_name, target)
        return project_name
    project_name = str(config.get("project") or "")
    if project_name:
        return project_name
    project = threads.find_project_by_github_repo(repo)
    return str(project["name"]) if project is not None else ""


def _existing_project(
    service: SuperagentService, threads: ThreadService, ticket_id: str
) -> str:
    """Reuse the project/worktree of the Ticket's latest Executor Session."""
    for assignment in reversed(service.ticket_detail(ticket_id)["assignments"]):
        thread_id = assignment.get("executor_thread_id")
        if not thread_id:
            continue
        thread = threads.get_thread(str(thread_id))
        if thread is not None:
            return str(thread["project_name"])
    return ""


def handle_github_event(
    service: SuperagentService,
    threads: ThreadService,
    source: dict[str, Any],
    payload: dict[str, Any],
    *,
    event: str,
    delivery_id: str = "",
    main_session: MainSession | None = None,
) -> dict[str, Any]:
    """Process one GitHub webhook for a Superagent Source instance."""
    if event not in _ACTIONS:
        return {"ok": True, "ignored": f"event:{event}"}
    config = source.get("config") or {}
    repo = str((payload.get("repository") or {}).get("full_name") or "")
    if not repo or config.get("repo") != repo:
        return {"ok": True, "ignored": "source repo mismatch", "repo": repo}

    if event == "pull_request":
        return _handle_pull_request(service, payload)

    fields = _issue_fields(payload, event)
    if fields is None:
        return {"ok": True, "ignored": f"action:{payload.get('action')}"}
    issue, actor, body, title, external = fields
    number = int(issue["number"])
    external_key = f"{repo}#{number}"

    source_id = str(source["id"])
    thread_id = service.create_thread(source_id, external_key, title)
    ingested = service.ingest_trigger(
        thread_id,
        external_id=delivery_id or f"{repo}:{event}:{external}",
        kind=event,
        actor=actor,
        payload={
            "title": title,
            "body": body,
            "number": number,
            "repo": repo,
            "event": event,
            "action": payload.get("action"),
            "url": issue.get("html_url"),
        },
    )
    trigger_id = str(ingested["trigger_id"])

    # A repeated delivery must be a pure read: never resume an ended Ticket or
    # create another Assignment just because the webhook was delivered twice.
    if not ingested.get("created", True):
        duplicate_ticket = service.ticket_for_thread(thread_id)
        return {
            "ok": True,
            "duplicate": True,
            "repo": repo,
            "number": number,
            "actor": actor,
            "thread_id": thread_id,
            "trigger_id": trigger_id,
            "ticket_id": str(duplicate_ticket["id"]) if duplicate_ticket else None,
            "assignment": None,
        }

    existing_ticket = service.ticket_for_thread(thread_id)
    follow_up = existing_ticket is not None
    ticket_id: str
    if existing_ticket is not None:
        # Ingestion already fanned the Trigger out to the subscribed Ticket as an
        # Input (and resumed it when a human follow-up arrived after it ended).
        ticket_id = str(existing_ticket["id"])
    else:
        router = RouterEngine(service.db, service)
        try:
            candidate_priority = max(
                0, min(100, int(config.get("candidate_priority") or 0))
            )
        except (TypeError, ValueError):
            candidate_priority = 0
        strength, gate_reason = service.gate_strength(trigger_id)
        if strength is None:
            return {
                "ok": True,
                "ignored": gate_reason,
                "actor": actor,
                "trigger_id": trigger_id,
                "thread_id": thread_id,
            }
        candidate = router.enqueue_candidate(
            trigger_id, strength=strength, priority=candidate_priority
        )
        if main_session is not None:
            routed = main_session.decide_candidate(str(candidate["candidate_id"]))
        else:
            routed = router.auto_route(str(candidate["candidate_id"]))
        accepted_ticket = routed.get("ticket_id")
        if routed["kind"] != "accept" or not accepted_ticket:
            return {
                "ok": True,
                "ignored": routed.get("reason") or "router did not accept",
                "route": routed,
                "actor": actor,
                "trigger_id": trigger_id,
                "thread_id": thread_id,
            }
        ticket_id = str(accepted_ticket)

    if existing_ticket is not None:
        project_name = _existing_project(service, threads, ticket_id)
    else:
        project_name = _resolve_project(threads, config, repo, ticket_id)

    assignment: dict[str, Any] | None = None
    assignment_error: str | None = None
    if project_name and config.get("auto_assign", True):
        assignments = service.ticket_detail(str(ticket_id))["assignments"]
        if not any(item["state"] in {"pending", "running"} for item in assignments):
            try:
                assignment = service.assign_ticket(
                    str(ticket_id), project_name=project_name, actor="github-source"
                )
            except LofriError as exc:
                # The service already ended the Assignment and logged
                # system.problem; a 500 here would only make GitHub redeliver.
                assignment_error = str(exc)

    channel_result: dict[str, Any] | None = None
    if config.get("reply", True):
        dry_run = bool(config.get("channel_dry_run", True))
        if follow_up:
            reply = (
                f"Follow-up attached to Superagent ticket `{ticket_id}` "
                f"(from {actor or 'someone'})."
            )
        else:
            reply = (
                f"Received as a Superagent ticket `{ticket_id}` "
                f"(made from {actor or 'someone'})."
            )
        try:
            channel_result = add_issue_comment(
                repo=repo,
                issue_number=number,
                body=reply,
                dry_run=dry_run,
            )
        except GitHubError as exc:
            channel_result = {"ok": False, "error": str(exc)}

    return {
        "ok": True,
        "repo": repo,
        "number": number,
        "actor": actor,
        "thread_id": thread_id,
        "trigger_id": trigger_id,
        "ticket_id": ticket_id,
        "follow_up": follow_up,
        "assignment": assignment,
        "assignment_error": assignment_error,
        "channel": channel_result,
    }
