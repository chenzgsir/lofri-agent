from __future__ import annotations

from pathlib import Path

from lofri.config import Settings
from lofri.selfcheck import run_selfcheck
from lofri.service.thread_service import ThreadService


def test_selfcheck_has_no_failures(settings: Settings, db: object) -> None:
    checks = run_selfcheck(settings)
    assert checks
    assert not [check for check in checks if check.status == "FAIL"]
    statuses = {check.name: check.status for check in checks}
    assert statuses["database"] == "PASS"
    assert statuses["journal"] == "PASS"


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
