# P7.14 Router SSE

**状态**：完成（2026-11-11）

## 交付

### 后端

`GET /api/v1/superagent/stream`：

- `sse_starlette.EventSourceResponse`
- 每 2 秒生成 snapshot：
  - Main Session + messages
  - candidates
  - route decisions
- 只有内容变化才发送 `event: router`
- 使用 `request.is_disconnected()` 退出

### 前端

Router tab 优先使用 `EventSource`：

- 收到 `router` 事件后更新 Main Session / Candidates / Route Decisions
- 浏览器不支持 EventSource 时回退 5s 轮询
- 卸载时关闭 EventSource / 定时器

## 验证

- `test_superagent_router_stream`：读取首帧并校验 session/candidates。
- 全量 **176 passed**；ruff/mypy 全绿；`pnpm build` 成功。

## 仍未完成

1. reply / attention 工具。
2. orchestrator_eval。
3. 结构化审批表单。
4. 队列优先级。
