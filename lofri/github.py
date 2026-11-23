"""GitHub PR review publishing (token stays in the parent process)."""

from __future__ import annotations

import http.client
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from lofri.errors import LofriError, NotFoundError
from lofri.service.thread_service import ThreadService

DEFAULT_API_BASE = "https://api.github.com"
_EVENTS = {
    "approve": "APPROVE",
    "request_changes": "REQUEST_CHANGES",
    "comment": "COMMENT",
}


class GitHubError(LofriError):
    pass


def github_token() -> str | None:
    return os.environ.get("GITHUB_TOKEN") or os.environ.get("LOFRI_GITHUB_TOKEN")


def load_review(service: ThreadService, thread_id: str) -> dict[str, Any]:
    thread = service.get_thread(thread_id)
    if thread is None:
        raise NotFoundError(f"thread not found: {thread_id}")
    artifact = next(
        (row for row in service.list_artifacts(thread_id) if row["name"] == "review.json"),
        None,
    )
    if artifact is None or not artifact["rel_path"]:
        raise GitHubError("thread has no review.json artifact; run a review first")
    workspace = Path(str(thread["workspace_dir"])).resolve()
    target = (workspace / str(artifact["rel_path"])).resolve()
    if workspace not in target.parents or not target.is_file():
        raise GitHubError("review.json artifact file is missing")
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise GitHubError(f"review.json is invalid: {exc}") from exc
    if not isinstance(payload, dict):
        raise GitHubError("review.json must be an object")
    return payload


def _markdown(review: dict[str, Any]) -> str:
    lines = [
        f"## PR 预评审：{review.get('verdict', 'comment')}",
        "",
        str(review.get("summary", "")),
        "",
    ]
    comments = review.get("comments") or []
    if comments:
        lines.append("### 风险与问题")
        lines.append("")
        for item in comments:
            location = str(item.get("file", ""))
            if item.get("line"):
                location += f":{item['line']}"
            suffix = f"（建议：{item['suggestion']}）" if item.get("suggestion") else ""
            lines.append(
                f"- **{item.get('severity', 'minor')}** `{location}` "
                f"{item.get('message', '')}{suffix}"
            )
        lines.append("")
    suggestions = review.get("test_suggestions") or []
    if suggestions:
        lines.append("### 测试建议")
        lines.append("")
        lines.extend(f"- {item}" for item in suggestions)
        lines.append("")
    return "\n".join(lines)


def build_payload(
    review: dict[str, Any], *, inline: bool = False
) -> dict[str, Any]:
    verdict = str(review.get("verdict", "comment"))
    event = _EVENTS.get(verdict, "COMMENT")
    payload: dict[str, Any] = {"event": event, "body": _markdown(review)}
    if inline:
        comments = []
        for item in review.get("comments") or []:
            line = item.get("line")
            if not isinstance(line, int) or line <= 0 or not item.get("file"):
                continue
            body = f"**{item.get('severity', 'minor')}**: {item.get('message', '')}"
            if item.get("suggestion"):
                body += f"\n\n建议：{item['suggestion']}"
            comments.append(
                {"path": str(item["file"]), "line": line, "side": "RIGHT", "body": body}
            )
        if comments:
            payload["comments"] = comments
    return payload


def _post(url: str, payload: dict[str, Any], token: str, timeout_s: float) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "lofri",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1000]
        raise GitHubError(f"GitHub API {exc.code}: {detail}") from exc
    except OSError as exc:
        raise GitHubError(f"GitHub API request failed: {exc}") from exc
    except http.client.HTTPException as exc:
        # A truncated body raises IncompleteRead, which is not an OSError. Left
        # uncaught it escapes the poller's GitHubError handler and aborts the
        # whole pass instead of retrying from the same cursor.
        raise GitHubError(f"GitHub API request failed: {exc}") from exc
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = {"raw": raw}
    return parsed if isinstance(parsed, dict) else {"raw": raw}


def _get_json(url: str, token: str | None, timeout_s: float) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "lofri",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, method="GET", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1000]
        raise GitHubError(f"GitHub API {exc.code}: {detail}") from exc
    except OSError as exc:
        raise GitHubError(f"GitHub API request failed: {exc}") from exc
    except http.client.HTTPException as exc:
        # A truncated body raises IncompleteRead, which is not an OSError. Left
        # uncaught it escapes the poller's GitHubError handler and aborts the
        # whole pass instead of retrying from the same cursor.
        raise GitHubError(f"GitHub API request failed: {exc}") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GitHubError("GitHub API returned invalid JSON") from exc


def _get(url: str, token: str | None, timeout_s: float) -> list[dict[str, Any]]:
    parsed = _get_json(url, token, timeout_s)
    if not isinstance(parsed, list):
        raise GitHubError("GitHub API returned a non-list payload")
    return [item for item in parsed if isinstance(item, dict)]


def _api_base(api_base: str | None) -> str:
    return (api_base or os.environ.get("GITHUB_API_BASE", DEFAULT_API_BASE)).rstrip("/")


def _since_query(since: str | None, limit: int) -> str:
    query = f"sort=updated&direction=asc&per_page={max(1, min(100, limit))}"
    if since:
        query += f"&since={urllib.parse.quote(since, safe='')}"
    return query


