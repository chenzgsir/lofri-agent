# Lofri

**Local-first, durable agent runtime.** 本地优先、可断点续跑、可审计的 Agent 运行时。

> 当前状态：**S0 + M1.5 + M2 + M2.5 + M2.6 + M3 + M3.1 + M4 + M5 + M7 + M8 + M9（v0.2）+ M9b/M10/M11 基础 + Dogfood PR #2/#3 + Superagent P1–P9（Router/Main Session/Effect/Passes/Relay/Slot/Steer/SSE/Approval/Priority/Aging/Preflight/Provisioning/Office 工具/项目级 env 隔离）+ 简单模式（自然语言指挥 + 待办 + 富任务卡）**。已可运行：持久执行内核、真实子进程 Worker、多厂商 LLM Agent、审批 Gate、沙箱分层、Web UI、简单/专家双模式、PR 预评审、MCP、GitHub Webhook、自检/验收、Issue→PR、黄金任务集、审计/备份、离线安装、Superagent 全链路、**自适应 capability preflight + lock/hash provisioning + 项目 env + 默认 workspace 隔离 + 原生 Office 工具 + 附件/项目详情/追加迭代/异步工具作业**。验收指南：[docs/superagent-acceptance.md](./docs/superagent-acceptance.md)。产品验证报告：[docs/product-validation.md](./docs/product-validation.md)。简单模式设计：[docs/design/simple-mode-ui.md](./docs/design/simple-mode-ui.md)。
> 设计文档：[design_proposal.md](./design_proposal.md) ｜ 开发计划：[development_plan.md](./development_plan.md) ｜ 验收：[docs/acceptance.md](./docs/acceptance.md) ｜ Issue→PR：[docs/issue-to-pr.md](./docs/issue-to-pr.md) ｜ 审计：[docs/audit.md](./docs/audit.md) ｜ 离线：[docs/offline.md](./docs/offline.md) ｜ 复用地图：[docs/reuse-map.md](./docs/reuse-map.md) ｜ 沙箱：[docs/sandbox.md](./docs/sandbox.md) ｜ MCP：[docs/mcp.md](./docs/mcp.md) ｜ Webhook：[docs/webhooks.md](./docs/webhooks.md) ｜ 进度：[docs/progress.md](./docs/progress.md)

## 快速开始

```bash
# 需要 Python 3.12+ 与 uv
uv sync

# 初始化数据目录（默认 ~/.lofri，可用 LOFRI_HOME 覆盖）
uv run lofri init

# 一键演示：提交任务 → 子进程 Worker 硬退出（kill -9）→ 恢复 → 新 Worker 续跑完成
uv run lofri demo

# 查看任务与事件
uv run lofri ls
uv run lofri show <thread-id>
```

`demo` 会创建一个临时工作区，用 scripted LLM 演示"Agent 调工具写文件 + 子进程被杀 + 恢复续跑"。

## Web UI

```bash
# 启动本地服务（API + UI）
uv run lofri web            # http://127.0.0.1:8420  /  API 文档 /api/docs

# 前端开发模式（可选）
cd web && pnpm install && pnpm dev   # http://127.0.0.1:5173（代理 /api 到 8420）
cd web && pnpm build                 # 构建到 web/dist，后端自动托管
```

打开 `http://127.0.0.1:8420/` 默认进入**简单模式**；右上角可随时切到**专家模式**（即完整控制台）。

### 简单模式（默认）

一个输入框 + 任务卡片墙，面向"直接把事交给它"的日常使用：

- **自然语言指挥**：输入需求后自动判断是直接回答（问答）还是创建任务（执行）；也可手动锁定 `自动 / 执行 / 问答`。
- **可选项目与附件**：指定项目后在该项目工作区执行；支持附带文本、图片与文件夹，随任务一起提交。
- **富任务卡**：单行横向滚动（支持滚轮横向滚动），展示状态、轮次、token/USD；完成展示结果摘要，失败直接给出错误原因；支持追加要求继续执行。
- **待办**：右侧集中列出待审批事项，点击滚动定位并高亮对应审批卡；没有待办时给出空状态说明。
- **项目**：显示项目数量，列表内部滚动；点击可查看目录树、沙箱后端与信任等级等详情。
- **模型与主题**：顶部可切换厂商/模型（对新任务生效），支持浅色/深色主题。

