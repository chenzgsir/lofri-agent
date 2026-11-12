# Superagent 验收指南

> 当前版本：schema v6 / 182 tests（2026-11-11）

## 启动

```powershell
cd E:\project\SlomwAgent
$env:LOFRI_HOME='E:\project\SlomwAgent\.ui-home'
$env:LOFRI_LLM_PROVIDER='opencode-go'
$env:LOFRI_LLM_MODEL='deepseek-v4.1-flash'
$env:GITHUB_WEBHOOK_SECRET='dev-secret'
uv run lofri web --host 127.0.0.1 --port 8420
```

打开：<http://127.0.0.1:8420/superagent>

## 当前能力

```text
Source → Candidate → Main Session（LLM read/note/reply/route）
  → RouteDecision → Ticket → Mandate → Assignment
  → Effect(launch/delivery/relay) → Executor Thread → Report
  → Ticket ended / Attention / Outbound
```

- Main Session 持久化，Router tab 通过 SSE 刷新
- 显式 candidate 由 LLM Main Session 决策；推断 candidate 走 Eval gate + LLM assessor
- Candidate priority + aging
- Project 级 worker slot
- Approval 风险分类；destructive 需 `ack_destructive`
- Steer 支持运行中 worker
- GitHub Channel 默认 dry-run

## 可体验路径

### 1. Overview

- Open Tickets / 需要人 / Open Attention / Sources
- “需要你处理”列出 person/* stage
- “待回答的问题”可直接回答

### 2. Execution

- Ticket 列表、stage、outcome
- 详情：Assignment、Executor Thread、Attention、Reports
- blocked/failed 可重试；open 可停止
- 回答 Attention 后回到 `working/queued`

### 3. Router

- Main Session 消息 / Candidates / Route Decisions
- “运行 Main Session”“运行 Passes”
- SSE 自动刷新

### 4. Source

- Source 配置、allowlist、candidate priority
- 新建 Source：repo / project / worktree root / allowlist / inferred / priority

### 5. Settings / Trigger / Eval

- Policy mode + rules JSON
- Trigger 列表、Eval Decisions、matched rules、reason

## 本机签名 webhook

```powershell
$body='{"action":"opened","issue":{"id":900001,"number":43,"title":"Acceptance: docs","body":"Please update docs","user":{"login":"alice"}},"repository":{"full_name":"acceptance/demo"}}'
$bytes=[Text.Encoding]::UTF8.GetBytes($body)
$hmac=[Security.Cryptography.HMACSHA256]::new([Text.Encoding]::UTF8.GetBytes('dev-secret'))
$sig='sha256='+([BitConverter]::ToString($hmac.ComputeHash($bytes)) -replace '-','').ToLower()
Invoke-WebRequest 'http://127.0.0.1:8420/api/v1/webhooks/github' -Method Post `
  -Body $bytes -ContentType 'application/json' `
  -Headers @{'x-github-event'='issues';'x-github-delivery'='acceptance-delivery-2';'x-hub-signature-256'=$sig}
```

前提：存在 repo 匹配的 Source，allowlist 含 sender。

## 自动化验证

```powershell
uv run ruff check .
uv run mypy lofri
uv run pytest -q                  # 182 passed
uv run lofri selfcheck
cd web; pnpm build
```

## 已知限制

1. 公网 GitHub webhook 需要公网 URL；本机使用同格式 HMAC 签名请求。
2. PR/CI 完整生命周期未建模，`ready` Report 直接结束 Ticket。
3. Recover 不自动重启 Executor，需要 retry。
4. GitHub Channel 默认 dry-run；无 Feishu/IM adapter。
5. Main Session 工具集有限：read/note/reply/route，尚无完整 eval 工具。
6. Worker 仍可能生成额外文件；goal 明确限制路径时工具层会拒绝越界写入，通用任务仍需人工检查产物。
7. Docker 可用、OS sandbox 不可用时按 fail-closed 选择。
