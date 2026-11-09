# P4 — Assignment 恢复、Attention 与 Ticket API

**状态**：完成（2026-11-09）

## 交付

| 能力 | 实现 |
| --- | --- |
| Retry | `retry_ticket`：blocked/failed/idle 等 stage 可重新派工；复用原 Executor project |
| Restart | `restart_assignment`：结束旧 Assignment，新 Assignment 带 recovery note |
| Recover | `recover_assignments`：host restart 后把 running Assignment 标 failed，Ticket 保持 open + person/failed，可 retry |
| Attention | `report(blocked, question=...)` 自动创建 Attention；`answer_attention` 后回到 working/queued |
| Ticket API | `GET /superagent/sources`、`GET /superagent/tickets`、`GET /superagent/tickets/{id}` |
| Action API | `POST /tickets/{id}/retry`、`POST /tickets/{id}/stop`、`POST /assignments/{id}/restart`、`POST /assignments/{id}/reports`、`POST /attentions/{id}/answer`、`POST /superagent/recover` |

## 验证

- `tests/test_superagent.py` 新增：
  - blocked 后 retry 生成新 Assignment
  - recover running Assignment → Ticket person/failed → retry 成功
  - Attention 创建/回答后 Ticket 回到 working/queued
- `tests/test_api.py` 新增 Ticket API 全链路：
  - list → detail → report(blocked+question) → answer → stop
- 全量 **146 passed**，ruff/mypy 全绿

## 边界

1. Recover 采取安全策略：不自动重跑，标记 failed 后由人/API retry；DSH 的自动新 Assignment 留到后续。
2. PR/CI 生命周期尚未建模（Ticket ready 仍直接 completed）。
3. 无 Panel；API 已为 P5 准备。
4. 没有 worker 自动上报 Report 的桥接（P4 通过 API 手动 report；后续接 Executor 回调）。

## 下一步（P5）

- Panel：Overview / Source / Trigger / Eval / Execution / Settings
- 把现有“任务”UI 降级为 Executor Sessions 调试页
- 用 P4 API 展示 Ticket 列表/详情/Attention/retry
