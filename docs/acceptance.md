# v0.2 验收清单

> 目标：证明"本地持久 Agent 运行时 + Web 交互 + 审批/沙箱 + PR 预评审 + MCP + Webhook"形成闭环。

## 一键质量门

```bash
uv sync
uv run ruff check .
uv run mypy lofri
uv run pytest
uv run lofri selfcheck
```

`selfcheck` 输出 `PASS/WARN/FAIL`；有 `FAIL` 时退出码为 1。WARN 允许（例如未配置 MCP/Webhook）。

## 场景验收

### 1. 持久执行 / 崩溃恢复
```bash
uv run lofri demo
```
预期：scripted LLM 写文件 → 子进程硬退出 → recover → 新 Worker 续跑到 COMPLETED。

### 2. Web 交互
```bash
uv run lofri web --open
```
- 仪表盘/任务/审批/预评审/项目/模型页可打开；
- 新建任务 → 运行 → SSE 时间线实时更新；
- 产物可预览/下载；
- 审批页批准后自动续跑。

### 3. 审批 + 沙箱
- 新建任务，目标要求调用 `shell_exec echo approval-ok`；
- 预期 `WAITING_APPROVAL` → 批准 → 自动续跑 → COMPLETED；
- 工具结果包含 `sandbox=local|os|docker`；local 带"不是安全边界" warning；
- `uv run lofri sandbox` 显示本机可用后端。

### 4. PR 预评审
```bash
uv run lofri review --project review-demo --base main --head feature
uv run lofri run <thread-id>
```
- 产出 `review.json` + `review.md`；
- 任务详情渲染 verdict、分级 comments、测试建议。

### 5. GitHub Review（可选）
```bash
uv run lofri github review <thread-id> --repo owner/repo --pr N   # dry-run
```
- dry-run 输出 event/body；
- 配置 `GITHUB_TOKEN` 后 `--post` 真实发布；
- 自己的 PR 会自动降级为 `COMMENT`。

### 6. MCP（可选）
```bash
uv run lofri mcp --discover
```
- 配置 `<LOFRI_HOME>/mcp.json` 后列出 `mcp_<server>_<tool>`；
- 任务中可调用；审批默认开启。

### 7. Webhook（可选）
```bash
uv run lofri project set <project> --github-repo owner/repo --github-auto-fetch
$env:GITHUB_WEBHOOK_SECRET="..."
uv run lofri web
```
- 签名 ping → 202 pong；错误签名 401；
- `pull_request` opened/synchronize/reopened 自动创建评审 Thread；
- delivery 落库去重；`lofri webhook prune --days 30` 清理。

## v0.2 退出标准

- [ ] 质量门全绿（170 tests）
- [ ] 上述 1–3 必跑通；4 必跑通；5–7 至少各验证一次 dry-run/本地
- [ ] 无 `FAIL` selfcheck 项
- [ ] README/进度/文档与实现一致
