# P7.15 结构化审批详情

**状态**：完成（2026-11-11）

## 交付

审批页新增“查看”详情 modal：

- 审批 ID / Thread / 工具 / 风险 / 原因
- 完整参数 JSON（NCode，可滚动）
- destructive 风险显示红色 Alert
- destructive 命令必须勾选“我确认这是有意执行的破坏性操作”才能批准
- 关闭 / 拒绝 / 批准并继续

表格内快捷批准仍保留；destructive 仍会二次确认。

## 验证

- `pnpm build` 成功。
- 全量后端 **176 passed**；ruff/mypy 全绿。
- 未新增后端行为；复用 `ApprovalOut.risk_class` 与 `ack_destructive`。

## 仍未完成

1. reply / attention 工具。
2. orchestrator_eval。
3. 队列优先级。
4. SSE payload 仍较大。
