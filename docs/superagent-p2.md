# P2 — GitHub Source 垂直切片

**状态**：完成（2026-11-09）

## 交付

| 能力 | 实现 |
| --- | --- |
| GitHub intake | `POST /api/v1/webhooks/github` 识别 `issues` / `issue_comment`，投递到 Superagent Source |
| Trigger 幂等 | 同一 `x-github-delivery` 不会重复建 Ticket |
| Allowlist Eval | Source policy 的 allowed 列表；非 allowlist 只记录 ignore，不建 Ticket |
| 同一 Thread 归并 | issue_comment 自动挂到已有 Ticket，不重复建 Ticket |
| Executor 派工 | Ticket → Assignment → 现有 `ThreadService` 创建 Executor Thread |
| Worktree 隔离 | Source 配置 `repo_workspace + worktree_root` 时为每个 Ticket 创建独立 worktree/project；follow-up 复用原 project |
| Channel 回执 | `add_issue_comment`（默认 dry-run，避免误发真实评论） |
| API 测试 | HMAC 签名 + 真实 webhook route 覆盖 |

## 验证

- `tests/test_superagent_github.py`：5 passed
  - issue webhook → ticket/assignment/thread/reply
  - non-allowlisted actor ignored
  - duplicate delivery no duplicate ticket
  - issue_comment same thread/ticket
  - worktree project + follow-up reuse
- `tests/test_api.py::test_superagent_issue_webhook`：签名 webhook 端到端
- 全量 **138 passed**，ruff/mypy 全绿

## 边界

1. 只处理 Issue 与 issue_comment；PR review comment / CI 事件留到 P3/P6。
2. `channel_dry_run` 默认 true；真实发评论需显式配置 false + token。
3. Eval 仍是显式 allowlist，没有 gate/assessment/accept mode。
4. 没有 Panel/API 列表；Ticket 通过 webhook 响应和数据库查看。
5. 没有自动启动 Executor Worker（只创建 Executor Thread；运行由现有 API/后续调度负责）。

## 下一步（P3）

- Eval gate + assessment + accept mode（off/observe/auto）
- Mandate 重校验 on resume
- PR/CI Source 事件