![简单模式 · 任务卡](docs/screenshots/simple-mode-cards-2026-12-03.png)
![简单模式 · 待办](docs/screenshots/simple-mode-todo-2026-12-03.png)

### 专家模式

页面：Superagent、仪表盘（运行/排队/完成/失败/待审批/Token + 最近任务 + 系统与模型）、任务列表（筛选/新建/运行）、任务详情（实时时间线 SSE、步骤、模型消息、产物下载/预览/追加迭代）、**预评审（PR diff → review.md）**、**审批（高风险工具暂停、批准并继续/拒绝）**、项目（沙箱/信任等级/目录详情）、模型（厂商/模型选择、连接测试）。

![仪表盘](docs/screenshots/dashboard.png)
![审批](docs/screenshots/approvals.png)
![预评审](docs/screenshots/review.png)

## PR 预评审

```bash
# CLI：创建评审线程（再 lofri run <id>），或直接在 Web 的“预评审”页发起
uv run lofri review --project myrepo --base main --head feature --focus "重点看边界条件"
```

Agent 会：`git diff base...head` → 读上下文 →（需要时）跑测试（触发审批，走沙箱）→ 调用 `review_submit` 提交结构化评审（verdict / 分级 comments / 测试建议），自动生成 `review.json` 与 `review.md` → finish。任务详情直接渲染 verdict、comment 级别/文件行号/建议；产物可预览或下载。

评审结果可发布到 GitHub PR：

```bash
export GITHUB_TOKEN=...   # 只在父进程读取，不落日志
# 默认 dry-run：只打印 payload；--post 才真正发送
uv run lofri github review <thread-id> --repo owner/name --pr 123
uv run lofri github review <thread-id> --repo owner/name --pr 123 --post
```

也可以在任务详情"发布到 GitHub"卡片里先预览、再发布；`--inline` 会把评论挂到 diff 行（行号不在 hunk 内时 GitHub 会拒绝）。

> GitHub 不允许对自己的 PR 使用 `REQUEST_CHANGES`/`APPROVE`（422）；Lofri 会自动降级为 `COMMENT`，内容与 verdict 不变。团队 PR（作者不是你）不会触发降级。

![结构化评审](docs/screenshots/review-result.png)
![GitHub 发布](docs/screenshots/github-publish.png)

## 沙箱与信任等级

审批管"要不要执行"，沙箱管"执行时能碰什么"。三种后端：

| 后端 | 隔离 | 适用 |
| --- | --- | --- |
| `local` | 无（**不是安全边界**） | 本机开发、可信仓库 |
| `os` | Linux bubblewrap / macOS Seatbelt | 内网可信代码 |
| `docker` | 禁网、只读根、非 root、cap-drop、资源限额 | 不可信代码、CI |

```bash
uv run lofri sandbox                                   # 检测本机可用后端
uv run lofri project set demo --sandbox os --trust trusted
uv run lofri project set demo --sandbox docker --trust untrusted --image python:3.12-slim
```

信任等级：`dev`（默认，local 允许）/ `trusted`（禁止 local，优先 os）/ `untrusted`（必须 docker）。配置的后端不可用时 **fail-closed**，不会静默降级。详见 [docs/sandbox.md](./docs/sandbox.md)。

## MCP Client

支持外部 MCP Server（stdio）。配置在 `<LOFRI_HOME>/mcp.json`，工具以 `mcp_<server>_<tool>` 暴露给模型，默认需要审批：

```json
{
  "servers": [
    {"name": "demo", "command": "python", "args": ["server.py"], "tools": ["add"], "approval": true}
  ]
}
```

```bash
uv run lofri mcp              # 查看配置
uv run lofri mcp --discover   # 拉起 server 并列出工具
```

