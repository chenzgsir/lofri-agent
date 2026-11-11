# P7.13 Main Session Note 工具

**状态**：完成（2026-11-11）

## 交付

- `SuperagentService.note_ticket(ticket_id, note)`：
  - 追加 `ticket.note` 事件
  - actor=router
  - 不改变 Ticket 状态
- Main Session 新增 `note` 工具：
  - `ticket_id` + `note`（≤500 字）
  - 工具结果持久化到 `sa_main_messages`
  - 失败以 error 返回，不中断 route
- 工具循环支持：`read` → `note` → `route`。

## 验证

- `test_main_session_notes_ticket_before_route`：
  - fake LLM 先 note 已有 Ticket，再 route accept
  - 断言 `ticket.note` 事件与内容
- 全量 **175 passed**；ruff/mypy 全绿。

## 仍未完成

1. `reply`（Channel/Attention 回复）尚未接入 Main Session。
2. `orchestrator_eval` 仍未由 Main Session 执行。
3. Router tab SSE。
4. 结构化审批表单。
