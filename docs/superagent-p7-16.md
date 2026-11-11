# P7.16 Candidate 优先级

**状态**：完成（2026-11-11）

## 交付

### Schema v6

`0006_candidate_priority.sql`：

- `sa_candidates.priority INTEGER NOT NULL DEFAULT 0`
- 索引 `(state, priority DESC, created_at)`

### 队列

- `RouterEngine.enqueue_candidate(priority=0)`
- `list_candidates` 排序：`priority DESC, created_at`
- Main Session 的 `run_once` 自然先处理高优先级 candidate
- API `POST /superagent/candidates` 支持 `priority` 0–100
- Router tab 显示 Priority 列

## 验证

- `test_candidate_priority_order`：priority=9 排在 priority=0 前。
- schema 迁移测试更新到 v6。
- 全量 **177 passed**；ruff/mypy 全绿；`pnpm build` 成功。

## 仍未完成

1. reply / attention。
2. orchestrator_eval。
3. Priority 目前外部传入；Source 规则尚未自动映射优先级。
4. SSE payload 仍较大。
