from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from lofri.cli import app as cli_app
from lofri.config import Settings
from lofri.selfcheck import Check, run_selfcheck
from lofri.service.thread_service import ThreadService


def test_selfcheck_has_no_failures(settings: Settings, db: object) -> None:
    checks = run_selfcheck(settings)
    assert checks
    assert not [check for check in checks if check.status == "FAIL"]
    statuses = {check.name: check.status for check in checks}
    assert statuses["database"] == "PASS"
    assert statuses["journal"] == "PASS"


def test_selfcheck_json_output(
    settings: Settings, db: object, monkeypatch
) -> None:
    monkeypatch.setenv("LOFRI_HOME", str(settings.home))
    monkeypatch.setenv("LOFRI_DB_NAME", settings.db_name)
    runner = CliRunner()

    result = runner.invoke(cli_app, ["selfcheck", "--json"])
    assert result.exit_code == 0, result.output
    assert result.output.strip().startswith("[")
    assert result.output.strip().endswith("]")
    rows = json.loads(result.output)
    expected = [
        {"name": check.name, "status": check.status, "detail": check.detail}
        for check in run_selfcheck(settings)
    ]
    assert rows == expected

    monkeypatch.setattr(
        "lofri.selfcheck.run_selfcheck",
        lambda *args, **kwargs: [Check("database", "FAIL", "boom")],
    )
    failed = runner.invoke(cli_app, ["selfcheck", "--json"])
    assert failed.exit_code == 1
    assert json.loads(failed.output) == [
        {"name": "database", "status": "FAIL", "detail": "boom"}
    ]


def test_webhook_delivery_claim_and_prune(
    service: ThreadService, db: object, tmp_path: Path
) -> None:
    assert service.claim_webhook_delivery(
        "delivery-a", event="pull_request", repo="o/r", pr_number=1
    )
    assert not service.claim_webhook_delivery(
        "delivery-a", event="pull_request", repo="o/r", pr_number=1
    )
    deleted = service.prune_webhook_deliveries(days=0)
    assert deleted == 1
    assert service.claim_webhook_delivery(
        "delivery-a", event="pull_request", repo="o/r", pr_number=1
    )
