# P7.9 Approval 安全策略

**状态**：完成（2026-11-11）

## 交付

### 命令风险分类

文件：[lofri/service/command_risk.py](lofri/service/command_risk.py)

分类：

- `read`
- `write`
- `external`
- `destructive`
- `unknown`

覆盖：

- `rm / del / erase / rmdir / rd`
- `git reset --hard / clean -f / push --force / checkout --`
- `DROP/TRUNCATE TABLE`
- `mkfs / diskpart / shutdown / format`
- `curl | sh`
- `git push / npm publish / pip install / gh pr`

### API

- `ApprovalOut.risk_class` 返回命令风险。
- `DecideApprovalRequest.ack_destructive`。
- 批准 `destructive` 命令但未带 `ack_destructive` → **409**。
- 拒绝（reject）不受影响。

### UI / CLI

- 审批页显示风险标签；破坏性命令会弹 `window.confirm` 后才发送 ack。
- `lofri approve` 新增 `--ack-destructive`；缺失时 CLI 直接拒绝。
- `lofri approvals` 显示 `risk / risk_class`。

## 验证

- `tests/test_command_risk.py`：分类测试。
- `tests/test_api.py::test_approval_destructive_requires_ack`：
  - risk_class=destructive
  - 无 ack → 409
  - 有 ack → 200
- 全量 **170 passed**；ruff/mypy 全绿；`pnpm build` 成功。

## 仍未完成

1. input steer、Main Session 工具集、SSE。
2. risk 分类是启发式，未知命令不会被视为安全。
3. UI 使用浏览器 confirm，不是结构化审批表单。
