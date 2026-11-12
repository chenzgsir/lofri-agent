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


def classify_command(command: str) -> str:
    text = command.strip()
    if not text:
        return "unknown"
    lowered = text.lower()
    for pattern in DESTRUCTIVE_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE | re.MULTILINE):
            return "destructive"
    for pattern in EXTERNAL_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE | re.MULTILINE):
            return "external"
    for pattern in WRITE_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE | re.MULTILINE):
            return "write"
    if re.match(
        r"^\s*(ls|dir|cat|type|grep|rg|od|stat|file|wc|head|tail|"
        r"git\s+(status|diff|log|show)|pwd)\b",
        lowered,
    ) and not re.search(r"\b(python|python3|sh|bash|powershell|pwsh)\b|[;&|]", lowered):
        return "read"
    return "unknown"