详见 [docs/mcp.md](./docs/mcp.md)。MCP server 的 `command` 属于本地代码执行，只使用可信配置。

## GitHub Webhook

PR opened/synchronize/reopened 自动创建评审任务：

```bash
uv run lofri project set myrepo --github-repo owner/repo
# 可选：webhook 触发时自动 fetch PR refs（使用 workspace 自己的 remote/凭据）
uv run lofri project set myrepo --github-repo owner/repo --github-auto-fetch
export GITHUB_WEBHOOK_SECRET=随机长字符串   # PowerShell: $env:...
uv run lofri web
```

GitHub Webhook URL：`https://<公网地址>/api/v1/webhooks/github`，事件选 **Pull requests**。签名缺失/错误会被拒绝（fail-closed）；delivery 落库去重；默认不 fetch，打开 `github_auto_fetch` 后评审 ref 为 `origin/<base>` 与 `origin/pr-<N>`。详见 [docs/webhooks.md](./docs/webhooks.md)。

## 支持的 LLM 厂商

内置 **19 个厂商/入口**：OpenAI、Anthropic、DeepSeek、Google Gemini、Groq、Mistral、xAI、Moonshot/Kimi、Qwen、GLM、SiliconFlow、OpenRouter、**OpenCode Go**、Together、Fireworks、Ollama、vLLM、LM Studio、Azure OpenAI，另支持 `custom`（任意 OpenAI 兼容端点）与 `scripted`（离线演示）。
协议族：OpenAI 兼容 + Anthropic 原生 Messages + Azure。完整矩阵与新增厂商步骤见 [docs/llm-providers.md](./docs/llm-providers.md)。
本机若已装 DeepSeek Harness，可自动复用其 `~/.dsh/.credentials.yaml` 中的 Key（`LOFRI_DSH_CREDENTIALS=0` 可关闭），`llm info` 会显示 `key_src=dsh`。

```bash
uv run lofri llm providers                 # 厂商列表
uv run lofri llm models --provider deepseek
uv run lofri llm models --provider openai --refresh   # 实时拉取并缓存
uv run lofri llm use deepseek --model deepseek-reasoner   # 持久化选择
uv run lofri llm info                      # 当前解析结果
uv run lofri llm test                      # 连通性 + token 计量
uv run lofri run <thread-id> --provider openai --model gpt-4.1-mini
```

Key 只在父进程（Worker 子进程拿不到）；支持厂商标准环境变量（`DEEPSEEK_API_KEY`、`OPENAI_API_KEY`…）或 `LOFRI_LLM_API_KEY`：

```bash
# Ollama（本机）
export LOFRI_LLM_PROVIDER=ollama
export LOFRI_LLM_MODEL=qwen2.5:14b

# 或任意 OpenAI 兼容端点
export LOFRI_LLM_PROVIDER=custom
export LOFRI_LLM_BASE_URL=http://127.0.0.1:9000/v1
export LOFRI_LLM_MODEL=my-model
```

## 常用命令

