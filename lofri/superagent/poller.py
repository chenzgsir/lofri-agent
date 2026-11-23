"""Source polling: the proactive intake path when no webhook is configured.

Polling feeds the same intake as webhooks (``handle_github_event``), so the
admission gate, dedup, subscription fan-out and assignment behave identically.
It also reads the live state of open pull requests, because merged/closed is
what ends a Ticket and a local deployment has no public webhook to receive it.
``read_position`` is a durable cursor: it only advances once the whole window was
ingested, so a failed poll is retried from the same position next pass.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from lofri.github import GitHubError, get_pull_request, list_issue_comments, list_issues
from lofri.service.thread_service import ThreadService
from lofri.superagent.github_source import handle_github_event
from lofri.superagent.main_session import MainSession
from lofri.superagent.service import SuperagentService
from lofri.timeutil import utcnow_iso

Fetcher = Callable[..., list[dict[str, Any]]]
PullFetcher = Callable[..., dict[str, Any]]


class SourcePoller:
    def __init__(
        self,
        service: SuperagentService,
        threads: ThreadService,
        *,
        fetch_issues: Fetcher | None = None,
        fetch_comments: Fetcher | None = None,
        fetch_pull: PullFetcher | None = None,
        main_session: MainSession | None = None,
    ) -> None:
        self.service = service
        self.threads = threads
        self.fetch_issues = fetch_issues or list_issues
        self.fetch_comments = fetch_comments or list_issue_comments
        self.fetch_pull = fetch_pull or get_pull_request
        self.main_session = main_session

    def poll_all(self, *, now: str | None = None) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for source in self.service.list_sources():
            config = source.get("config") or {}
            if not config.get("poll"):
                continue
            results.append(self.poll_source(str(source["id"]), now=now))
        return results

    def poll_source(self, source_id: str, *, now: str | None = None) -> dict[str, Any]:
        source = self.service.get_source(source_id)
        if source.get("kind") != "github":
            return {
                "ok": True,
                "source_id": source_id,
                "ignored": f"kind:{source.get('kind')}",
            }
        if not source.get("enabled", True):
            return {"ok": True, "source_id": source_id, "ignored": "source disabled"}
        config = source.get("config") or {}
        repo = str(config.get("repo") or "")
        if not repo:
            return {"ok": True, "source_id": source_id, "ignored": "source repo missing"}

        stamp = now or utcnow_iso()
        cursor = str(source.get("read_position") or config.get("poll_since") or "")
        if not cursor:
            # The first pass establishes a baseline instead of backfilling history.
            self.service.record_source_poll(source_id, position=stamp, ingested=0)
            return {
                "ok": True,
                "source_id": source_id,
                "baseline": stamp,
                "ingested": 0,
                "results": [],
            }

        try:
            issues = self.fetch_issues(repo=repo, since=cursor)
            numbers = self._tracked_numbers(source_id, repo)
            for issue in issues:
                number = issue.get("number")
                if isinstance(number, int):
                    numbers.add(number)
            limit = max(1, int(config.get("poll_max_threads") or 50))
            comments = {
                number: self.fetch_comments(
                    repo=repo, issue_number=number, since=cursor
                )
                for number in sorted(numbers)[:limit]
            }
            pr_numbers = sorted(
                int(pr["number"]) for pr in self.service.open_pull_requests(repo)
            )[:limit]
            pulls = {
                number: self.fetch_pull(repo=repo, number=number)
                for number in pr_numbers
            }
        except GitHubError as exc:
            return {
                "ok": False,
                "source_id": source_id,
                "read_position": cursor,
                "error": str(exc),
            }

        by_number = {
            int(item["number"]): item
            for item in issues
            if isinstance(item.get("number"), int)
        }
        events: list[tuple[str, dict[str, Any]]] = []
        for issue in issues:
            if isinstance(issue.get("number"), int):
                events.append(
                    (
                        "issues",
                        {
                            "action": "opened",
                            "repository": {"full_name": repo},
                            "issue": issue,
                        },
                    )
                )
        for number, items in comments.items():
            issue = by_number.get(number) or {"number": number, "title": f"#{number}"}
            for comment in items:
                events.append(
                    (
                        "issue_comment",
                        {
                            "action": "created",
                            "repository": {"full_name": repo},
                            "issue": issue,
                            "comment": comment,
                        },
                    )
                )

        # A merged/closed PR is the only signal that ends a Ticket. Without a
        # public webhook endpoint that signal never arrives, so polling reads the
        # live state of every PR we still believe is open.
        for pull in pulls.values():
            merged = bool(pull.get("merged"))
            if not merged and str(pull.get("state") or "") != "closed":
                continue
            events.append(
                (
                    "pull_request",
                    {
                        "action": "closed",
                        "repository": {"full_name": repo},
                        "pull_request": pull,
                    },
                )
            )

        results: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for event, payload in events:
            try:
                results.append(
                    handle_github_event(
                        self.service,
                        self.threads,
                        source,
                        payload,
                        event=event,
                        main_session=self.main_session,
                    )
                )
            except Exception as exc:
                errors.append({"event": event, "error": str(exc)})
        ingested = sum(
            1
            for item in results
            if item.get("trigger_id") and not item.get("duplicate")
        )
        if errors:
            return {
                "ok": False,
                "source_id": source_id,
                "read_position": cursor,
                "ingested": ingested,
                "results": results,
                "errors": errors,
            }
        self.service.record_source_poll(source_id, position=stamp, ingested=ingested)
        return {
            "ok": True,
            "source_id": source_id,
            "read_position": stamp,
            "ingested": ingested,
            "results": results,
        }

    def _tracked_numbers(self, source_id: str, repo: str) -> set[int]:
        prefix = f"{repo}#"
        numbers: set[int] = set()
        for thread in self.service.list_threads(limit=500):
            if str(thread.get("source_id")) != source_id:
                continue
            key = str(thread.get("external_key") or "")
            if not key.startswith(prefix):
                continue
            try:
                numbers.add(int(key[len(prefix) :]))
            except ValueError:
                continue
        return numbers