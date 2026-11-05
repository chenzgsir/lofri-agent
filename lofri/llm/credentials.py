"""Local credential bridge: read API keys from a DeepSeek Harness profile.

This is an *optional, local-only* convenience for machines where DSH already
holds keys (``<DSH_HOME>/.credentials.yaml``). It never copies keys to disk,
never logs them, and can be disabled with ``LOFRI_DSH_CREDENTIALS=0``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

_REF_RE = re.compile(r"^\s{2}([A-Za-z0-9_]+):\s*(.*?)\s*$")


def dsh_home() -> Path:
    return Path(os.environ.get("DSH_HOME", str(Path.home() / ".dsh")))


def credentials_path() -> Path:
    return dsh_home() / ".credentials.yaml"


def read_dsh_refs(path: Path | None = None) -> dict[str, str]:
    source = path or credentials_path()
    if not source.exists():
        return {}
    refs: dict[str, str] = {}
    in_refs = False
    try:
        lines = source.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    for line in lines:
        stripped = line.strip()
        if stripped == "refs:":
            in_refs = True
            continue
        if in_refs:
            if line and not line.startswith(" "):
                break
            match = _REF_RE.match(line)
            if match:
                value = match.group(2).strip().strip("'\"")
                if value:
                    refs[match.group(1)] = value
    return refs


def resolve_dsh_key(env_names: tuple[str, ...]) -> str | None:
    """Return a key for one of ``env_names`` from DSH credentials, if present."""
    if os.environ.get("LOFRI_DSH_CREDENTIALS", "1") == "0":
        return None
    refs = read_dsh_refs()
    for name in env_names:
        if name in refs:
            return refs[name]
    # DSH also stores a generic DeepSeek key used by its own provider.
    if "DEEPSEEK_API_KEY" in refs and "opencode" in " ".join(env_names).lower():
        return refs["DEEPSEEK_API_KEY"]
    return None