| 命令 | 说明 |
| --- | --- |
| `lofri init` | 初始化数据库与数据目录（自动迁移） |
| `lofri project add <name> --path <dir>` | 创建项目（工作目录） |
| `lofri project set <name> [--sandbox] [--trust] [--image]` | 设置沙箱/信任等级 |
| `lofri sandbox` | 查看本机可用沙箱后端 |
| `lofri project ls` | 项目列表 |
| `lofri submit <title> --project <name> [--input <text>]` | 提交任务（Thread） |
| `lofri review --project <name> [--base] [--head] [--focus]` | 创建 PR 预评审线程 |
| `lofri github review <thread-id> --repo owner/name --pr N [--post] [--inline]` | 预览（默认 dry-run）或发布 PR Review |
| `lofri mcp [--discover]` | 查看 MCP 配置 / 拉起 server 列出工具 |
| `lofri selfcheck` | v0.2 环境/能力自检（FAIL 退出 1） |
| `lofri eval` | 确定性黄金任务集（fs/approval/review/mcp） |
| `lofri webhook prune [--days N]` | 清理旧 webhook delivery |
| `lofri worktree create --project P --branch B [--name N]` | 创建隔离 worktree 并注册项目 |
| `lofri implement --project P --issue-file issue.md` | 创建 Issue→PR 实现任务 |
| `lofri github create-pr --repo O/R --head B --base main --title T [--post]` | 预览/创建 GitHub PR |
| `lofri audit export -o audit.jsonl [--thread]` | 导出线程现场（审计/回放） |
| `lofri backup -o backup.db --force` | SQLite 一致性备份 |
| `lofri run <thread-id> [--max-steps N] [--crash-after N]` | LLM Agent 循环；`--crash-after` 让 Worker 真实硬退出；`--fake` 回退 3 步假 Worker |
| `lofri approvals [--status pending]` | 查看待审批/历史审批 |
| `lofri approve <approval-id> [--reject] [--reason]` | 批准或拒绝高风险工具调用 |
| `lofri web [--host] [--port] [--open]` | 启动 Web API + UI（默认 127.0.0.1:8420） |
| `lofri llm providers` | 厂商列表（协议、默认模型、Key 环境变量、base_url） |
| `lofri llm models [--provider] [--refresh] [--tools-only]` | 模型目录（内置 + 实时拉取 + 本地缓存） |
| `lofri llm use <provider> [--model] [--base-url]` | 持久化选择到 `<LOFRI_HOME>/llm.json` |
| `lofri llm info` | 当前解析结果（provider/model/base/key/source） |
| `lofri llm test [--provider] [--model]` | 验证端点（连通性、模型名、token 用量） |
| `lofri recover [--force]` | 恢复过期租约，把 RUNNING 线程归位 |
| `lofri show <thread-id> [--events N]` | 查看状态、步骤与事件 |
| `lofri ls [--status S]` | 任务列表 |
| `lofri doctor` | 自检：数据库、WAL、表、数据目录 |
| `lofri demo` | 端到端演示（含崩溃→恢复→续跑） |

## 开发

```bash
uv run ruff check .
uv run mypy lofri
uv run pytest
```

- 代码边界：业务层不直接写 SQL；SQL 只出现在 `lofri/store/`。
- 复用优先：新增依赖或自研模块前，先对照 [docs/reuse-map.md](./docs/reuse-map.md)（G6 复用审计）。
- 持久化/并发改动必须有故障注入测试（`tests/test_recovery.py` 是模板）。

## 目录

```
lofri/
  cli.py                # typer CLI（init/project/submit/run/recover/show/ls/doctor/demo）
  config.py             # pydantic-settings（LOFRI_*）
  ids.py timeutil.py    # 可排序 ID、UTC 毫秒时间
  rpc/                  # JSONL RPC 帧（父 ↔ 子）
  llm/                  # 厂商注册表 + OpenAI/Anthropic 适配 + 模型发现 + DSH 凭据桥
  tools/                # 工具 schema 与父进程执行（fs_read/fs_write/fs_list/finish）
  store/                # SQLite：连接、迁移、Repository
  events/               # 事件模型与类型
  service/              # 状态机、线程服务
  scheduler/            # 租约、恢复
  runner/               # supervisor（父）+ worker_main（子）+ fake（进程内测试）+ async_jobs
  sandbox/              # Sandbox 后端：local / OS(bwrap/Seatbelt) / Docker
  server/               # FastAPI REST + SSE + 静态 UI 托管（含 simple/command、附件、项目详情）
  superagent/           # 控制面：router/session/passes/steer/planner/watchdog/feishu
tests/                  # 单元 + 恢复 + supervisor + LLM + API + CLI + 简单模式测试
web/                    # Vue3 + Naive UI 前端（pnpm dev / build；简单模式 / 专家模式）
  src/views/SimpleMode.vue   # 默认入口：输入框 + 任务卡 + 待办 + 项目
  src/components/ModeSwitch.vue
```

## 许可证

Apache-2.0（见 `LICENSE`，S0 阶段待补文件）。
