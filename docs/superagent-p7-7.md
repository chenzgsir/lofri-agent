# P7.7 Worker Slot / 并发控制

**状态**：第一阶段完成（2026-11-10）

## 交付

- 新增 `Settings.superagent_max_parallel`（默认 2，env: `LOFRI_SUPERAGENT_MAX_PARALLEL`）。
- `RunManager.active_count()` 暴露当前运行的 Executor 数量。
- `EffectRunner` 支持 `can_launch` 回调：
  - 有空闲 slot：执行 launch effect。
  - slot 已满：effect 保持 pending，返回 `deferred: true`，下一轮 Passes 再试。
- `lofri web` 的 EffectRunner 以 `superagent_max_parallel` 作为 launch 上限。

## 验证

- `tests/test_router.py` 新增：
  - slot 满时 launch 被 defer，effect 留在队列。
  - 有空 slot 时 launch 正常执行。
- 全量 **165 passed**；ruff/mypy 全绿。

## 仍未完成

1. Worker 运行中 input steer（delivery 仍追加消息）。
2. Main Session 完整工具集（eval/read/reply 等）。
3. Router tab 用 5s 轮询，非 SSE。
4. Approval 自动批准策略仍需收紧。
5. Slot 是全局上限，不是按 Project 的 `max_parallel`。
