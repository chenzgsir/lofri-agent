"""In-process Feishu device-login jobs for the Web binding flow."""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any

from lofri.superagent.feishu import (
    FeishuError,
    complete_feishu_login,
    start_feishu_login,
)

_JOB_TTL_SECONDS = 900.0
_jobs: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


def _prune(now: float) -> None:
    for job_id, job in list(_jobs.items()):
        if now - float(job["created_at"]) > _JOB_TTL_SECONDS:
            _jobs.pop(job_id, None)


def start_login(config: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = dict(config or {})
    started = start_feishu_login(settings)
    job_id = uuid.uuid4().hex
    job: dict[str, Any] = {
        "state": "pending",
        "error": "",
        "created_at": time.time(),
        "device_code": started["device_code"],
    }
    with _lock:
        _prune(time.time())
        _jobs[job_id] = job
    thread = threading.Thread(
        target=_complete,
        args=(job_id, str(started["device_code"]), settings),
        name=f"lofri-feishu-login-{job_id[:8]}",
        daemon=True,
    )
    thread.start()
    return {
        "job_id": job_id,
        "verification_url": started["verification_url"],
        "qr_data_url": started.get("qr_data_url") or "",
        "expires_in": started.get("expires_in") or 600,
    }


def _complete(job_id: str, device_code: str, config: dict[str, Any]) -> None:
    state = "authorized"
    error = ""
    try:
        complete_feishu_login(device_code, config)
    except FeishuError as exc:
        state = "error"
        error = str(exc)
    except Exception:
        state = "error"
        error = "Feishu login failed"
    with _lock:
        job = _jobs.get(job_id)
        if job is not None:
            job["state"] = state
            job["error"] = error


def poll_login(job_id: str) -> dict[str, Any] | None:
    with _lock:
        _prune(time.time())
        job = _jobs.get(job_id)
        if job is None:
            return None
        return {"state": str(job["state"]), "error": str(job["error"])}
