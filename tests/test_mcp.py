from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from lofri.config import Settings
from lofri.llm.client import LLMResponse, LLMUsage, ScriptedLLM
from lofri.mcp_client import MCPError, MCPManager, MCPServerConfig, load_mcp_config
from lofri.runner.supervisor import WorkerSupervisor
from lofri.service.thread_service import ThreadService

SERVER = Path(__file__).parent / "fixtures" / "mcp_demo_server.py"


def _manager(*, approval: bool = False) -> MCPManager:
    config = MCPServerConfig(
        name="demo",
        command=sys.executable,
        args=[str(SERVER)],
        approval=approval,
    )
    return MCPManager([config]).start()


def test_mcp_manager_discovers_and_calls_tools() -> None:
    manager = _manager()
    try:
        names = {tool.name for tool in manager.tools}
        assert {"add", "echo"} <= names
        add_tool = next(tool for tool in manager.tools if tool.name == "add")
        assert add_tool.openai_name == "mcp_demo_add"
        assert add_tool.schema()["function"]["name"] == "mcp_demo_add"

        result = manager.call_tool(add_tool, {"a": 2, "b": 3})
        assert result["ok"] is True
        assert "5" in result["content"]
    finally:
        manager.stop()


def test_mcp_config_loading(tmp_path: Path) -> None:
    config_path = tmp_path / "mcp.json"
    config_path.write_text(
        json.dumps(
            {
                "servers": [
                    {
                        "name": "demo",
                        "command": sys.executable,
                        "args": [str(SERVER)],
                        "tools": ["add"],
                        "approval": False,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    configs = load_mcp_config(tmp_path)
    assert len(configs) == 1
    assert configs[0].name == "demo"
    assert configs[0].approval is False
    assert configs[0].tools == ["add"]


def test_mcp_config_rejects_invalid(tmp_path: Path) -> None:
    (tmp_path / "mcp.json").write_text("{bad json", encoding="utf-8")
    with pytest.raises(MCPError):
        load_mcp_config(tmp_path)


def test_supervisor_calls_mcp_tool(
    service: ThreadService,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mcp_home = tmp_path / "mcp-home"
    mcp_home.mkdir()
    (mcp_home / "mcp.json").write_text(
        json.dumps(
            {
                "servers": [
                    {
                        "name": "demo",
                        "command": sys.executable,
                        "args": [str(SERVER)],
                        "tools": ["add"],
                        "approval": False,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    mcp_settings = settings.model_copy(update={"home": mcp_home})
    service.ensure_project("mcp", tmp_path / "mcp-workspace")
    thread_id = service.create_thread(project_name="mcp", title="mcp task", goal="use mcp")

    llm = ScriptedLLM(
        [
            LLMResponse(
                message={
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_mcp_1",
                            "type": "function",
                            "function": {
                                "name": "mcp_demo_add",
                                "arguments": json.dumps({"a": 2, "b": 3}),
                            },
                        }
                    ],
                },
                usage=LLMUsage(prompt_tokens=5, completion_tokens=5, total_tokens=10),
            ),
            LLMResponse(
                message={
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_finish_1",
                            "type": "function",
                            "function": {
                                "name": "finish",
                                "arguments": json.dumps({"summary": "mcp done"}),
                            },
                        }
                    ],
                },
                usage=LLMUsage(prompt_tokens=5, completion_tokens=5, total_tokens=10),
            ),
        ]
    )
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=8,
        heartbeat_s=1.0,
        timeout_s=30.0,
        lease_ttl_s=20.0,
        llm=llm,
        settings=mcp_settings,
    )
    real_begin = service.begin_tool_call
    observed_intents: list[tuple[str, str]] = []

    def checked_begin(*args: object, **kwargs: object) -> object:
        intent = real_begin(*args, **kwargs)
        persisted = service.get_tool_call(intent["tool_call_id"], thread_id=thread_id)
        assert persisted is not None and persisted["status"] == "running"
        observed_intents.append((str(persisted["tool_call_id"]), str(persisted["status"])))
        return intent

    monkeypatch.setattr(service, "begin_tool_call", checked_begin)
    assert supervisor.run() == "COMPLETED"
    assert observed_intents == [
        ("call_mcp_1", "running"),
        ("call_finish_1", "running"),
    ]
    messages = service.list_messages(thread_id)
    tool_messages = [message for message in messages if message["role"] == "tool"]
    assert any("5" in (message.get("content") or "") for message in tool_messages)
    events = service.list_events(thread_id)
    assert any(
        event.type == "tool_call.result" and event.payload.get("sandbox") == "mcp:demo"
        for event in events
    )
