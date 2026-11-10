# P7.6 Relay 与 Router 自动刷新

**状态**：第一阶段完成（2026-11-10）

## 交付

### relay effect

- `SuperagentService.report` 在写 Report 时入队 `relay` effect。
- `EffectRunner` 处理 `relay`：把 worker report 追加到 Main Session 消息流。
- 现在 Executor 完成/失败后，Router 能看到结构化通知，而不是只通过 Ticket detail 查询。

### Router Panel 自动刷新

- `/superagent` Router tab 每 5 秒刷新：
  - Main Session
  - Candidates
  - Route Decisions
- 页面卸载时清理定时器。

## 验证

- `tests/test_router.py` 新增 relay 测试：
  - report ready → effect runner → Main Session 出现 Worker report ready。
- 全量 **164 passed**；ruff/mypy 全绿；`pnpm build` 成功。

## 仍未完成

1. delivery 仍是追加消息，不是运行中 Worker 的实时 steer。
2. 无 worker slot / 并发控制。
3. Main Session 工具集仍不完整（eval/read/reply 等）。
4. Router tab 自动刷新为 5s 轮询，不是 SSE。
5. Approval 自动批准策略仍需收紧（本轮验收曾误批准 rm）。
