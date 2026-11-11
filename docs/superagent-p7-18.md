# P7.18 Candidate Aging / 公平调度

**状态**：完成（2026-11-11）

## 交付

- `list_candidates` 计算 `effective_priority`：
  ```text
  effective = priority + min(50, age_minutes // 10)
  ```
- 仅对 `queued` / `delivered` 计算 aging。
- 排序改为：
  ```text
  effective_priority DESC, created_at ASC
  ```
- Main Session / Router API / UI 都使用有效优先级。
- Router tab 增加 Effective 列。

## 验证

- `test_candidate_priority_ages`：
  - 低优先级旧 candidate（2020）有效优先级超过新 candidate priority=9
  - 排序正确
- 全量 **178 passed**；ruff/mypy 全绿；`pnpm build` 成功。

## 仍未完成

1. reply / attention。
2. orchestrator_eval。
3. Aging 参数固定；未做成 Source/Project 配置。
4. SSE payload 较大。
