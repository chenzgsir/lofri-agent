# P7.17 Source 自动优先级

**状态**：完成（2026-11-11）

## 交付

- GitHub Source 配置新增 `candidate_priority`（0–100）。
- Webhook 创建 candidate 时自动使用该优先级：
  ```python
  candidate_priority = clamp(int(config.get("candidate_priority") or 0), 0, 100)
  ```
- 非法值回退 0。
- 前端新建 Source 表单新增 “Candidate priority（0–100）”。
- 与 P7.16 队列排序衔接：`priority DESC, created_at`。

## 验证

- `test_superagent_github.py` fixture 设置 `candidate_priority=7`，断言 candidate priority=7。
- 全量 **177 passed**；ruff/mypy 全绿；`pnpm build` 成功。

## 仍未完成

1. reply / attention。
2. orchestrator_eval。
3. 低优先级饥饿（未实现 aging）。
4. SSE payload 较大。