def list_issues(
    *,
    repo: str,
    state: str = "open",
    since: str | None = None,
    token: str | None = None,
    api_base: str | None = None,
    timeout_s: float = 30.0,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Read Issues updated since a cursor; pull requests are filtered out."""
    if "/" not in repo:
        raise GitHubError("repo must be owner/name")
    url = (
        f"{_api_base(api_base)}/repos/{repo}/issues"
        f"?state={state}&{_since_query(since, limit)}"
    )
    items = _get(url, token or github_token(), timeout_s)
    return [item for item in items if "pull_request" not in item]


def list_issue_comments(
    *,
    repo: str,
    issue_number: int,
    since: str | None = None,
    token: str | None = None,
    api_base: str | None = None,
    timeout_s: float = 30.0,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Read Issue/PR comments updated since a cursor."""
    if "/" not in repo or issue_number <= 0:
        raise GitHubError("repo and a positive issue_number are required")
    url = (
        f"{_api_base(api_base)}/repos/{repo}/issues/{issue_number}/comments"
        f"?{_since_query(since, limit)}"
    )
    return _get(url, token or github_token(), timeout_s)


def get_pull_request(
    *,
    repo: str,
    number: int,
    token: str | None = None,
    api_base: str | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Read one PR's live state. The list endpoint has no ``since`` filter, so a
    per-PR read is what makes polling exact instead of window-dependent."""
    if "/" not in repo or number <= 0:
        raise GitHubError("repo and a positive number are required")
    parsed = _get_json(
        f"{_api_base(api_base)}/repos/{repo}/pulls/{number}",
        token or github_token(),
        timeout_s,
    )
    if not isinstance(parsed, dict):
        raise GitHubError("GitHub API returned a non-object pull request")
    return parsed


def add_issue_comment(
    *,
    repo: str,
    issue_number: int,
    body: str,
    token: str | None = None,
    dry_run: bool = True,
    api_base: str | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Post a comment on an Issue or PR; dry-run by default."""
    if "/" not in repo or issue_number <= 0 or not body:
        raise GitHubError("repo, issue_number and body are required")
    base_url = (api_base or os.environ.get("GITHUB_API_BASE", DEFAULT_API_BASE)).rstrip("/")
    url = f"{base_url}/repos/{repo}/issues/{issue_number}/comments"
    payload = {"body": body}
    if dry_run:
        return {"ok": True, "dry_run": True, "url": url, "payload": payload}
    key = token or github_token()
    if not key:
        raise GitHubError("GITHUB_TOKEN (or LOFRI_GITHUB_TOKEN) is not set")
    response = _post(url, payload, key, timeout_s)
    return {
        "ok": True,
        "dry_run": False,
        "url": str(response.get("html_url") or url),
        "id": response.get("id"),
    }


def create_pull_request(    *,
    repo: str,
    head: str,
    base: str,
    title: str,
    body: str = "",
    token: str | None = None,
    dry_run: bool = True,
    api_base: str | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    if "/" not in repo or not head or not base or not title:
        raise GitHubError("repo, head, base and title are required")
    base_url = (api_base or os.environ.get("GITHUB_API_BASE", DEFAULT_API_BASE)).rstrip("/")
    url = f"{base_url}/repos/{repo}/pulls"
    payload = {"title": title, "head": head, "base": base, "body": body}
    if dry_run:
        return {"ok": True, "dry_run": True, "url": url, "payload": payload}
    key = token or github_token()
    if not key:
        raise GitHubError("GITHUB_TOKEN (or LOFRI_GITHUB_TOKEN) is not set")
    response = _post(url, payload, key, timeout_s)
    return {
        "ok": True,
        "dry_run": False,
        "url": str(response.get("html_url") or url),
        "number": response.get("number"),
        "state": response.get("state"),
    }


def publish_review(
    service: ThreadService,
    *,
    thread_id: str,
    repo: str,
    pr_number: int,
    token: str | None = None,
    inline: bool = False,
    dry_run: bool = False,
    api_base: str | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    if "/" not in repo or pr_number <= 0:
        raise GitHubError("repo must be owner/name and pr_number positive")
    review = load_review(service, thread_id)
    payload = build_payload(review, inline=inline)
    base = (api_base or os.environ.get("GITHUB_API_BASE", DEFAULT_API_BASE)).rstrip("/")
    url = f"{base}/repos/{repo}/pulls/{pr_number}/reviews"
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "url": url,
            "event": payload["event"],
            "payload": payload,
        }
    key = token or github_token()
    if not key:
        raise GitHubError("GITHUB_TOKEN (or LOFRI_GITHUB_TOKEN) is not set")
    fallback = None
    try:
        response = _post(url, payload, key, timeout_s)
    except GitHubError as exc:
        # GitHub rejects APPROVE/REQUEST_CHANGES on your own PR (422).
        # Preserve the review body but downgrade the event to COMMENT.
        if payload["event"] != "COMMENT" and "own pull request" in str(exc):
            payload["event"] = "COMMENT"
            fallback = "COMMENT"
            response = _post(url, payload, key, timeout_s)
        else:
            raise
    return {
        "ok": True,
        "dry_run": False,
        "url": str(response.get("html_url") or url),
        "event": payload["event"],
        "fallback_event": fallback,
        "review_id": response.get("id"),
        "state": response.get("state"),
    }
