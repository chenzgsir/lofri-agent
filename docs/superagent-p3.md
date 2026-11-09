# P3 — Eval Policy、Mandate 重校验与 PR Review Source

**状态**：完成（2026-11-09）

## 交付

| 能力 | 实现 |
| --- | --- |
| Gate | allowlist / bot list / admission `unlisted: inferred`；未准入直接 ignore |
| Strength | explicit（allowlist 明确请求）；inferred（bot 或 admission 允许的非列表用户） |
| Assessment | 按 Policy rules 的 `keywords` 对 trigger title/body 做确定性匹配 |
| Accept mode | `off` / `observe` / `auto`：observe 记录 “would accept” 但不建单；auto 才接受 inferred |
| Mandate | 记录 policy_version、strength、matched rules；ticket 创建时绑定 |
| Resume 重校验 | inferred Mandate 要求当前 policy mode=auto 且 matched rules 仍启用；否则 Conflict |
| PR Review Source | `pull_request_review_comment` / `pull_request_review` → Trigger → 同一 Ticket 或新 Ticket |
| Webhook | 新事件加入签名 webhook 路由 |

## 验证

- `tests/test_superagent.py` 新增：
  - observe：inferred candidate 记录 would accept，不建 Ticket
  - off：inferred candidate 被忽略
  - auto：inferred candidate 建 Ticket；policy 改 observe 后 resume 被拒绝
- `tests/test_superagent_github.py` 新增：
  - PR review comment 创建 Ticket
- 全量 **142 passed**，ruff/mypy 全绿

## 边界

1. Assessment 目前是 **确定性关键词规则**，不是 LLM 研判；后续可替换为 LLM assessor。
   - **P6.2 更新**：已新增 `LLMAssessor`（模型选规则 + 关键词 fallback）。
2. Admission 只实现 `unlisted: inferred`；完整 admission table / membership sync 未做。
3. Policy 变更不会主动通知 live Ticket；只在 resume 时重校验。
4. CI Source 事件（check_run 等）尚未接入。
5. 无 Panel/API 列表。

## 下一步（P4）

- Assignment/retry/restart/recovery、Report 状态机、Attention
- PR/CI 事件的进一步生命周期
