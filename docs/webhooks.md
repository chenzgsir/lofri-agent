# GitHub Webhook 自动预评审

> 状态：v0.2 Source/Webhook MVP。GitHub PR 事件 → 自动创建评审 Thread → 自动运行。

## 流程

```
GitHub PR event
  → POST /api/v1/webhooks/github
  → HMAC-SHA256 校验（X-Hub-Signature-256）
  → X-GitHub-Event=pull_request，action ∈ {opened, synchronize, reopened}
  → 按项目 policy.github_repo 匹配项目
  → 创建 review Thread（base/head 来自 payload）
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
   ```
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

1. **Webhook 不会拉取代码**：Lofri 只创建评审任务，workspace 必须是已同步的 clone，且本地存在 `base`/`head` 分支（CI/定时任务先 `git fetch`）。
2. 去重是**进程内内存**（最近 1000 个 `X-GitHub-Delivery`）；服务重启/多进程可能重复创建。后续可加 `webhook_deliveries` 表。
3. 只处理 `pull_request` 的 opened/synchronize/reopened；`ping` 返回 pong；其他事件忽略。
4. 不做 GitHub App 安装/权限管理，secret 由环境变量注入；不记录 secret/签名。
5. 自动运行使用服务端 LLM 配置与 `max_steps=32`。

## 验证

- `tests/test_api.py::test_github_webhook`：签名校验、项目映射、创建 thread、重复 delivery 忽略、错误签名 401、缺 secret 503。
- 本地创建 Thread 后仍可在任务详情/审批页正常操作。
