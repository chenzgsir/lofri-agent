"""Minimal MCP client: persistent stdio sessions in a background event loop.

MCP 2.x renamed FastMCP -> MCPServer; this module only uses the low-level
ClientSession + stdio_client transport. Server descriptions are treated as
untrusted: tools are exposed with a ``mcp_<server>_<tool>`` prefix and can
require Lofri approval before execution.
"""

from __future__ import annotations

import asyncio
import json
import queue
import re
import sys
import threading
from concurrent.futures import Future
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lofri.errors import LofriError

DEFAULT_TIMEOUT_S = 30.0
_TOOL_NAME_RE = re.compile(r"[^A-Za-z0-9_-]+")


class MCPError(LofriError):
    pass


@dataclass
class MCPServerConfig:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] | None = None
    cwd: str | None = None
    tools: list[str] | None = None  # None => all tools
    approval: bool = True


@dataclass
class MCPTool:
    server: str
    name: str
    description: str
    parameters: dict[str, Any]
    requires_approval: bool

    @property
    def openai_name(self) -> str:
        return f"mcp_{_TOOL_NAME_RE.sub('_', self.server)}_{_TOOL_NAME_RE.sub('_', self.name)}"

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.openai_name,
                "description": f"[MCP:{self.server}] {self.description}",
                "parameters": self.parameters or {"type": "object", "properties": {}},
            },
        }


def load_mcp_config(home: Path) -> list[MCPServerConfig]:
    path = Path(home) / "mcp.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MCPError(f"invalid mcp.json: {exc}") from exc
    raw_servers = data.get("servers") if isinstance(data, dict) else None
    if not isinstance(raw_servers, list):
        raise MCPError("mcp.json must contain a servers array")
    configs: list[MCPServerConfig] = []
    for raw in raw_servers:
        if not isinstance(raw, dict):
            raise MCPError("each mcp server must be an object")
        name = str(raw.get("name", "")).strip()
        command = str(raw.get("command", "")).strip()
        if not name or not command:
            raise MCPError("mcp server requires name and command")
        args = raw.get("args") or []
        if not isinstance(args, list):
            raise MCPError(f"mcp server {name}: args must be a list")
        tools = raw.get("tools")
        if tools is not None and not isinstance(tools, list):
            raise MCPError(f"mcp server {name}: tools must be a list")
        configs.append(
            MCPServerConfig(
                name=name,
                command=command,
                args=[str(item) for item in args],
                env={str(k): str(v) for k, v in (raw.get("env") or {}).items()},
                cwd=str(raw["cwd"]) if raw.get("cwd") else None,
                tools=[str(item) for item in tools] if tools is not None else None,
                approval=bool(raw.get("approval", True)),
            )
        )
    return configs


class MCPManager:
    def __init__(self, configs: list[MCPServerConfig], *, start_timeout_s: float = 30.0) -> None:
        self.configs = configs
        self.start_timeout_s = start_timeout_s
        self.tools: list[MCPTool] = []
        self.errors: dict[str, str] = {}
        self._tool_map: dict[str, MCPTool] = {}
        self._sessions: dict[str, Any] = {}
        self._requests: queue.Queue[Any] = queue.Queue()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._start_error: BaseException | None = None

    def start(self) -> MCPManager:
        if not self.configs:
            self._ready.set()
            return self
        self._thread = threading.Thread(target=self._thread_main, daemon=True, name="lofri-mcp")
        self._thread.start()
        if not self._ready.wait(self.start_timeout_s):
            raise MCPError("MCP server startup timed out")
        if self._start_error is not None:
            raise MCPError(f"MCP startup failed: {self._start_error}")
        return self

    def stop(self) -> None:
        self._requests.put(None)
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self.tools]

    def resolve(self, openai_name: str) -> MCPTool | None:
        return self._tool_map.get(openai_name)

    def call_tool(
        self, tool: MCPTool, args: dict[str, Any], *, timeout_s: float = 60.0
    ) -> dict[str, Any]:
        if tool.openai_name not in self._tool_map:
            raise MCPError(f"unknown MCP tool: {tool.openai_name}")
        future: Future[dict[str, Any]] = Future()
        self._requests.put((future, tool.server, tool.name, args))
        try:
            return future.result(timeout=timeout_s)
        except TimeoutError as exc:
            raise MCPError(f"MCP tool {tool.name} timed out") from exc

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._amain())
        except BaseException as exc:  # surface startup failures to start()
            self._start_error = exc
            self._ready.set()

    async def _amain(self) -> None:
        async with AsyncExitStack() as stack:
            for config in self.configs:
                try:
                    await self._open_server(stack, config)
                except Exception as exc:
                    self.errors[config.name] = f"{type(exc).__name__}: {exc}"
            self._ready.set()
            while True:
                request = await asyncio.to_thread(self._requests.get)
                if request is None:
                    break
                future, server, tool_name, args = request
                session = self._sessions.get(server)
                if session is None:
                    future.set_exception(MCPError(f"MCP server unavailable: {server}"))
                    continue
                try:
                    result = await session.call_tool(tool_name, args)
                    future.set_result(_convert_result(result))
                except Exception as exc:
                    future.set_exception(MCPError(f"MCP call failed: {exc}"))

    async def _open_server(self, stack: AsyncExitStack, config: MCPServerConfig) -> None:
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        params = StdioServerParameters(
            command=config.command,
            args=config.args,
            env=config.env,
            cwd=config.cwd,
        )
        read_stream, write_stream = await stack.enter_async_context(stdio_client(params))
        session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
        await session.initialize()
        listed = await session.list_tools()
        self._sessions[config.name] = session
        for tool in listed.tools:
            if config.tools is not None and tool.name not in config.tools:
                continue
            mcp_tool = MCPTool(
                server=config.name,
                name=tool.name,
                description=tool.description or "",
                parameters=tool.input_schema or {"type": "object", "properties": {}},
                requires_approval=config.approval,
            )
            self.tools.append(mcp_tool)
            self._tool_map[mcp_tool.openai_name] = mcp_tool


def _convert_result(result: Any) -> dict[str, Any]:
    texts: list[str] = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text is not None:
            texts.append(str(text))
        else:
            try:
                texts.append(item.model_dump_json())
            except Exception:
                texts.append(repr(item))
    payload: dict[str, Any] = {
        "ok": not bool(getattr(result, "is_error", False)),
        "content": "\n".join(texts),
    }
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        payload["structured"] = structured
    return payload


def mcp_available() -> bool:
    try:
        import mcp  # noqa: F401

        return True
    except ImportError:
        return False


def python_mcp_command() -> list[str]:
    return [sys.executable]
