# Superagent 验收指南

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

## 当前演示数据

- **Demo: add health check** — stage `person/answer`，有 1 个待回答问题
- **Acceptance: add health check** — 由本机签名 GitHub webhook 创建，stage `working`
- 2 个 Source，1 个 Open Attention

## 可体验路径

### 1. Overview

- 查看 Open Tickets / 需要人 / Open Attention / Sources。
- “需要你处理”列出 person/* stage 的 Ticket。
- “待回答的问题”可直接回答。

### 2. Execution

- 查看 Ticket 列表、stage、outcome。
- 详情展示 Assignment、Executor Thread、Attention。
- blocked/failed Ticket 可“重试”；open Ticket 可“停止”。
- 回答 Attention 后 Ticket 回到 `working/queued`。

### 3. Source

- 查看 Source 配置与 allowlist。
- “新建 Source”可配置：
  - repo
  - executor project
  - worktree root（可选）
  - allowlist
  - unlisted 是否 inferred

### 4. Settings

- 查看/编辑 Policy：
  - mode: off / observe / auto
  - rules JSON
- 发布新 Policy 会创建新版本并复制 Source 策略。

### 5. Trigger / Eval

- Trigger：选择 SA Thread，查看 Triggers、Evals、Ticket。
- Eval：查看最近 Decisions、strength、matched rules、reason。

## 本机签名 webhook 复现

```powershell
$body='{"action":"opened","issue":{"id":900001,"number":43,"title":"Acceptance: docs","body":"Please update docs","user":{"login":"alice"}},"repository":{"full_name":"acceptance/demo"}}'
$bytes=[Text.Encoding]::UTF8.GetBytes($body)
$hmac=[Security.Cryptography.HMACSHA256]::new([Text.Encoding]::UTF8.GetBytes('dev-secret'))
$sig='sha256='+([BitConverter]::ToString($hmac.ComputeHash($bytes)) -replace '-','').ToLower()
Invoke-WebRequest 'http://127.0.0.1:8420/api/v1/webhooks/github' -Method Post `
  -Body $bytes -ContentType 'application/json' `
  -Headers @{'x-github-event'='issues';'x-github-delivery'='acceptance-delivery-2';'x-hub-signature-256'=$sig}
```

前提：已存在 repo 为 `acceptance/demo` 的 Source，且 allowlist 含 `alice`。

## 已知限制（验收时请知悉）

1. **真实公网 GitHub webhook** 需要公网可达 URL；本地验证使用同格式 HMAC 签名请求，不是从 github.com 实际投递。
2. PR/CI 完整生命周期未建模，`ready` Report 直接完成 Ticket。
3. Recover 不自动重启 Executor，需要人工 retry。
4. Assessment 是关键词规则，不是 LLM 研判。
5. Source/Policy 编辑是基础版，没有 membership sync / admission table 编辑器。

## 自动化验证

```powershell
uv run pytest -q          # 147 passed
uv run ruff check .
uv run mypy lofri
cd web; pnpm build
```
