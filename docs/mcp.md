# MCP Client（stdio）

> 状态：M7 MVP 已实现。协议由官方 `mcp` Python SDK（2.x）负责；Lofri 只做配置、工具命名、权限/审批与审计。

## 配置

路径：`<LOFRI_HOME>/mcp.json`（默认 `~/.lofri/mcp.json`；Web 服务用 `LOFRI_HOME` 决定）。

```json
{
  "servers": [
    {
      "name": "demo",
      "command": "python",
      "args": ["path/to/server.py"],
      "env": {},
      "cwd": ".",
      "tools": ["add", "echo"],
      "approval": false
    }
  ]
}
```

| 字段 | 说明 |
| --- | --- |
| `name` | 唯一名称；工具名前缀用 |
| `command` / `args` | stdio 启动命令 |
| `env` / `cwd` | 可选；默认继承父进程环境/仓库根 |
| `tools` | 允许暴露的工具名列表；省略 = 全部 |
| `approval` | 默认 `true`：每次 MCP 工具调用都需人工审批；`false` 仅建议本地 demo |

**注意**：MCP server 的 `command` 本身就是执行本地代码。只信任自己写的配置；不要把不可信仓库里的 `mcp.json` 直接拿来跑。

## 工具命名与权限

- 暴露给模型的名称：`mcp_<server>_<tool>`（非字母数字转 `_`），例如 `mcp_demo_add`。
- 描述与参数 schema 来自 MCP server，**按不可信文本处理**；只作为提示，不改变 Lofri 的策略。
- 调用走父进程（supervisor）的 `MCPManager`；不经过 Worker 子进程，不进 shell/沙箱（MCP server 自己负责其内部行为）。
- 默认 `approval=true`：首次调用会 park 为 `WAITING_APPROVAL`；批准后同一工具调用重放，结果落 `tool_calls` 与事件 `tool_call.result`（`sandbox=mcp:<server>`）。
- 工具结果写入 `tool_calls.result_json`，与内置工具同一套审计。

## 生命周期

- 每次 Thread 运行启动配置中的 stdio server，`ClientSession.initialize()` 后 `list_tools()`。
- 同一 Thread 内复用 session；Thread 结束/暂停/失败时关闭（`MCPManager.stop()`）。
- 每次运行重新拉起，不做跨 Thread 的连接池；Server 有状态时需自行考虑。

## 使用

```bash
# 查看配置
uv run lofri mcp
# 启动并发现工具
uv run lofri mcp --discover
```

然后正常提交任务，模型即可看到 `mcp_*` 工具。审批默认开启，可在 Web"审批"页处理。

## 已知边界

1. 只实现 **stdio**；Streamable HTTP/SSE 传输未接。
2. 无自动重连、健康检查、重启退避；server 挂掉后该工具调用失败。
3. 无 MCP resource/prompt/sampling 支持，只做 tools。
4. 没有 UI 登记/开关；配置是本地 JSON（后续可做项目级策略）。
5. 工具结果只保留文本/structured JSON，不落原始协议帧；排查深水区需要加 debug 日志。
6. 每个 Thread 启停一次 server，冷启动成本高于常驻连接池。

## 验证

- `tests/test_mcp.py`：manager 发现/调用、配置加载/非法配置、supervisor + scripted LLM 调 `mcp_demo_add`。
- 真实模型验证（2026-11-06）：`deepseek-v4.1-flash` 调用 `mcp_demo_add(2,3)`，`COMPLETED`（4 步，2454 tokens），工具结果 `{"ok":true,"content":"5","structured":{"result":5}}`，事件 `tool_call.result.sandbox=mcp:demo`。
