# Lofri 开源复用地图（Reuse Map）

> 对应设计文档 §3.6、开发计划 M0-01 / G6。**本文件是硬约束**：新增依赖或自研模块必须先在此登记，评审时对照。
> 原则：先搜后写；自研必须有对照基线；自研只允许在持久执行、授权审计、Ticket/Step 语义、上下文裁剪四块。
> 维护：每季度做一次 Build vs Borrow 复盘，更新"是否可替换"。

---

## 1. 已锁定依赖（MVP）

| 用途 | 采用 | 许可证（以锁文件复核） | 为什么用它 | 自研会错在哪 |
| --- | --- | --- | --- | --- |
| Web / API | FastAPI + Uvicorn + Pydantic | MIT / BSD-3 / MIT | 异步、SSE、校验齐全 | 无收益 |
| 模型调用 | `openai` SDK（`base_url` 指向任意兼容端点） | Apache-2.0 | 流式/重试/tool_calls 解析成熟 | 手写 SSE 与工具调用拼接必然出兼容 bug |
| Anthropic 调用 | `anthropic` 官方 SDK（Messages API） | MIT | 官方协议/工具块转换 | 手写 content blocks 易错 |
| 厂商/模型注册表 | 自研 ~600 行（对照 LiteLLM / Cline / OpenRouter） | — | 只做"目录 + 解析 + 3 个协议适配"，LiteLLM 体量大/抽象泄漏；见候选评估 | 若协议 >5 或需要 100+ 厂商自动路由，再评估 LiteLLM |
| MCP | 官方 `mcp` SDK | MIT | 协议、传输、版本协商现成 | 手写 JSON-RPC/会话会随规范返工 |
| 重试/退避 | tenacity | Apache-2.0 | 通用策略 | 手写易漏 jitter/取消 |
| 日志 | structlog | Apache-2.0 / MIT | 结构化日志标准 | 无收益 |
| CLI | typer | MIT | 参数/帮助生成 | 无收益 |
| SSE | sse-starlette | BSD-3-Clause | EventSourceResponse 现成 | 手写事件循环/心跳易丢事件 |
| 前端框架 | Vue3 + Vite | MIT | 用户既有经验 | — |
| 前端组件 | Naive UI + vue-router | MIT | 组件/主题/路由现成 | 手写组件与 CSS 体系拖慢 MVP |
| 图表 | ECharts（按需） | Apache-2.0 | 成熟 | 无收益 |
| 可观测 | OpenTelemetry SDK | Apache-2.0 | 标准 trace/metric | 自写导出格式无意义 |
| Trace UI（P1） | Langfuse（自托管） | MIT | 现成 UI/检索 | 自写 UI 成本高 |
| 评测执行 | promptfoo | MIT | 评测/红队/CI 集成 | 自写评测执行器无差异化 |
| 打包 | uv / pipx / docker compose | MIT / Apache-2.0 / Apache-2.0 | 成熟 | 无收益 |

> 迁移器为**已批准的例外**：自研 ~60 行（无 ORM、单库、初始表 < 15 张），对照 yoyo-migrations / Alembic 后判断集成成本更高；v0.5 若表数 > 20 或需要复杂迁移，切换 Alembic。

## 2. 自研模块（必须保留对照基线）

| 自研模块 | 对照基线（开源） | 为什么它不够（一句话） | 替换路径 |
| --- | --- | --- | --- |
| 持久执行内核（事件日志/检查点/租约/恢复） | Temporal、Restate、DBOS、DeepSeek `dsh-superagent-prototype` | 单机零运维 + Step/租约同事务 + 离线交付；Temporal 重、DBOS 需 PG、原型绑 DSH | `EventStore` / `Scheduler` 接口；多机时接 Temporal/DBOS |
| 授权与审计（Policy/Approval/Audit） | dsh-superagent（Gate+Mandate）、OPA | 必须与审批态、工具执行、事件日志同事务 | `PolicyEngine` 接口，可接 OPA/Cedar |
| Ticket / Step / Attention 语义 | LangGraph checkpointer、dsh-superagent Ticket/Assignment | 都不提供"审批即退出、恢复续跑、多项目槽位"的组合 | `ThreadService` 接口 |
| 上下文裁剪 | LangChain/LangGraph trim/summary、OpenAI Agents SDK sessions | 需与 taint 标记、artifact 落盘、摘要事件强耦合 | `ContextBuilder` 接口 |

## 3. 已评估但未采用的候选（留档）

