# P7.19 Main Session Reply / Outbound

**状态**：完成（2026-11-11）

## 交付

### Service

- `SuperagentService.reply_ticket(ticket_id, body)`：
  - 读取 Ticket 的 origin trigger（repo/number）
  - 读取 Source config（`channel_dry_run`，默认 true）
  - 调用 GitHub `add_issue_comment`（dry-run 可配置）
  - 写 `sa_outbound_messages`
  - 写 `reply.sent` / `reply.failed` 事件
- `SuperagentService.list_outbound(ticket_id)`。

### Main Session

新增 `reply` 工具：

```json
{ "ticket_id": "...", "body": "..." }
```

- 仅用于 human-facing update
- 结果持久化为 Main Session tool message
- 失败以 error 返回，不中断后续 route

### Repository

新增：

- `create_outbound_message`
- `get_outbound_message`
- `list_outbound_messages`

## 验证

- `test_reply_ticket_uses_source_channel`：
  - monkeypatch GitHub comment
  - 断言 repo/number/dry_run
  - 断言 outbound status=dry_run
- 全量 **179 passed**；ruff/mypy 全绿。

## 仍未完成

1. 真实 Channel 发送（当前 GitHub dry-run；无 Feishu/IM adapter）。
2. Attention 的 reply routing（问题 → 人工频道）。
3. orchestrator_eval。
4. SSE payload 较大。
