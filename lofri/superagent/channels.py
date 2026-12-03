"""Source-owned Channel adapters for durable outbound replies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from lofri import github
from lofri.superagent.feishu import FeishuChannel


@dataclass(frozen=True)
class ChannelReply:
    id: str
    body: str
    address: dict[str, Any]
    dry_run: bool = True


@dataclass(frozen=True)
class ChannelOutcome:
    state: Literal["sent", "gone", "waiting"]
    result: dict[str, Any] | None = None
    reason: str | None = None


class Channel(Protocol):
    def allowed(self, address: dict[str, Any], config: dict[str, Any]) -> bool: ...

    def send(self, reply: ChannelReply, config: dict[str, Any]) -> ChannelOutcome: ...


class GitHubChannel:
    def allowed(self, address: dict[str, Any], config: dict[str, Any]) -> bool:
        repo = str(address.get("repo") or "")
        number = address.get("number")
        return bool(
            repo
            and repo == str(config.get("repo") or "")
            and isinstance(number, int)
            and number > 0
        )

    def send(self, reply: ChannelReply, config: dict[str, Any]) -> ChannelOutcome:
        if not self.allowed(reply.address, config):
            return ChannelOutcome("gone", reason="destination is outside Source scope")
        repo = str(reply.address["repo"])
        number = int(reply.address["number"])
        if reply.dry_run:
            result = github.add_issue_comment(
                repo=repo,
                issue_number=number,
                body=reply.body,
                dry_run=True,
            )
            return ChannelOutcome("sent", result=result)

        marker = f"<!-- lofri-outbound:{reply.id} -->"
        comments = github.list_issue_comments(
            repo=repo, issue_number=number, limit=100
        )
        existing = next(
            (item for item in comments if marker in str(item.get("body") or "")),
            None,
        )
        if existing is not None:
            return ChannelOutcome(
                "sent",
                result={
                    "ok": True,
                    "dry_run": False,
                    "id": existing.get("id"),
                    "url": existing.get("html_url"),
                    "deduplicated": True,
                },
            )
        result = github.add_issue_comment(
            repo=repo,
            issue_number=number,
            body=f"{reply.body}\n\n{marker}",
            dry_run=False,
        )
        return ChannelOutcome("sent", result=result)


class ChannelRegistry:
    def __init__(self) -> None:
        self._channels: dict[str, Channel] = {
            "github": GitHubChannel(),
            "feishu": FeishuChannel(),
        }

    def register(self, kind: str, channel: Channel) -> None:
        if not kind or not kind.strip():
            raise ValueError("channel kind is required")
        self._channels[kind] = channel

    def get(self, kind: str) -> Channel | None:
        return self._channels.get(kind)
