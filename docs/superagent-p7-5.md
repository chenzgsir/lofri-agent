# P7.5 后台 Passes 与 Router Panel

**状态**：第一阶段完成（2026-11-10）

## 交付

### 后台 Passes

- `PassRunner`：固定间隔执行 `EffectRunner.run_due()`。
- `lofri web` 启动时 `enable_passes=True`；测试默认关闭，保证 deterministic。
- Assignment launch / input delivery 不再依赖手动 `/superagent/passes`。
- 单次 tick 异常不会杀死循环；可通过 `on_error` 观察。

### Panel Router tab

`/superagent` 新增 **Router** tab：

- Main Session 状态与持久消息
- Candidate 队列（state / strength / trigger）
- Route Decisions（accept / attach / stop / ignore）
- 按钮：运行 Main Session、运行 Passes、刷新

## 验证

- `tests/test_passes.py`：2 passed（tick、错误存活、stop）
- 全量 **163 passed**；ruff/mypy 全绿
- `pnpm build` 成功

## 仍未完成

1. `delivery` 仍是追加消息，不是运行中 Worker 的实时 steer。
2. 没有 relay effect（worker report/follow-up 自动回 Main Session）。
3. Main Session 工具集仍不完整（无 `orchestrator_eval*` / `orchestrator_read` / reply 等）。
4. 无 worker slot / launch 并发控制。
5. Router tab 只能手动触发 Main Session/Passes，未自动通知刷新。

## 下一步 P7.6

- Worker 运行中 input steer
- relay effect + Main Session 通知
- worker slot / concurrency
- Main Session 完整工具集与 Eval 工具
