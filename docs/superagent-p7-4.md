# P7.4 Effect / Passes 执行循环

**状态**：第一阶段完成（2026-11-10）

## 交付

### EffectRunner

文件：[lofri/superagent/effects.py](lofri/superagent/effects.py)

处理的 effect：

| kind | 动作 |
| --- | --- |
| `launch` | 通过回调启动 Assignment 的 Executor Thread |
| `delivery` | 将 `sa_inputs` 投递给 Executor Session |
| `assessment` | 调用 Router `auto_route` |

每次执行后写 `sa_effects.done/failed`，失败带 last_error。

### 接入点

- `SuperagentService.assign_ticket` 创建 Assignment 后入队 `launch` effect。
- `RouterEngine.route(kind="attach")` 创建 Input 后入队 `delivery` effect。
- `POST /api/v1/superagent/passes` 执行 due effects。
  - launch：`RunManager.start(executor_thread, max_steps=32)`
  - delivery：把 Trigger body/title 追加到 Executor Thread，并标记 input delivered。

## 验证

- `tests/test_router.py` 新增：
  - launch effect → fake launcher 被调用，effect done
  - attach → delivery effect → input delivered_at 写入
- 全量 **161 passed**；ruff/mypy 全绿

## 未完成

1. 没有后台 Passes 线程；目前需要手动调用 `/superagent/passes`。
2. `delivery` 是“追加 message”，不是对运行中 Worker 的实时 steer。
3. 没有 relay effect（report/follow-up 回 Main Session）。
4. Main Session 工具集仍不完整；Panel 无 Router tab。
5. 没有 worker slot / launch queue 并发控制。

## 下一步 P7.5

- 后台 Passes 循环（启动/停止、并发上限）
- relay effect + Main Session 通知
- delivery 与 Worker 运行中输入的桥接
- Panel Router tab
