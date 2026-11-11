# P7.8 Project 级并发控制

**状态**：完成（2026-11-11）

## 交付

- `RunManager.active_thread_ids()`：返回当前 running 的 Executor Thread。
- `EffectRunner.can_launch(thread_id)`：按 Executor Thread 所属 Project 判断 slot。
- `lofri web` 的 launch gate：
  - `Project.max_parallel` 优先
  - Project 缺失时回退 `superagent_max_parallel`
- 同一 Project 达到并发上限时，launch effect 保持 pending，PassRunner 下一轮再试。

## 验证

- `test_effect_runner_passes_thread_to_can_launch`：确认 can_launch 收到 Executor Thread。
- 全量 **166 passed**；ruff/mypy 全绿。

## 仍未完成

1. 运行中 Worker 的实时 input steer。
2. Main Session 完整工具集。
3. SSE 自动刷新。
4. Approval 自动批准安全策略（拒绝 rm/del/commit/push）。
5. 队列优先级/公平性；当前按 created_at 顺序。
