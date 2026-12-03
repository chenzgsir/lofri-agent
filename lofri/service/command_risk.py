"""Command risk classification for approval safety.

This is advisory metadata plus one hard rule: approving a destructive shell
command requires an explicit acknowledgement. The classification is deliberately
conservative (unknown -> "unknown", never silently "safe").
"""

from __future__ import annotations

import re

DESTRUCTIVE_PATTERNS = (
    r"(^|[;&|]\s*)(rm|del|erase|rmdir|rd)\b",
    r"\bRemove-Item\b",
    r"\bgit\s+(reset\s+--hard|clean\s+-f|push\s+--force|checkout\s+--\s)",
    r"\b(DROP|TRUNCATE)\s+TABLE\b",
    r"\bmkfs(\.\w+)?\b",
    r"\bdiskpart\b",
    r"\bshutdown\b",
    r"\bformat\s+[a-z]:",
    r"curl[^\n|]*\|\s*(ba|z|)sh",
)
EXTERNAL_PATTERNS = (
    r"^\s*git\s+push\b",
    r"\bnpm\s+publish\b",
    r"\bpip\s+install\b",
    r"\bgh\s+(pr|release)\b",
)
WRITE_PATTERNS = (
    r"^\s*git\s+(commit|merge|rebase|tag)\b",
    r"\b(mkdir|touch|cp|copy|mv|move)\b",
    r"\bpytest\b",
    r"\bruff\b",
    r"\bmypy\b",
)

SAFE_READ_COMMAND_RE = re.compile(
    r"^(git\s+(status|diff|log|show)|ls|dir|od|stat|file|wc|head|tail|pwd)(\s|$)",
    re.IGNORECASE,
)

_SEGMENT_SPLIT_RE = re.compile(r"\|\||&&|;|\||\n")
_UNSAFE_IN_SEGMENT_RE = re.compile(r"[<>`]|\$\(")
READ_SEGMENT_RE = re.compile(
    r"^(ls|dir|cat|type|grep|rg|od|stat|file|wc|head|tail|pwd|tree|du|df|"
    r"which|where|echo|"
    r"git\s+(status|diff|log|show|rev-parse|ls-files|blame|describe|shortlog|grep))"
    r"(\s|$)",
    re.IGNORECASE,
)


def _is_read_segment(segment: str) -> bool:
    return bool(READ_SEGMENT_RE.match(segment)) and not _UNSAFE_IN_SEGMENT_RE.search(
        segment
    )


def is_safe_read_only_command(command: str) -> bool:
    """Strict, conservative allowlist for auto-approving read-only shell calls.

    No shell composition, redirection, absolute drive paths, or parent traversal.
    """
    text = command.strip()
    if not text or classify_command(text) != "read":
        return False
    if not SAFE_READ_COMMAND_RE.match(text):
        return False
    if any(char in text for char in ";&|><`$()"):
        return False
    return not (".." in text or re.search(r"[A-Za-z]:[\\/]", text))



def classify_command(command: str) -> str:
    text = command.strip()
    if not text:
        return "unknown"
    for pattern in DESTRUCTIVE_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE | re.MULTILINE):
            return "destructive"
    for pattern in EXTERNAL_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE | re.MULTILINE):
            return "external"
    for pattern in WRITE_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE | re.MULTILINE):
            return "write"
    segments = [part.strip() for part in _SEGMENT_SPLIT_RE.split(text) if part.strip()]
    if segments and all(_is_read_segment(part) for part in segments):
        return "read"
    return "unknown"
