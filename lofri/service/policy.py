"""Tool policy: deterministic capability/allowlist checks before execution.

Approval is a policy outcome, not a model decision: runtime tools never bypass
this module. Defaults are conservative: shell always requires approval, git
write operations require approval, destructive commands are denied outright.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from typing import Any

DEFAULT_CAPABILITIES = frozenset({"fs.read", "fs.write", "vcs.read", "vcs.write", "exec"})

TOOL_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "fs_read": ("fs.read",),
    "fs_list": ("fs.read",),
    "fs_search": ("fs.read",),
    "fs_write": ("fs.write",),
    "fs_edit": ("fs.write",),
    "finish": (),
    "review_submit": (),
    "shell_exec": ("exec",),
    "async_exec": ("exec",),
    "git": ("vcs.read",),
    "slides_create": ("fs.write",),
    "doc_create": ("fs.write",),
    "sheet_create": ("fs.write",),
}

TOOL_RISK: dict[str, str] = {
    "fs_read": "read",
    "fs_list": "read",
    "fs_search": "read",
    "fs_write": "write",
    "fs_edit": "write",
    "finish": "none",
    "review_submit": "none",
    "shell_exec": "exec",
    "async_exec": "exec",
    "git": "write",
    "slides_create": "write",
    "doc_create": "write",
    "sheet_create": "write",
}

_GIT_READ_ACTIONS = {"status", "diff", "log"}
_GIT_WRITE_ACTIONS = {"commit", "push"}

_DANGEROUS_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r)\s+(/|~|\$HOME)",
        r"\bmkfs(\.|\s)",
        r"\bformat\s+[a-z]:",
        r"\bdiskpart\b",
        r"\bshutdown\b",
        r"\breboot\b",
        r"\breg\s+delete\b",
        r"\bdel\s+/[fsq]\b.*[a-z]:\\",
        r"c:\\windows\\system32",
        r"\bcurl\b[^|]*\|\s*(sh|bash)\b",
        r"\bwget\b[^|]*\|\s*(sh|bash)\b",
        r":\(\)\s*\{",
    )
]


@dataclass(frozen=True)
class ToolDecision:
    kind: str  # allow | approval | deny
    risk: str
    reason: str = ""


def _policy_capabilities(policy: dict[str, Any]) -> frozenset[str]:
    raw = policy.get("capabilities")
    if not isinstance(raw, list) or not raw:
        return DEFAULT_CAPABILITIES
    return frozenset(str(item) for item in raw)


def _policy_allowed_commands(policy: dict[str, Any]) -> list[str]:
    raw = policy.get("allowed_commands")
    if not isinstance(raw, list):
        return []
    return [str(item).strip() for item in raw if str(item).strip()]


_SAFE_FILTERS = frozenset(
    {"tail", "head", "grep", "rg", "wc", "cut", "tr", "nl", "cat"}
)


def _matches_allowed(command: str, allowed: list[str]) -> bool:
    return any(command == item or command.startswith(item + " ") for item in allowed)


def _allowed_command(command: str, policy: dict[str, Any]) -> bool:
    """An allowlisted command stays allowlisted through read-only plumbing.

    Agents naturally write ``cmd 2>&1 | tail -25``. Rejecting every pipe made the
    project allowlist unusable and forced a human approval on each test run, so a
    long task could never iterate on its own. Piping into a filter that cannot
    write files, and merging stderr, add no executable and no write. Chaining,
    substitution and file redirection still fall back to approval.
    """
    allowed = _policy_allowed_commands(policy)
    if not allowed:
        return False
    text = command.replace("2>&1", " ")
    if any(char in text for char in ";&><`$"):
        return False
    try:
        shlex.split(text, posix=True)
    except ValueError:
        # Unbalanced quotes: we cannot know what the shell would really run.
        return False
    # Only a standalone, space-delimited '|' is a pipe we can reason about.
    # '||', '|sh' and a quoted '|' all fall back to approval instead.
    if "||" in text or re.search(r"(?<!\s)\||\|(?!\s)", text):
        return False
    segments = [segment.strip() for segment in text.split("|")]
    if not _matches_allowed(segments[0], allowed):
        return False
    for segment in segments[1:]:
        if not segment or segment.split()[0].lower() not in _SAFE_FILTERS:
            return False
    return True


def _deny(reason: str, risk: str) -> ToolDecision:
    return ToolDecision(kind="deny", risk=risk, reason=reason)


def evaluate(tool: str, args: dict[str, Any], policy: dict[str, Any] | None = None) -> ToolDecision:
    policy = policy or {}
    capabilities = _policy_capabilities(policy)
    risk = TOOL_RISK.get(tool, "external")

    required = TOOL_CAPABILITIES.get(tool)
    if required is None:
        return _deny(f"unknown tool: {tool}", risk)
    for capability in required:
        if capability not in capabilities:
            return _deny(f"capability not granted: {capability}", risk)

    if tool == "finish" or tool in {
        "fs_read",
        "fs_list",
        "fs_search",
        "fs_write",
        "fs_edit",
        "slides_create",
        "doc_create",
        "sheet_create",
        "review_submit",
    }:
        return ToolDecision(kind="allow", risk=risk)

    if tool == "async_exec":
        action = str(args.get("action", ""))
        if action == "start":
            return evaluate("shell_exec", args, policy)
        if action in {"status", "wait", "stop"}:
            return ToolDecision(kind="allow", risk="read")
        return _deny(f"unsupported async action: {action}", risk)

    if tool == "shell_exec":
        command = str(args.get("command", ""))
        if not command.strip():
            return _deny("empty command", risk)
        for pattern in _DANGEROUS_PATTERNS:
            if pattern.search(command):
                return _deny("command matches deny-list", risk)
        if _allowed_command(command, policy):
            return ToolDecision(
                kind="allow", risk="test", reason="project allowed command"
            )
        return ToolDecision(kind="approval", risk=risk, reason="shell command requires approval")

    if tool == "git":
        action = str(args.get("action", "status"))
        if action in _GIT_READ_ACTIONS:
            return ToolDecision(kind="allow", risk="read")
        if action in _GIT_WRITE_ACTIONS:
            if "vcs.write" not in capabilities:
                return _deny("capability not granted: vcs.write", risk)
            return ToolDecision(
                kind="approval", risk=risk, reason=f"git {action} requires approval"
            )
        return _deny(f"unsupported git action: {action}", risk)

    return _deny(f"tool not permitted: {tool}", risk)
