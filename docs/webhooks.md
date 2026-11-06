# GitHub Webhook 自动预评审

> 状态：v0.2 Source/Webhook MVP。GitHub PR 事件 → 自动创建评审 Thread → 自动运行。

## 流程

```
GitHub PR event
  → POST /api/v1/webhooks/github
  → HMAC-SHA256 校验（X-Hub-Signature-256）
  → X-GitHub-Event=pull_request，action ∈ {opened, synchronize, reopened}
  → 按项目 policy.github_repo 匹配项目
  → 可选：git fetch base + refs/pull/<N>/head
  → 创建 review Thread（base/head 来自 payload 或 fetch 结果）
  → RunManager 自动启动
```

返回 `202`：
```json
{"ok": true, "thread_id": "th_...", "run_state": "running", "repo": "owner/repo", "pr": 5, "base": "main", "head": "feature"}
```

## 配置

1. 项目映射（本地仓库路径需要已有 base/head 分支）：
   ```bash
   uv run lofri project set myrepo --github-repo owner/repo
   # 可选：webhook 触发时自动 fetch base 与 refs/pull/<N>/head
   uv run lofri project set myrepo --github-repo owner/repo --github-auto-fetch
   ```
   自动 fetch 会使用 workspace 自己配置的 remote/凭据（Lofri 不注入 Token），
   成功后将评审 ref 设为 `origin/<base>` 与 `origin/pr-<N>`（PR 引用不存在时回退 `origin/<head>`）。
2. Webhook secret（只在服务进程环境）：
   ```powershell
   $env:GITHUB_WEBHOOK_SECRET = "随机长字符串"
   uv run lofri web
   ```
   未设置 secret 时端点返回 **503**（fail-closed）。
3. GitHub 仓库 → Settings → Webhooks → Add webhook：
   - Payload URL：`https://<你的公网地址>/api/v1/webhooks/github`
   - Content type：`application/json`
   - Secret：同 `GITHUB_WEBHOOK_SECRET`
   - Events：**Pull requests**
4. 本地开发可用 ngrok/cloudflared 暴露 `127.0.0.1:8420`。

## 重要限制

1. **默认不 fetch**：只有项目 policy 打开 `github_auto_fetch` 才会拉 refs；否则 workspace 必须已同步 base/head 分支，且本地存在同名 branch。
2. 去重已落库：`webhook_deliveries` 表（migration 0003），服务重启/多进程共享 SQLite 时同样有效；失败创建会释放占位以便 GitHub 重试。
3. 只处理 `pull_request` 的 opened/synchronize/reopened；`ping` 返回 pong；其他事件忽略。
4. 不做 GitHub App 安装/权限管理，secret 由环境变量注入；不记录 secret/签名。
5. 自动运行使用服务端 LLM 配置与 `max_steps=32`；自动 fetch 失败返回 502，让 GitHub 重试。

## 验证

- `tests/test_api.py::test_github_webhook`：签名校验、项目映射、创建 thread、持久化去重、错误签名 401、缺 secret 503。
- `tests/test_git_sync.py`：PR head ref 拉取、fallback 到 head 分支。
- 本地创建 Thread 后仍可在任务详情/审批页正常操作。
