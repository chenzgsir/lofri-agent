"""Extract path scope from a Thread goal.

Used by the tool guard and by post-run workspace audit. The extraction is a
conservative heuristic: only common source/document extensions are recognized.
"""

from __future__ import annotations

import re

RESTRICTED_GOAL_RE = re.compile(
    r"(do not (modify|change) (any )?other files?"
    r"|only (modify|change|create|edit) (the )?(file|path)s?"
    r"|only (this|that) file)",
    re.IGNORECASE,
)
GOAL_PATH_RE = re.compile(
    r"(?<![\w/.-])((?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+"
    r"\.(?:md|txt|py|json|ya?ml|toml|tsx?|jsx?|vue|css|html|sh|ps1|cfg|ini))"
)


def goal_paths(goal: str) -> list[str]:
    return sorted(
        {
            match.replace("\\", "/").lstrip("./")
            for match in GOAL_PATH_RE.findall(goal)
        }
    )


def is_restricted(goal: str) -> bool:
    return bool(RESTRICTED_GOAL_RE.search(goal))


def path_allowed(goal: str, relative: str) -> bool:
    paths = goal_paths(goal)
    if not paths:
        return True
    normalized = relative.strip().replace("\\", "/").lstrip("./")
    return any(
        normalized == path or normalized.startswith(path.rstrip("/") + "/")
        for path in paths
    )
