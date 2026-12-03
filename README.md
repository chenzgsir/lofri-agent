# Lofri

本地优先、可断点续跑的 Agent 运行时。

Lofri 把 SuperAgent 的设计概念落到了本地运行时：事件驱动、工单授权、单一事实源。它不是一个聊天窗口，而是一套能长期跑任务、需要人时再找人的执行系统。

## 背景

大多数 Agent 产品仍以「会话」为中心：你发一句，它跑一次；关掉页面、进程崩溃或模型超时，任务就断了。真实工作不是这样——一个任务可能持续几十分钟，中间要读代码、跑命令、等审批，信息还会从 GitHub、飞书、CI 等地方陆续进来。

Lofri 想解决的就是这件事：任务状态落盘，进程被杀也能续跑；高风险操作停下来等人批准；模型和工具都在受控的父进程里执行；所有状态变化都有事件可查。

## 设计概念

SuperAgent 的核心是一条事件回路：

```
Source → Trigger → Eval → Ticket(+Mandate) → Assignment → Executor → Report → Channel
```

Lofri 采用并落地了其中几个关键点（概念来源见文末）：

- **事件驱动**：输入不再只有对话框。GitHub Issue/PR 评论、飞书消息、CI 结果都可以成为 Trigger，由系统判断要不要接。
- **两级过滤**：先按确定性规则（来源、白名单、是否 @、是否属于已有任务）走 Fast Path；剩下的候选才交给模型做 Slow Path 判断。能用代码筛掉的，不烧模型。
- **工单与授权**：接下的工作变成 Ticket，执行范围由 Mandate 约束；Ticket 结束不代表授权自动扩大，越权操作仍需审批。
- **回写渠道**：结果通过 Channel 回到来源（GitHub 评论、飞书消息），Web 始终是事实源。
- **单一事实源**：线程、步骤、审批、事件都在本地 SQLite；IM 和网页只是视图与遥控器。

在此之上，Lofri 补了本地运行时需要的部分：租约与恢复、父子进程信任边界、项目级沙箱、审批与审计、以及一套面向日常使用的简单界面。

## 两种入口

**简单模式（默认）**：一句话交代任务，自动区分「直接回答」和「创建任务」；任务卡展示状态、结果/错误、Token 与费用；右侧「待办」只列需要你审批的事；支持对完成任务继续追加。

**专家模式**：Superagent 控制面（来源、触发、路由、Eval、执行、设置）、任务时间线、预评审、审批、项目沙箱配置、模型管理。

![简单模式](docs/screenshots/simple-mode-overview-light.png)
![飞书渠道配置](docs/screenshots/superagent-feishu-settings.png)

## 快速开始

需要 Python 3.12+、[uv](https://docs.astral.sh/uv/)；前端已构建可直接用，改 UI 需要 Node 20+ 与 pnpm 10+。

```bash
uv sync
uv run lofri init
uv run lofri web --open      # http://127.0.0.1:8420
```

配置模型（Key 只在父进程读取）：

```bash
export LOFRI_LLM_PROVIDER=deepseek
export LOFRI_LLM_MODEL=deepseek-chat
export DEEPSEEK_API_KEY=...
uv run lofri llm test
```

先看执行内核：

```bash
uv run lofri demo    # 写文件 → Worker 被 kill -9 → 恢复 → 续跑完成
```

## 飞书渠道

飞书是 Channel：消息进来变成 Trigger，任务结果再回到会话。凭据由本机 `lark-cli` 管理，Lofri 不保存 App Secret。

```bash
export LOFRI_FEISHU_WEBHOOK_SECRET=<至少 16 字符>
export LOFRI_FEISHU_VERIFICATION_TOKEN=<可选>
uv run lofri web
```

绑定方式有两种，优先扫码：

- **扫码**：Superagent → 设置 →「飞书渠道」→「扫码绑定」，用飞书扫描二维码完成 lark-cli 设备授权，授权后直接选择单聊或群聊作为任务会话。
- **App Key**：填入 App ID / App Secret（可选 profile 名）。Secret 只经由 stdin 交给 `lark-cli` 保存，Lofri 不入库、不打日志。

绑定后在飞书开放平台把事件订阅指向 `https://<公网地址>/api/v1/webhooks/feishu`，订阅 `im.message.receive_v1`。回复默认 dry-run。

## 沙箱

| 后端 | 隔离 | 适用 |
| --- | --- | --- |
| `local` | 无（不是安全边界） | 本地开发，仅 `dev` |
| `os` | Linux bwrap / macOS Seatbelt | 内网可信代码 |
| `docker` | 禁网、只读根、非 root | 不可信代码 |

配置的后端不可用时直接报错，不静默降级。Windows 暂无 OS 后端，只能 `local`（dev）或 Docker。

## 常用命令

```bash
uv run lofri project add demo --path .
uv run lofri project set demo --sandbox os --trust trusted
uv run lofri submit "任务标题" --project demo
uv run lofri run <thread-id>
uv run lofri ls / show <thread-id>
uv run lofri approvals / approve <id>
uv run lofri review --project demo --base main --head feature
uv run lofri audit export -o audit.jsonl
uv run lofri backup -o backup.db --force
uv run lofri sandbox
```

## 架构

```
Vue UI ── REST/SSE ── FastAPI（父进程）── SQLite
                         ├─ Scheduler（租约/恢复/派发）
                         ├─ Supervisor ── JSONL RPC ── Worker（只提案）
                         ├─ 工具执行 + 沙箱（local/os/docker）
                         └─ LLM 适配层（厂商注册表，Key 只在这里读）
```

SQL 只在 `lofri/store/`；状态迁移只走状态机；事件只追加。详见 [AGENTS.md](./AGENTS.md)。

## 边界

- Web 无鉴权，只应监听本机；远程访问需自行加反向代理和访问控制。
- 桌面安装包暂未提供，评估见 [docs/packaging-evaluation.md](./docs/packaging-evaluation.md)。
- Superagent 仍是实验性能力，接口可能调整。
- 飞书当前只支持明文 v2 事件，加密事件返回 501。

## 参考

- SuperAgent 设计概念：[《Super-agent 设计探索：从单会话工具到持续自主的数字协作者》](https://zhuanlan.zhihu.com/p/2099987320443237060)

## 许可证

Apache License 2.0，见 [LICENSE](./LICENSE) 与 [NOTICE](./NOTICE)。参与贡献请读 [CONTRIBUTING.md](./CONTRIBUTING.md)，安全问题按 [SECURITY.md](./SECURITY.md) 私下报告。
