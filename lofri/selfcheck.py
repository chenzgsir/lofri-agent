"""v0.2 acceptance self-check: non-destructive environment report."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from lofri.config import Settings, get_settings
from lofri.llm.registry import resolve_config
from lofri.mcp_client import load_mcp_config
from lofri.sandbox import sandbox_status
from lofri.store.db import Database
from lofri.store.migrate import apply_migrations, current_version, latest_version


@dataclass
class Check:
    name: str
    status: str  # PASS | WARN | FAIL
    detail: str


def run_selfcheck(settings: Settings | None = None) -> list[Check]:
    settings = settings or get_settings()
    settings.ensure_dirs()
    checks: list[Check] = []
    db = Database(settings.db_path)
    try:
        apply_migrations(db)
        version = current_version(db.conn)
        latest = latest_version()
        checks.append(
            Check(
                "database",
                "PASS" if version >= latest else "FAIL",
                f"schema v{version} (latest v{latest}); {settings.db_path}",
            )
        )
        journal = db.read_one("PRAGMA journal_mode")
        mode = str(journal[0]).lower() if journal else "?"
        checks.append(
            Check("journal", "PASS" if mode == "wal" else "WARN", f"journal_mode={mode}")
        )
    finally:
        db.close()

    try:
        resolved = resolve_config(settings, require_key=False)
        try:
            resolve_config(settings, require_key=True)
            key_state = "key ok"
            status = "PASS"
        except Exception:
            key_state = "no usable key"
            status = "WARN"
        checks.append(
            Check(
                "llm",
                status,
                f"{resolved.provider}/{resolved.model} ({key_state}, source={resolved.source})",
            )
        )
    except Exception as exc:
        checks.append(Check("llm", "WARN", f"not configured: {exc}"))

    sandbox_state = sandbox_status()
    backends = [name for name in ("os", "docker") if sandbox_state[name]]
    checks.append(
        Check(
            "sandbox",
            "PASS" if backends else "WARN",
            f"os={'yes' if sandbox_state['os'] else 'no'} "
            f"docker={'yes' if sandbox_state['docker'] else 'no'}"
            + ("" if backends else " (local only: not a security boundary)"),
        )
    )

    try:
        configs = load_mcp_config(settings.home)
        checks.append(
            Check(
                "mcp",
                "PASS" if configs else "WARN",
                f"{len(configs)} server(s)"
                + ("" if configs else f"; configure {settings.home / 'mcp.json'}"),
            )
        )
    except Exception as exc:
        checks.append(Check("mcp", "FAIL", str(exc)))

    secret = os.environ.get("GITHUB_WEBHOOK_SECRET")
    checks.append(
        Check(
            "webhook",
            "PASS" if secret else "WARN",
            "GITHUB_WEBHOOK_SECRET set" if secret else "GITHUB_WEBHOOK_SECRET not set",
        )
    )

    dist = Path(__file__).resolve().parents[1] / "web" / "dist" / "index.html"
    checks.append(
        Check(
            "ui",
            "PASS" if dist.exists() else "WARN",
            str(dist) if dist.exists() else "web/dist not built (cd web && pnpm build)",
        )
    )
    return checks
