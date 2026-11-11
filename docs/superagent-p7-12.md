# P7.12 Main Session Read 工具

**状态**：完成（2026-11-11）

## 交付

Main Session 新增 `read` 工具，允许 Router 在决策前读取：

- `ticket`：Ticket detail（Mandate/Assignment/Report）
- `thread`：Superagent thread + 最近 40 条消息
- `candidate`：完整 candidate card

### 循环

```text
LLM read(...) → tool result 持久化 → 下一轮 LLM
LLM route(...) → RouteDecision → Ticket
```

- 最多 4 轮，避免无限读取。
- read 结果截断 6000 字符。
- 读失败以 `{"error": ...}` 返回给模型，不中断路由。
- 最终仍可回退 `auto_route`。

## 验证

- `test_main_session_reads_context_before_route`：
  - fake LLM 先 read candidate，再 route accept
  - 断言 Main Session 出现 `role=tool`、`tool=read`
- 全量 **174 passed**；ruff/mypy 全绿。

## 仍未完成

1. reply / ticket note 工具。
2. orchestrator_eval（推断候选由 Main Session 评估）。
3. Router tab SSE。
4. 结构化审批表单。