| 候选 | 评估结论 | 日期 |
| --- | --- | --- |
| OpenAI Agents SDK（整体采用） | 否：其 session/trace 模型与 Ticket/Step/租约冲突；但借鉴 handoff/tool 校验思路；若未来做多 agent 可局部采用 | 2026-11-05 |
| LangGraph（作为循环/检查点框架） | 否（MVP）：checkpointer 是图级状态，与我们的 Ticket 级恢复/审批退出语义重叠，缝合成两套状态机；借鉴其 interrupt/checkpoint 设计 | 2026-11-05 |
| Temporal / Restate | 否（MVP）：运维/部署重量与"单机 5 分钟启动"冲突；保留为多机演进选项 | 2026-11-05 |
| DBOS（Python 库） | 否：要求 PostgreSQL，违背 SQLite 单机承诺 | 2026-11-05 |
| DeepSeek dsh-superagent（代码/运行时） | 否：TS + DSH bundle，且无沙箱、单仓库；只借鉴哲学与领域模型 | 2026-11-05 |
| 自研 MCP 传输 / 自研 OpenAI 客户端 | 否：官方 SDK 已成熟，自研只增加兼容负担 | 2026-11-05 |
| **LiteLLM**（多厂商统一层） | 否（当前）：可省厂商矩阵，但依赖/体积大、抽象泄漏、离线打包与行为差异难控；改为"thin registry + 3 个协议适配器"，覆盖 18 厂商 + custom。重评条件：协议族 >5 或需要 100+ 厂商自动路由 | 2026-11-05 |
| OpenRouter 模型目录 API | 参考其"动态模型目录 + `vendor/model` 命名"做法；未直接依赖其服务 | 2026-11-05 |
| 自研 Web 组件库 / 自研图表 | 否：无差异化收益 | 2026-11-05 |

## 4. 评审清单（每次 PR / 发版）

- [ ] 新增依赖：许可证、最近发版、维护者、离线 wheel 可用性；
- [ ] 新增自研模块：对照基线是否写明？"为什么开源不够"是否成立？
- [ ] 是否有把 SDK 已有能力重写的代码（HTTP 解析、JSON-RPC、重试、SSE）？
- [ ] 自研四模块之外是否出现新的"自研"？如有，是否满足三大差异化之一？
- [ ] 季度复盘：自研项与开源最新版对照，能否替换？

## 5. 变更记录

| 日期 | 变更 | 原因 |
| --- | --- | --- |
| 2026-11-05 | 建立复用地图；锁定 openai/mcp/tenacity/structlog/typer/sse-starlette/Naive UI/promptfoo；ADR-7 改为采用 Naive UI；ADR-9 新增复用优先 | 用户设计原则：避免重复造轮子，设计不得弱于成熟开源 |
| 2026-11-05 | M2.5：新增 `anthropic` 官方 SDK；新增厂商/模型注册表（自研，已评估 LiteLLM 不采用）；新增模型发现与缓存 | 用户要求完善 AI 厂商 API 与模型可选项 |
| 2026-11-05 | M2.6：新增 `opencode-go` 厂商与 DSH 凭据桥（只读 `~/.dsh/.credentials.yaml`，可关闭）；真实模型联调通过 | 本机已有 DeepSeek/OpenCode Go 配置，避免重复配 Key |
| 2026-11-05 | M4：Web UI 采用 Vue3 + Naive UI + vue-router；API 用 FastAPI + sse-starlette；未引入图表库/状态库 | 复用优先；页面需求简单，避免额外依赖 |
| 2026-11-05 | M3：审批 Gate/策略/工具审计自研（对照 OPA/dsh Gate）；shell/git 复用系统命令；未引入策略引擎依赖 | 策略与审批需与 Ticket/Step/事件同事务；OPA 会引入独立服务 |
| 2026-11-06 | M3.1：沙箱复用系统 bwrap/Seatbelt/Docker CLI，不自研内核隔离；Docker 保持可选 | OS/Docker 已有成熟边界；自研 microVM 成本高且 MVP 不需要 |
| 2026-11-06 | M5：PR 预评审复用系统 git CLI + 现有 Agent 循环/审批/沙箱，不引入 review 框架或 GitHub SDK | 场景先用本地 diff 验证；GitHub Review API 用标准库 urllib 直连 |
| 2026-11-06 | M5.1：GitHub Review 发布不引入 PyGithub/octokit，复用标准库 urllib + 结构化 review.json | 只有两个端点（reviews/POST），依赖越少越好；token 只在父进程 |
| 2026-11-06 | M7：MCP Client 复用官方 `mcp` Python SDK 2.x（ClientSession + stdio_client），不自写 JSON-RPC | 协议/版本协商交给 SDK；Lofri 只做配置、命名、审批与审计 |
| 2026-11-06 | M8：GitHub Webhook 用标准库 hmac/hashlib 验签，不引入 webhook 框架 | 单一端点；签名与去重逻辑很短，框架反而增加依赖 |
