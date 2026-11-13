from __future__ import annotations

import json
from pathlib import Path

from lofri.config import Settings
from lofri.llm.client import LLMResponse, LLMUsage, ScriptedLLM
from lofri.runner.supervisor import WorkerSupervisor
from lofri.service.thread_service import ThreadService


def test_max_steps_suspends_instead_of_failing(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    service.ensure_project("suspend", settings.workspaces_dir / "suspend")
    thread_id = service.create_thread(
        project_name="suspend", title="budget", goal="write one file then continue"
    )
    llm = ScriptedLLM(
        [
            LLMResponse(
                message={
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_write",
                            "type": "function",
                            "function": {
                                "name": "fs_write",
                                "arguments": json.dumps(
                                    {"path": "partial.txt", "content": "partial"}
                                ),
                            },
                        }
                    ],
                },
                usage=LLMUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            )
        ]
    )
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=2,
        heartbeat_s=1.0,
        timeout_s=20.0,
        lease_ttl_s=20.0,
        llm=llm,
    )
    assert supervisor.run() == "SUSPENDED"
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "SUSPENDED"
    artifacts = service.list_artifacts(thread_id)
    assert artifacts and artifacts[0]["rel_path"] == "partial.txt"
