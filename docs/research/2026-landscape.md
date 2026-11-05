# Lofri 2026 技术趋势与竞品格局调研

> **核查时点**：2026-11-05（Asia/Shanghai）｜**核查人**：trend-scout｜**任务**：task-1｜**修订**：2026-11-05 第 2 版（新增 §1.5；修正 §2.3、§6.2、§6.3、§7 第 1 条、§8.2、§9 任务模型）
> **方法**：本次环境 `web_search` 接口上游返回 401 不可用，全部事实改为**官方站点 / 官方 API 直连抓取**（MCP 规范站、A2A 规范站、AGENTS.md、AAIF、Temporal/Restate/DBOS 官网、OpenAI Agents SDK 文档、OTel 文档、Langfuse、promptfoo、DeepSeek API 文档、n8n 文档，以及 GitHub/npm/PyPI 公共 API）。搜索引擎快照未使用。
> **标记约定**：`[已验证]`＝官方页面直接支撑；`[存疑]`＝间接证据或页面未加载状态；`[无法验证]`＝本次未取得证据。**版本号一律按核查时点记录**，2026 Q4 之后可能变化；许可证以各仓库 `LICENSE` 原文为最终依据。

---

## 0. TL;DR（对 Lofri 的 11 条启示）

1. **MCP 已重构为“无状态”协议**（当前 spec **2026-07-28**，上一版 2025-11-25）：移除了 `initialize` 握手、`Mcp-Session-Id`、GET 端点和 SSE 断线续传（`Last-Event-ID`），改为每次请求携带 `_meta` 版本、`server/discover`、`subscriptions/listen`、MRTR 与 Tasks 扩展。**MVP 若按“有状态长连接 + session”设计 MCP 接入层，等于按已废弃模型实现。** `[已验证]`
2. **A2A 已稳定到 v1.0，并归属 Agentic AI Foundation（Linux Foundation 旗下）**，2026-08-27 官宣加入。它解决的是“独立 agent 之间”的通信，**不是** Lofri 的核心必需品；但应复用其 Task 状态机与 push-notification 概念，避免自造术语。`[已验证]`
3. **AGENTS.md 已是事实标准**（官网标注 **6 万+ 开源项目**采用，由 AAIF/LF 托管，最近的 AGENTS.md 优先），且 MCP 已把 **Skills** 做成官方扩展。指令文件层**应复用生态格式，而不是自造 DSL**。`[已验证]`
4. **durable execution 是独立品类，不是“加个队列”**：Temporal / Restate / DBOS / Inngest 都在 2025-2026 明确把 AI agent 作为一等场景。Agent 需要它的根因是：LLM 调用昂贵且不可重复、外部副作用（git push/工单/告警）不可回滚、人工审批可能等待数小时到数天。`[已验证]`
5. **V1.0 的“PostgreSQL + Redis”与“离线优先 + 一分钟启动”自相矛盾**。单机持久执行的正确形态是“**一个嵌入式库 + 单写者事件日志**”（SQLite WAL 或单机 Postgres），Redis 在本项目里是可选优化项而不是地基。`[推论-基于部署约束]`
6. **沙箱必须分层，Windows 是最硬的约束**：gVisor / Firecracker / nsjail / bubblewrap 都是 Linux-only；Windows 上生产可用路径只有 Docker Desktop(WSL2/Hyper-V) 或 Hyper-V VM，且 Docker Desktop 商用需付费许可。**“默认沙箱执行”在 Windows 上要写清降级策略。** `[存疑-需按 Docker 官方许可条款复核]`
7. **OTel GenAI 语义约定在本次核查中未取得 Stable 声明，保守按“未稳定”对待**：semconv 发布版本为 **1.45.0**，Gen AI 页面标注已“迁移”（正文未加载）；属性注册表已新增 **MCP 属性组**。结论：**按 `gen_ai.*` 命名对齐 + 自定义 `lofri.*` 扩展，导出 OTel，但不要把评测/存储 schema 绑死在 semconv 上。** `[已验证-1.45.0 / 无法验证-是否 Stable]`
8. **本地模型能跑 agent，但短板集中在“多步工具调用稳定性、长上下文有效利用率、严格结构化输出、prompt caching 命中率”**。必须做模型能力分级 + 校验重试 + fallback，不能假设“OpenAI 兼容 = 行为等价”。`[已验证-生态现状 / 推论]`
9. **“本地优先 + 持久调度 + 生产级”空位真实存在但正在收窄**：工作流平台（Dify/n8n）、agent 框架库（LangGraph/CrewAI/OpenAI Agents SDK）、durable 基础设施（Temporal）三类各占一角，**没有开源项目把“持久调度 + 沙箱 + 项目隔离 + 离线运维面”打成一体**（最接近的参照是 2026-10 DeepSeek 开源的 dsh-superagent-prototype，见 §1.5：它是 DSH 插件、单仓库、无沙箱、自述研究原型）；OpenAI Agents SDK 2026 已加入 **Sandbox Agents**（可恢复沙箱会话），上游正在挤压该空位。`[已验证]`
10. **4~6 周完成 Phase 1 不现实**：durable 内核 + 沙箱 + MCP 客户端 + 最小 UI + 离线打包，保守 10~16 周；建议把 Phase 1 收缩为“**单机 + SQLite 事件日志 + MCP stdio + 进程级工具白名单**”，把 Docker 沙箱与可恢复执行放到 Phase 2。`[推论]`
11. **DeepSeek 已于 2026-10-31 开源 dsh-superagent-prototype（约 18.7k stars），给“主动式、注意力优先的本地 agent”方向背书**。但它**是 DSH bundle 插件形态**（依赖 `dsh ^0.2.1-alpha.2` + `@deepseek-ai/cordis`）、面向**单个 GitHub 仓库**、**无沙箱**（以 OS 用户直跑命令）；因此“**独立运行时 + 多项目隔离 + 默认沙箱 + 离线运维**”依然是空位——只是现在有了一个可对标的参照实现。`[已验证-仓库内容]`

---

## 1. 协议层现状

### 1.1 MCP（Model Context Protocol）

| 维度 | 2026-11 现状 | 证据 |
| --- | --- | --- |
| 当前规范版本 | **2026-07-28**（上一版 2025-11-25） | [版本页](https://modelcontextprotocol.io/specification/versioning) `[已验证]` |
| 传输 | **stdio**（子进程换行 JSON）+ **Streamable HTTP**（单端点 POST，回包 JSON 或请求级 SSE） | [Transports](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports) `[已验证]` |
| 会话模型 | **已移除协议级 session**；`tools/list` 等列表不再随连接变化；跨调用状态须用服务端显式句柄作为普通参数传递（SEP-2567） | [Key Changes](https://modelcontextprotocol.io/specification/2026-07-28/changelog) `[已验证]` |
| 握手 | **移除** `initialize`；每个请求在 `_meta` 带 `protocolVersion`/`clientCapabilities`；新增强制 RPC `server/discover` | 同上 `[已验证]` |
| 服务端→客户端请求 | 改为 **MRTR**（`resultType: "input_required"` + `inputRequests`，客户端重试原请求带 `inputResponses`）；`sampling`/`elicitation` 走该模式 | 同上 `[已验证]` |
| 订阅 | `resources/subscribe` 被 `subscriptions/listen` 取代；移除 `ping`/`logging/setLevel` | 同上 `[已验证]` |
| 鉴权 | OAuth 2.1 授权流程 + **RFC 8707 Resource Indicators**（`resource` 参数）+ 授权服务器发现 + 客户端注册；另有 OAuth Client Credentials、Enterprise-Managed Authorization 扩展 | [Authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) `[已验证-章节存在]` |
| Registry | 官方注册表处于 **preview**，元数据格式 `server.json`、DNS 命名空间校验、REST API；**明确不支持私有/内网 server** | [Registry About](https://modelcontextprotocol.io/registry/about)、[registry.modelcontextprotocol.io](https://registry.modelcontextprotocol.io/) `[已验证]` |
| 官方扩展 | **MCP Apps**（`ui://` 资源 + 宿主 iframe 沙箱渲染）、**Tasks**（从核心移入扩展，`tasks/get` 轮询 + `tasks/update`）、**Skills**、**Auth**、**Server Cards** | [Extensions](https://modelcontextprotocol.io/extensions/overview)、[MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview) `[已验证]` |
| 向后兼容 | 2025-11-25 及更早（握手式）可与 2026-07-28 互操作，需按 Backward Compatibility 章节探测 | [版本页](https://modelcontextprotocol.io/specification/versioning) `[已验证]` |

**对 Lofri 的判断**：MVP 只做 **MCP Client**（stdio 优先 + Streamable HTTP），**不做 MCP Server**，不做 MCP Apps，不做 Registry 集成（内网无法用官方 Registry，只能自建私有 registry 或直接配置文件）。协议版本**必须可协商**（至少 2026-07-28 与 2025-11-25），否则老 MCP server 会直接不可用。鉴权 MVP 用内网 PAT/mTLS 即可，OAuth 2.1 放 Phase 2。

### 1.2 A2A（Agent2Agent）

| 维度 | 现状 | 证据 |
| --- | --- | --- |
| 版本 | **v1.0**（从 v0.3.0 升级，破坏性变更：`kind` 判别字段移除、枚举改 SCREAMING_SNAKE_CASE、`protocolVersion` 移入 `AgentInterface`） | [What's New in v1.0](https://a2a-protocol.org/latest/whats-new-v1/) `[已验证]` |
| 治理 | **2026-08-27 加入 Agentic AI Foundation（Linux Foundation）**；2025 年 6 月已由 Google 捐赠给 LF | [A2A 博客公告](https://a2a-protocol.org/latest/blog/2026/08/27/a-new-chapter-for-a2a-joining-the-agentic-ai-foundation/)、[AAIF](https://aaif.io/) `[已验证]` |
| 绑定 | JSON-RPC 2.0 / gRPC / HTTP+JSON(REST) 三绑定等价；`a2a.proto` 为规范源 | [Specification](https://a2a-protocol.org/latest/specification/) `[已验证]` |
| 能力点 | Task/Message/Artifact 模型、流式 + push notification、**多租户原生支持**、Agent Card **JWS 签名**、幂等语义章节 | 同上 `[已验证]` |
| 许可 | Apache-2.0（GitHub 仓库 README 声明） | [a2aproject/A2A](https://github.com/a2aproject/A2A) `[存疑-未逐字读 LICENSE]` |

**判断**：A2A **不进 MVP**。它是“跨组织 agent 互操作”协议，Lofri 的调度是进程内/单机内语义，用 A2A 反而增加状态同步负担。可借鉴：Task 状态机（submitted/working/input-required/completed/failed/canceled）、push notification → 对应 V1.0 的“事件直通”与“审批等待”。

### 1.3 Agent 指令文件与 Skills

- **AGENTS.md**：官网称 **6 万+ 开源项目**使用；规则是“**离被编辑文件最近的 AGENTS.md 优先**，用户聊天指令覆盖一切”；已由 **Agentic AI Foundation（Linux Foundation）** 托管，参与方含 OpenAI Codex、Google Jules、Cursor、Amp、Factory。`[已验证]` [agents.md](https://agents.md/)
- 生态并存格式：`CLAUDE.md`、`.cursor/rules`、`GEMINI.md` 等；AGENTS.md 的定位是“跨 agent 的公共层”。`[已验证-官网列举]`
- **Claude Agent Skills**：以“目录 + SKILL.md + 脚本/资源”的渐进披露方式封装能力；MCP 官方已将其做成 **Skills 扩展**（Skills over MCP）。`[已验证-扩展页存在]` [MCP Skills](https://modelcontextprotocol.io/extensions/skills/overview)
- **对 Lofri**：项目级/任务级指令应**直接读 AGENTS.md**（项目根 + 子目录最近的），工具能力包建议兼容“技能目录 + SKILL.md”形态，而不是发明 JSON DSL。

### 1.4 OpenAI Agents SDK 与 Responses API

- **Agents SDK** 现状（官方文档）：以 **Responses API 为默认**，提供 Agents/Handoffs/Guardrails/Sessions/Tracing/MCP 集成；**2026 年新增 Sandbox Agents**——在真实隔离工作区中运行专家 agent，支持 manifest 定义文件、沙箱客户端选择、**可恢复的沙箱会话**；Sessions 支持 SQLAlchemy、SQLite、加密会话、Redis、MongoDB、Dapr。`[已验证]` [Agents SDK 文档](https://openai.github.io/openai-agents-python/)
- 官方建议：需要“自己掌控循环/状态”时直接用 Responses API；需要托管 turn、工具执行、handoff、session 时用 SDK。`[已验证]`
- **风险提示**：Ollama/vLLM/SGLang 等本地网关普遍兼容 **Chat Completions**，对 **Responses API** 的兼容是零散/滞后的。Lofri 模型层**应以 `/v1/chat/completions` 为基线**，把 Responses 形状作为可选适配，不要绑死其中一种。

---

## 1.5 参照实现：DeepSeek dsh-superagent-prototype（2026-10 开源）

> 本节依据**本地 clone 逐文件阅读**（`E:\project\Lofri\.ref\dsh-superagent`：README、`docs/000`~`008`、`package.json`、`cordis.patch.yml`、`examples/profile.cordis.patch.yml`、`LICENSE`、`git log`）。仓库：<https://github.com/deepseek-ai/dsh-superagent-prototype>。

**一句话定位**：把 DeepSeek Harness 团队内部的“**单仓库主动式 coding agent**”整理开源，作为 **DSH（DeepSeek Harness）的 bundle 插件**交付——监听 GitHub（可选飞书），被允许的人 @ 它即可建工单，在独立 Agent Session 与目录中执行、以 PR 回复；Web 面板只显示“需要人处理的事”。README 首段自述：**research prototype for reference only, not an official DeepSeek product**，且“文章里讨论的部分设计是未来方向、原型未实现”。`[已验证]`

### 1.5.1 事实卡

| 项 | 事实 |
| --- | --- |
| 仓库 / 创建 | `deepseek-ai/dsh-superagent-prototype`；**2026-10-31 20:05:39 +0800**，仅 **1 个 commit**（`git log` 核验） |
| 代码 / 许可 | TypeScript，92 个 `.ts`、约 1.21 万行；`private: true`，version `0.1.0`；**MIT**（Copyright (c) 2026 DeepSeek Harness Team） |
| 运行时依赖 | 必须跑在 **DSH** 上：`engines.dsh ^0.2.1-alpha.2`；peer deps 含 `@deepseek-ai/cordis 4.0.5-alpha.1` 与整套 `@deepseek-ai/dsh-*`（session / agent / tools / workspace / permission-presets 等） |
| 状态存储 | **单个 SQLite**：`<stateDir>/orchestrator.sqlite`，目录锁防双实例，schema 11 迁移；会话、目录、订阅、待处理消息、stored work 跨重启保留 |
| 部署形态 | 独立 DSH **profile**（如 `~/.dsh/profiles/superagent`），`dsh plugin --profile superagent add "link:$PWD"` 安装；`scripts/dsh-superagent start/status/stop` 管进程（tmux）；面板是 DSH Web 侧栏插件，非独立前端 |
| 公开数据 | 约 **18.7k stars / 2.1k forks**（仓库页面，2026-11-05；ecosyste.ms 未收录，本次未能 API 二次校验）`[存疑]` |
| 对应文章 | 《Exploring Super-agent Design: Towards a More Autonomous Agent System》（README 引用；本次未读原文）`[无法验证-原文]` |

### 1.5.2 领域模型与技术形态

- **主链**：`Source → Trigger → Thread → Eval(Gate + Assessment) → Decision → Mandate → Ticket → Assignment → Executor → Channel`；Subscription 把 Thread 的事件扇出给 Ticket，Correlation 只加上下文、绝不路由。核心概念只有 5 个（Source/Thread/Eval/Mandate/Subscription），业务需求只能变成某概念的属性或 prompt，不许新增概念。
- **不变量写死**：Trigger 幂等（同一 Trigger 接受两次只生成一个 Ticket）；Mandate 不可变（范围变大＝新 Ticket）；Ticket 自定义状态（不跟随 Session）；Eval 无状态；Policy 变更不吊销在途 Ticket，而是投递 policy-changed Input；恢复前用当前 Policy 再校验 Mandate。文档还专门列了“**被拒绝的概念**”表（不允许 Principal/跨 Source 身份映射、不允许 Eval 自己调度延迟任务等）。
- **技术形态**：`package.json.dsh.bundle.patch → cordis.patch.yml` 声明 bundle；Runtime（组合根）→ Engine（**唯一写者**、同步命令、每命令一个事务）→ **Outbox**（receipts 与 reply effect 同事务）→ Effects 队列；Passes 每 2 秒跑 due effects + evaluateDue。`[已验证]`

### 1.5.3 核心设计思想（最值得借鉴的 5 点）

1. **注意力优先**：每个通知/问题/设置/面板元素都必须“偿还”它消耗的注意力，否则删除；健康状态不占空间；一次只问一个结构化问题。
2. **Gate 与 Assessment 分层**：Gate 是确定性准入（allowed list / admission table / bot 列表 / 是否 @），Assessment 是模型研判；Decision 只有 `accept / stop / ignore / unavailable`。
3. **`accept mode = off / observe(默认) / auto`**：observe 下模型研判“该接”只记为 `ignore` 并打 “would accept”，**不真正接单**；团队看过记录再切 auto——主动式 agent 最稳的上线姿势。
4. **Policy version + Mandate 再校验**：规则+准入表+accept mode 组成版本，Mandate 记录接受时版本；变更丢弃在跑的 Eval、重排 Trigger、给在途 Ticket 发 policy-changed Input。
5. **stored-work-first 恢复**：决策后的外部动作（投递/启动/转发/回复）**先落库再执行**，失败按 2s 起指数退避；重启时在途 Assignment 以 recovery note 恢复，提示 Executor“先查目录/git/GitHub 再重做外部动作”，旧 Ticket 优先。另有 **worker slot**（并发上限 +1 个人类专用槽）、Ticket 阶段由“在等什么”决定（person/delivery、person/answer、person/review、person/blocked|failed、working/queued、idle、working）、PR=工单生命周期。

### 1.5.4 可复用 vs 不可复用

| 维度 | 复用性 | 说明 |
| --- | --- | --- |
| 领域模型与不变量 | ✅ 直接复用 | Source/Trigger/Thread/Eval/Gate/Assessment/Mandate/Ticket/Assignment/Subscription + 被拒绝概念表 |
| 注意力优先、observe 默认、面板=待人工队列 | ✅ | 与 Lofri“生产级/可审计”叙事高度契合 |
| Gate+Assessment+Policy version+Mandate 再校验 | ✅ | 正好补上 V1.0 “Gate 风险审批”的语义空白 |
| Outbox / effect / stored-work-first / worker slot | ✅ 思路 | 与本文建议的 SQLite 事件日志同路线，可作参考实现 |
| 中文术语表 | ✅ | 可直接作为 Lofri 文档术语基线 |
| DSH bundle / Session / preset / UI 注入 | ❌ | Lofri 是独立运行时（Python + Vue3），无 DSH 宿主；照搬＝绑死 DSH alpha |
| 单仓库假设 | ❌ | 一个 profile 盯一个 repo，无项目/租户/配额——而这正是 Lofri 的核心 |
| 安全模型 | ❌ | worker 以 operator 的 OS 用户直接跑命令；文档明说目录与命令 shim 只是默认值、“**establish defaults, not a security boundary**”，无容器/无沙箱。Lofri 的“默认沙箱”必须自研 |
| 产品面 | ❌ | 只有 DSH 侧栏面板，无独立管理后台/API/离线安装包 |

### 1.5.5 与 Dify / Temporal / OpenHands 的定位差异

| 对照 | dsh-superagent-prototype | Dify | Temporal | OpenHands |
| --- | --- | --- | --- | --- |
| 形态 | DSH bundle 插件（研究原型） | 自托管 LLMOps 平台 | durable 执行基础设施 | 编码 agent |
| 目标 | 单仓库主动式值守 | 可视化工作流/RAG/agent | 任意长事务工作流 | SWE 任务自动修复 |
| 持久性 | 单 SQLite + Outbox + DSH session | 工作流重跑 | 事件历史重放（最强） | 会话恢复 |
| 隔离 | ❌（OS 用户） | 弱 | 无（需自建） | ✅ Docker 运行时 |
| 多项目 | ❌ 单仓库 | ✅ workspace | ✅ namespace | 弱 |

### 1.5.6 对 Lofri 的 5 条启示

1. **术语与领域模型直接对齐**（Source/Trigger/Thread/Eval/Mandate/Ticket/Assignment/Executor），省掉自造概念成本，也让“生产级”叙事有出处。
2. **把 V1.0 的“Gate 风险审批”升级为 Gate+Assessment 两层 + accept mode（默认 observe）**：新项目先 observe，用真实流量校准规则再开 auto。
3. **“断点续跑”用 stored-work-first + effect queue 落地，而不是 Watchdog 轮询改状态**；本报告 §2.3 建议的 SQLite 事件日志与它的单 SQLite + 目录锁 + Outbox 是同一路线。
4. **它的空白就是 Lofri 的机会**：无沙箱、无多项目、绑定 DSH alpha。把“沙箱执行 + 项目隔离 + 独立部署”做扎实，就是差异化而非重复。
5. **把“注意力成本”做成产品指标**（通知数、审批等待时长、待人工队列长度），比堆功能更能打动内网团队。

---

## 2. 持久化执行与 Agent 编排

### 2.1 为什么 agent 任务天然需要 durable execution

| 失效模式 | 普通队列/进程内 ReAct 的后果 | durable 语义的解法 |
| --- | --- | --- |
| 进程崩溃/重启 | 丢失当前步骤与已产生副作用 | 事件日志 + 确定性重放，从最后完成步骤继续 |
| LLM/网络超时 | 重跑整条链，浪费 token 与时间 | 每步结果落盘，重放直接复用（记录 request/response） |
| 人工审批等待 | 进程必须常驻，资源被占死 | durable timer / signal，等待期不占计算 |
| 外部副作用（push、建单） | 重试导致重复操作 | 幂等键 + activity 去重 + saga 补偿 |
| 长周期（小时~天） | 无法跨版本升级、无法观测 | workflow 版本化 + 历史可回放 |

### 2.2 主流方案对比

| 方案 | 形态 | 状态后端 | 部署重量 | Agent 适配度 | 许可 |
| --- | --- | --- | --- | --- | --- |
| **Temporal** | 独立服务 + 多语言 SDK（Go/Java/TS/Python/.NET 等） | Cassandra/MySQL/PostgreSQL + visibility | 重（自托管要一套集群） | 高：官方把 Agents/MCP/AI pipeline 列为核心场景；适合“人类在环 + 长任务” | MIT（服务端）`[存疑-未逐字核]` [temporal.io](https://temporal.io/) |
| **Restate** | **单二进制**、durable function + virtual object + workflow | 自研分布式日志 | 轻（单机可跑） | 高：<10ms/durable action（厂商宣称）、内置 journal 与暂停/恢复 | 非标准 SPDX（生态元数据为 other）`[存疑]` [restate.dev](https://restate.dev/) |
| **DBOS** | **库**（注解式），跑在应用进程内 | **PostgreSQL**（durable queue/state） | 最轻（无独立服务；Conductor 是可选商业控制面） | 高：官方有 “Build Durable AI Agents” 与 Go/Python/TS/Java SDK | 开源 SDK + 商业 Conductor `[存疑-许可细节]` [docs.dbos.dev](https://docs.dbos.dev/) |
| **Inngest** | 事件驱动 durable functions，Go 服务端 | 自身存储（可自托管） | 中 | 中高：TS/Python 友好，偏“事件→函数”模型 | 非标准 SPDX（生态元数据为 other）`[存疑]` [inngest.com/docs](https://www.inngest.com/docs) |
| **Netflix Conductor / Orkes** | JSON DSL 工作流引擎 | 关系库/Redis | 中重 | 中：流程编排强，但 LLM 循环与流式适配需自建 | Apache-2.0（Conductor OSS）`[存疑]` [Netflix/conductor](https://github.com/Netflix/conductor) |
| **云队列（SQS/Celery/Redis Streams）** | 消息队列 | 云/Redis | 低 | 低：只有 at-least-once，重放/检查点/等待全要自研 | 各家 |

**可靠性语义要点**：队列天然是 **at-least-once**（至少一次），业务侧必须提供**幂等键**；“exactly-once” 通常只能做到**效果一次**（DBOS 用事务去重、Temporal 用 workflow 历史去重）。检查点＝把每步输入输出写入事件日志；重放要求**工作流代码确定性**（时间、随机数、UUID 都要从日志取）。人工审批＝signal；长等待＝durable timer；补偿＝saga。

### 2.3 用 SQLite 自研嵌入式 durable 引擎：先例与风险

- **先例**：DBOS 走“库而非服务”的路线，但状态后端是 **Postgres**；Restate 走“自研日志”；Temporal 走“服务 + 多后端”。**“用 SQLite 做 durable 引擎核心”在 2026-10 之前几乎没有直接先例**；**2026-10-31 开源**的 dsh-superagent-prototype（见 §1.5）用**单 SQLite 文件 + 目录锁 + Outbox/effect 队列 + stored-work-first 恢复**实现了单机持久编排，证明该路线可行——但它绑定 DSH Session 持久化、只覆盖单仓库规模，schema/迁移/并发仍要自研。`[已验证-方案形态]`
- **可行性**：SQLite **WAL + 单写者**（一个写入 actor/线程）+ `busy_timeout`，足以承载单机数百并发任务的事件写入；读用多连接。
- **必须自研的部分**：事件表（`seq, task_id, step, type, payload, idempotency_key, ts`）、状态投影表（可重建）、快照/压缩（事件表会膨胀）、崩溃恢复自测（进程 kill -9 注入）、schema 版本迁移、时间旅行调试。
- **明确的风险**：① 单写者吞吐上限；② 事件表长期增长与 vacuum；③ 多进程同时写（Router/Worker 分进程）会争锁——要么单进程内多 goroutine，要么改用文件锁 + 单写者服务；④ **“跨设备断点续跑”在纯 SQLite 单机模型下不成立**，需要额外同步层（V1.0 的这句话必须改写）。
- **建议**：MVP 用 SQLite 事件日志 + 投影 + 幂等键；Phase 2 抽象出 `EventStore` 接口，再评估 Postgres 后端或直接引入 Temporal/Restate（若集群化）。

---

## 3. 沙箱与工具执行安全

### 3.1 技术对比

| 方案 | 隔离强度 | 冷启动（公开/厂商数据） | 依赖 | Windows | 适用 |
| --- | --- | --- | --- | --- | --- |
| Docker(runc) | 中（namespace+cgroup+seccomp） | 数百 ms（镜像已缓存） | Docker daemon | ✅ 经 Docker Desktop(WSL2) | **默认基线** |
| gVisor(runsc) | 中高（用户态内核，syscall 拦截） | 数百 ms | Linux | ❌ | 多租户不可信代码 |
| Firecracker microVM | 高（KVM 硬件隔离） | <125ms 启动 / <5MiB 开销（官方） | Linux + KVM | ❌ | 云沙箱底座 |
| E2B | 高（基于 Firecracker 的托管沙箱） | 厂商宣称 ~150ms | 云/自托管 | ❌（云端） | 快速接入的 agent 沙箱 |
| Daytona | 中高（容器/VM 混合，视部署） | 厂商宣称 <90ms | Docker/Linux | 有限 | 开发环境式沙箱 |
| WASM/WASI | 高（能力模型，无系统调用） | **毫秒级** | Wasmtime/WASI 运行时 | ✅ | 纯计算插件，不适合跑 shell/git |
| nsjail / bubblewrap | 中（namespace+seccomp+bind mount） | 数十 ms | Linux | ❌ | 轻量进程隔离（bw 被 Flatpak 使用） |
| Windows 原生 | 低~中（Job Object/AppContainer/Windows Sandbox） | 快 | Windows Pro/Enterprise | ✅ | 降级方案，不能替代容器 |

来源：[gVisor](https://gvisor.dev/)、[Firecracker](https://firecracker-microvm.github.io/)、[E2B](https://e2b.dev/docs)、[Daytona](https://www.daytona.io/docs)、[WASI](https://component-model.bytecodealliance.org/)、[nsjail](https://github.com/google/nsjail)、[bubblewrap](https://github.com/containers/bubblewrap)（性能数字多为厂商宣称，`[存疑]`）

**Windows 关键结论**：gVisor/Firecracker/nsjail/bubblewrap **均不支持 Windows**；Docker Desktop 的商用许可在规模以上企业需付费（员工 >250 或年收入 >$10M，`[存疑-以 Docker 订阅条款为准]`）。因此 Lofri 的“默认沙箱”在 Windows 上必须显式写成：**Docker Desktop + WSL2 容器（推荐）或 Hyper-V VM（强隔离）**，并提供降级档：**进程级 Job Object（CPU/内存/进程数限制）+ 目录白名单 + 命令白名单 + 无网络**。

**2026 推荐分层**：
- L0 工具级：路径 jail + 命令允许列表 + 出站代理白名单（永远开启）
- L1 容器：单任务单容器、非 root、只读根、tmpfs、无网络或 egress proxy（Windows 默认档）
- L2 gVisor：Linux 多租户/执行外部提交的代码
- L3 microVM（Firecracker/E2B/Daytona）：不可信第三方代码、需要内核级隔离
- L4 WASM：纯函数式插件（格式化、解析、规则校验）

### 3.2 提示注入防护的行业做法

- **能力限制**（capability restriction）：工具允许列表、路径白名单、网络出站白名单、只读挂载、每任务临时凭证——让“注入成功也做不了事”。
- **审批门**（human-in-the-loop gate）：按风险分级（读/写/不可逆/跨边界），不可逆操作强制二次确认；审批记录入审计日志。
- **数据与指令隔离**：把外部内容（网页、Issue、PR 描述、工具输出）标记为 untrusted，用分隔符/来源标签包裹，禁止与系统指令同层拼接；对检索内容做“去指令化”处理（spotlighting / delimiting）。
- **最小权限**：每个任务独立 token、按需注入 secrets、禁止把凭证写进上下文/日志。
- **致命三角**（Simon Willison 2025 提出）：**私有数据 + 不可信内容 + 外发通道**同时具备即可被窃取。内网 agent 天然三者齐全 → 必须拆开（如：读仓库的任务不许有外发网络；有外发网络的任务不许读 secrets）。
- **输出侧校验**：shell 命令结构化生成 + 参数白名单，禁止模型直出拼接字符串；提交前 diff 检查。

参考：[OWASP Top 10 for LLM Applications](https://genai.owasp.org/llm-top-10/)、[Simon Willison prompt injection 系列](https://simonwillison.net/series/prompt-injection/)

---

## 4. 可观测与评测

### 4.1 OTel GenAI 语义约定

- semconv 当前发布版本 **1.45.0**（文档站页头标注），其中 Gen AI 为独立属性组，且已出现 **MCP 属性组**（`/registry/attributes/mcp/`）。`[已验证]` [semconv](https://opentelemetry.io/docs/specs/semconv/)、[MCP 属性](https://opentelemetry.io/docs/specs/semconv/registry/attributes/mcp/)
- **稳定性**：`https://opentelemetry.io/docs/specs/semconv/gen-ai/` 当前返回 “Moved: Generative AI semantic conventions” 跳转页，正文未加载，**本次无法确认是否已 Stable**。`[无法验证]` [GenAI 页面](https://opentelemetry.io/docs/specs/semconv/gen-ai/)
- **工程结论**：Trace 结构按“**task → step → llm call / tool call / sandbox exec**”四级 span 设计；属性名对齐 `gen_ai.*`（model、operation、token usage、finish reason），自定义维度用 `lofri.*` 前缀；导出 OTLP，消费端可接 Langfuse/Phoenix。**不要把内部存储 schema 与 semconv 版本耦合。**

### 4.2 工具对比

| 工具 | 定位 | 自托管 | 关键事实 |
| --- | --- | --- | --- |
| **Langfuse** | trace/评测/提示管理 | ✅ 开源 | 站点品牌已是 **“Langfuse by ClickHouse”**（已被 ClickHouse 收购）；2026-08 更新提到 **v4**；提供 MCP server 与内置助手 Halo `[已验证]` [langfuse.com](https://langfuse.com/) |
| **Arize Phoenix** | OTel 原生 trace/eval | ✅ 开源 | 与 OTel 生态贴合，适合本地起一套 | [phoenix.arize.com](https://phoenix.arize.com/) `[存疑-版本未核]` |
| **LangSmith** | 商业 trace/eval 平台 | 企业版自托管 | 与 LangGraph 深度绑定 | [langchain.com/langsmith](https://www.langchain.com/langsmith) |
| **promptfoo** | 开源 CLI：评测 + 红队 + 守卫 + MCP proxy | ✅ | 26.8k stars；300k+ 开发者；SOC2/ISO27001；2026 年重心明显转向“AI 安全测试” `[已验证]` [promptfoo.dev](https://www.promptfoo.dev/) |
| **Inspect** | 英国 AISI 开源评测框架 | ✅ | 适合 agent/轨迹级评测与可复现实验 | [inspect.aisi.org.uk](https://inspect.aisi.org.uk/) `[存疑-版本未核]` |

### 4.3 Agent 评测方法（对内网研发场景）

- **Trajectory eval**：评估“工具调用序列/步骤”是否正确，而不只看最终答案；对 PR 评审、Bug 修复类任务必须有黄金任务集（golden tasks）。
- **Outcome eval**：单测是否通过、diff 是否可应用、评审意见命中率。
- **pass@k / pass^k**：多次采样的通过率（pass@k）与“k 次全对”的一致性（pass^k），后者更能反映生产稳定性。
- **成本/延迟**：每任务 token、美元成本、p50/p95 端到端时延、每步 LLM 调用次数。
- **LLM-as-judge 的偏差**：位置偏差/长度偏好，需人工抽检校准；离线优先场景建议 judge 也用本地模型 + 规则混合。
- **可复现性**：durable 事件日志本身就是评测数据源（可回放同一轨迹、对比不同模型）。

---

## 5. 本地模型与推理栈

| 栈 | 定位 | 优势 | 局限 |
| --- | --- | --- | --- |
| **Ollama** | 单机模型运行/管理 | 一键拉模型、OpenAI 兼容 `/v1`、开发者体验最好 | 并发/批处理弱，多 agent 并行时排队明显 |
| **vLLM** | GPU 推理服务 | 高吞吐（PagedAttention）、OpenAI 兼容、guided decoding、前缀缓存 | 部署重（CUDA/驱动/显存），Windows 支持弱 |
| **SGLang** | 高吞吐推理 | RadixAttention 前缀缓存、结构化输出、复杂 agent 场景吞吐好 | 生态/文档相对 vLLM 少 |
| **llama.cpp** | CPU/Metal/边缘 | GGUF 量化、无 GPU 也能跑、嵌入方便 | 吞吐低、并发差 |
| **LM Studio** | 桌面 GUI + 本地 server | 上手最快 | 非生产级 |
| **One API** | 模型网关/聚合 | 多供应商、多 key、OpenAI 兼容统一入口，适合内网 | 是网关不是推理引擎 |

来源：[ollama.com](https://ollama.com/)、[docs.vllm.ai](https://docs.vllm.ai/)、[docs.sglang.ai](https://docs.sglang.ai/)、[llama.cpp](https://github.com/ggml-org/llama.cpp)、[lmstudio.ai](https://lmstudio.ai/)、[one-api](https://github.com/songquanpeng/one-api)

**2026 年可用模型（核查到的事实）**：
- **DeepSeek**：官方 API 文档（2026-11）列出的模型名为 `deepseek-flash`（由 **DeepSeek-V4.1-Flash-1017** 提供服务）与 `deepseek-v4-pro`；文档未说明权重开放情况。`[已验证]` [DeepSeek API Docs](https://api-docs.deepseek.com/)
- **开放权重家族**：Qwen3 系列、gpt-oss 系列、GLM 系列、Kimi K2、MiniMax 等 2025-2026 持续迭代；**本报告未逐一核验各家族最新版本号，引用前需查官方 release**。`[无法验证-具体版本]`
- **选型建议**：内网 MVP 优先 20B~32B 级（工具调用可靠性/显存平衡），复杂规划用更大模型，分类/摘要用小模型。

**本地模型跑 agent 的真实短板**：
1. **多步工具调用稳定性**：小模型在 5+ 步后易丢格式/重复调用；需 tool-call 校验器 + 重试 + 最大步数。
2. **并行工具调用**：多数本地模型对并行 tool calls 支持不完整，需串行降级。
3. **结构化输出**：JSON Schema 严格性不一（Ollama 的 `format`、vLLM 的 guided decoding 表现不同），需服务端校验。
4. **长上下文有效利用**：标称 128K 但中段召回差；必须做上下文压缩（摘要 + 工具结果裁剪 + 文件按需读取）。
5. **prompt caching**：vLLM/SGLang 有前缀缓存，Ollama 较弱；agent 系统提示长 → 缓存命中直接决定成本/延迟。
6. **量化损失**：Q4 量化后工具调用准确率明显下降，生产建议 Q8/FP16 或至少 A/B 验证。

**路由与 fallback 实践**：按任务复杂度分级（路由模型先分类）→ 主模型 → 校验失败/超时 → 降级到备用模型（本地大模型或更强云端，若合规允许）→ 记录路由决策到 trace；设置每任务 token/时间预算与最大重试次数。

---

## 6. 竞品与开源格局

### 6.1 定位速览（每项 1~2 句）

- **Dify**：LLMOps + 可视化工作流 + RAG + agent 的一体化平台，自托管企业内网渗透率最高；许可是 Apache 2.0 基础上的附加限制（限制多租户 SaaS 转售/去 logo），非纯 OSI。`[存疑-以 LICENSE 原文为准]` [langgenius/dify](https://github.com/langgenius/dify)
- **n8n**：fair-code 工作流自动化，节点生态最大；2026 年文档中许可页为 **“n8n Community License”**（原 Sustainable Use License 页面重定向至此），限制未授权托管转售。`[已验证-页面标题/重定向]` [n8n 许可](https://docs.n8n.io/n8n-community-license)
- **LangGraph (+ Platform)**：图式 agent 编排库（MIT），Platform 是商业托管/部署层；持久化靠 checkpointer（SQLite/Postgres）。[langgraph](https://github.com/langchain-ai/langgraph)
- **OpenHands**：开源编码 agent（MIT），SWE 任务/沙箱执行强，是“编码场景”最直接的参照物。[OpenHands](https://github.com/All-Hands-AI/OpenHands)
- **Claude Agent SDK**：Anthropic 的 agent 运行时（含 Claude Code 能力），强在工具/权限/子 agent，但绑定 Claude 模型。`[存疑-许可未逐字核]` [claude-agent-sdk-python](https://github.com/anthropics/claude-agent-sdk-python)
- **CrewAI**：角色化多 agent 框架（MIT），Crews + Flows，上手快、生产语义弱。[crewAI](https://github.com/crewAIInc/crewAI)
- **AutoGen / AG2**：微软多 agent 对话框架（MIT），研究属性强；微软 2025 年后主推 Microsoft Agent Framework，AutoGen 处于迁移/维护状态。`[存疑]` [microsoft/autogen](https://github.com/microsoft/autogen)
- **Letta**：有状态 agent + 长期记忆（前 MemGPT，Apache-2.0），记忆层设计值得借鉴。[letta](https://github.com/letta-ai/letta)
- **Activepieces**：开源 Zapier 替代（MIT），偏 SaaS 集成自动化。[activepieces](https://github.com/activepieces/activepieces)
- **Flowise**：可视化 LLM 流程搭建（低代码），偏原型/中小团队。`[存疑-许可]` [Flowise](https://github.com/FlowiseAI/Flowise)
- **Sim (Sim Studio)**：开源 agent 工作流画布，主打可视化编排。`[存疑-许可]` [sim](https://github.com/simstudioai/sim)

### 6.2 对比表

| 项目 | 本地/离线 | 持久执行 | 多项目隔离 | 沙箱 | 许可 | 商业公司 |
| --- | --- | --- | --- | --- | --- | --- |
| Dify | ✅ 自托管 | 部分（工作流重跑，无 durable replay） | 多 workspace（企业版） | 弱（代码节点无强隔离） | Apache 2.0 + 附加限制 | ✅ LangGenius |
| n8n | ✅ 自托管 | 部分（失败重试，无事件重放） | 多项目 | 弱 | n8n Community License (fair-code) | ✅ n8n GmbH |
| LangGraph | ✅ 库 | ✅ checkpointer + 恢复 | 需自建 | 无 | MIT | ✅ LangChain |
| OpenHands | ✅ | 部分（会话恢复） | 弱 | ✅ Docker 运行时 | MIT | ✅ All Hands AI |
| Claude Agent SDK | ✅ 但需 API | 部分（session） | 弱 | ✅（Claude Code 沙箱） | `[存疑]` | ✅ Anthropic |
| CrewAI | ✅ 库 | 弱 | 需自建 | 无 | MIT | ✅ CrewAI Inc |
| AutoGen/AG2 | ✅ 库 | 弱 | 弱 | 无 | MIT | 微软/社区 |
| Letta | ✅ 自托管 | 状态持久（记忆） | 多 agent | 弱 | Apache-2.0 | ✅ Letta |
| Activepieces | ✅ 自托管 | 弱 | 多项目 | 弱 | MIT | ✅ Activepieces |
| Flowise | ✅ 自托管 | 弱 | 弱 | 无 | `[存疑]` | ✅ FlowiseAI |
| Sim | ✅ 自托管 | 弱 | 弱 | 无 | `[存疑]` | ✅ Sim Studio |
| **Temporal**（对照） | ✅ 自托管（重） | ✅✅ 强 | 命名空间 | 无（需自建） | MIT | ✅ Temporal |
| **OpenAI Agents SDK**（对照） | 部分（需 API/本地模型） | ✅ sessions + sandbox 可恢复 | 弱 | ✅ Sandbox Agents | `[存疑]` | ✅ OpenAI |
| **DeepSeek dsh-superagent**（参照实现，§1.5） | ✅ 自托管（需 DSH profile） | ✅ 单 SQLite + Outbox | ❌ 单仓库 | ❌ 无（OS 用户直跑命令） | MIT | DeepSeek Harness 团队（自述研究原型） |

### 6.3 “本地优先 + 持久调度 + 生产级”空位判断

- **空位成立**：上述项目分成四类——工作流平台（Dify/n8n/Activepieces/Flowise/Sim）、agent 框架库（LangGraph/CrewAI/OpenAI Agents SDK/Claude Agent SDK/Letta）、编码 agent（OpenHands）、durable 基础设施（Temporal/Restate/DBOS）。**没有开源项目把“durable 调度 + 沙箱 + 项目隔离 + 审计 + 离线运维面”打成一个可交付产品**——2026-10 的 dsh-superagent-prototype（§1.5）证明了“单机持久编排”可行，但它是 DSH 插件、单仓库、无沙箱、自述研究原型，仍不构成产品。
- **但窗口在收窄**：① OpenAI Agents SDK 的 **Sandbox Agents**（可恢复沙箱会话）正在从上游吞并“agent runtime + 沙箱”；② Dify 在“内网自托管 + 企业可视化”上渗透极强，任何“平台”叙事都会被拿来对比；③ Temporal 在 AI 场景的品牌占位已建立；④ DeepSeek 2026-10 开源 dsh-superagent-prototype，说明大厂已进入“本地主动式 agent”，但走的是 harness 插件路线（无沙箱、单仓库）。
- **最强竞品（分场景）**：企业内网落地/预算审批 → **Dify**；工程团队想自己掌控 → **OpenAI Agents SDK + Temporal**；编码/PR 场景 → **OpenHands**。若只选一个作为“整体最强竞品”：**Dify**（自托管渗透率 + 完整产品面）。
- **Lofri 唯一可持续的差异化**：**离线/合规/长周期值守/审计回放**这四件事的组合，而不是“又一个 agent 框架”。产品叙事应避免“我们也支持多 agent”，改为“**你的 agent 任务在断网内网里 7×24 不丢、不重复、可回放、可审计**”。

---

## 7. 对 V1.0 设计文档的技术纠错

> 逐条列“问题 → 证据/理由 → 修正建议”，按严重度排序（第 1 条为 2026-11-05 修订项，保留首位便于对照上一版）。

| # | 严重度 | V1.0 原文/隐含假设 | 问题 | 修正建议 |
| --- | --- | --- | --- | --- |
| 1 | 🟠 中高 | “核心架构对齐 DeepSeek SuperAgent 思想”（§二） | **该框架真实存在**：`deepseek-ai/dsh-superagent-prototype`（2026-10-31 创建，TypeScript，MIT，单 commit，约 18.7k stars；见 §1.5）。但 README 自述为 **research prototype，非官方 DeepSeek 产品**，且 V1.0 未写仓库/版本/定位，读者无法判断参考的是“研究原型”还是“官方 SDK”；其技术形态（DSH bundle、单仓库、无沙箱、依赖 DSH 0.2.1-alpha）也不可照搬 | 精确化为：“参考 DeepSeek Harness 团队 2026-10 开源的 **dsh-superagent-prototype**（研究原型，非官方产品），借鉴其 Source→Trigger→Eval(Gate+Assessment)→Mandate→Ticket→Assignment 领域模型与‘注意力优先’原则；不复用其 DSH bundle 技术形态” |
| 2 | 🔴 高 | “品牌独占性良好，无重名冲突风险”（§0 品牌核查） | 仅做了浅层检索却给出法律性质结论。旧工作名 `SlomwAgent` 检索（GitHub 仓库 0 / npm 404 / PyPI 404）本身成立，但被写成了法律结论。新名 `Lofri` 初查：GitHub 仓库搜索 4 个个人小仓库（无同名产品）、`lofri` 个人 handle 已被占用、npm/PyPI 均 404 空闲、`lofri.com` 已注册、`.dev/.io/.ai` 无 A 记录；**商标（CNIPA/USPTO）与 GitHub 全站代码搜索未做** | 表述改为“初查未发现同名产品；商标、域名、代码搜索风险未评估，发布前必须补”；并注明组织名用 `lofri-ai` / `lofri-labs` |
| 3 | 🔴 高 | “PostgreSQL（任务/配置/审计/记忆）+ Redis（事件总线/分布式锁/订阅）”（§六.4） | 与“离线优先、`docker compose up` 一分钟启动、单机优先”直接冲突；且 Redis 事件总线不可作为可靠事件日志（无重放语义），分布式锁在单机无意义 | MVP 改为 **SQLite（WAL）事件日志 + 投影表**，单进程/单写者；Postgres/Redis 作为集群模式可选项，并在文档中明确“单机不需要 Redis” |
| 4 | 🔴 高 | “任务冻结与断点续跑”列为**进阶扩展**（§四.2） | 断点续跑/持久化恢复是本项目**核心差异化**，放进阶等于差异化不成立；且后补需要重构执行模型 | 前移到 MVP：即使最小实现，也要有“事件落盘 + 重启后从最后完成步骤恢复” |
| 5 | 🟠 中高 | “Router 全局唯一入口” + “Worker 事件直通订阅，不经过 Router”（§二.3/§二.4） | 架构原则自相矛盾；直通会绕过聚合与审计链路，故障时状态双写不一致 | 统一为“**所有事件先写事件日志**（Router 消费），直通仅作为低延迟通知通道”；审计与回放只认日志 |
| 6 | 🟠 中高 | “Watchdog 旁路巡检所有任务、负责失败重试/队列唤醒”（§二.3） | 与 durable execution 的重放恢复职责重叠，容易两套状态机打架；旁路进程做“写操作”破坏单一职责 | Watchdog 只做**观测 + 告警 + 触发**（发信号给调度器），恢复由事件日志重放负责；Watchdog 不直接改任务状态 |
| 7 | 🟠 中高 | “Go 控制面 + 可内嵌 Python 运行时”（§六.2） | 双运行时带来 Python ABI/依赖/打包/崩溃域问题，Windows 上内嵌 CPython 尤其痛苦（DLL 搜索路径、venv、证书）；Python 崩溃会带走 Worker | 二选一：**Go 控制面 + Python Worker 独立进程（JSON-RPC/gRPC over stdio）**，或**全 Go**（工具调用用 Go 重写）；不要进程内嵌 |
| 8 | 🟠 中高 | “MCP 工具调用”（§六.2，无版本） | 未钉协议版本；MCP 2026-07-28 已移除 session/initialize，按旧模型实现会返工 | 明确“MCP Client，支持 2026-07-28 与 2025-11-25 协商；传输 stdio + Streamable HTTP；不实现 OAuth（内网 PAT/mTLS）”。**不要**把 MCP Server 放进 MVP |
| 9 | 🟠 中高 | “默认沙箱执行”（全篇） | 未定义 Windows 方案；Windows 上 gVisor/Firecracker 不可用，Docker Desktop 商用需付费 | 增补“沙箱矩阵”：Linux=Docker(+gVisor 可选)；Windows=Docker Desktop/WSL2 或 Hyper-V；降级=Job Object + 路径/命令白名单 + 无网络；MVP 默认档写明是哪一个 |
| 10 | 🟡 中 | “4~6 周完成 Phase 1（Router+Worker+Watchdog+模型适配+单任务 ReAct 全流程）”（§七.2） | 低估：仅 durable 事件日志 + 恢复 + MCP 客户端 + 沙箱 + 离线打包就是 10~16 周；4~6 周只能做出 demo | 工期改为 12~16 周，或砍范围：Phase 1 = 单机 + SQLite 日志 + MCP stdio + 进程级沙箱 + 1 个内置场景（如 PR 评论生成） |
| 11 | 🟡 中 | “核心 Apache 2.0 + 企业功能 BUSL-1.1 或商业授权”（§七.1） | BUSL **不是 OSI 认证的开源许可**，与“开源产品”定位冲突；“核心不阉割”与商业边界也没定义清楚，社区会对 open-core 敏感 | 建议全量 Apache-2.0 + 商业支持/托管/咨询变现，或明确 open-core 的功能边界并提前公告；若坚持 BUSL，文档不得自称“开源” |
| 12 | 🟡 中 | “双模式：单机 Compose + 集群 K8s” 写进核心架构（§二.5），但 K8s 在 Phase 3 | 文档承诺与路线图矛盾；K8s 模式会反向污染 MVP 抽象（分布式锁、Namespace 配额） | MVP 只承诺单机；集群模式作为“架构预留”（接口抽象）而非承诺；Helm Chart 明确 Phase 3 |
| 13 | 🟡 中 | “React + Shadcn UI / Ant Design + TanStack Query + Zustand”（§六.3） | 选型本身合理，但“Shadcn / AntD”二选一未定；两者混用会造成样式与组件语义冲突；离线场景还要保证字体/图标/CDN 全部本地化 | 定一个（建议 Shadcn + Tailwind，体积小、可离线）；构建产物 `go:embed` 进单二进制，避免部署时依赖 Node |
| 14 | 🟡 中 | “项目级配额、P0/P1/P2 优先级队列、抢占、资源锁、快照冲突检测”（§三） | 单机 MVP 阶段属于过度设计，先做会拖慢核心闭环 | MVP 只做“项目级并发上限 + FIFO”；优先级/抢占/资源锁/快照留到有多租户真实需求时 |
| 15 | 🟢 低 | “跨设备断点续跑”（§一.2 差异化表） | 纯本地 SQLite 模型下，跨设备需要同步层（对象存储/rsync/中心服务），不能声称“默认支持” | 改为“单机崩溃恢复”；跨设备同步作为独立特性（导出/导入任务包）另行设计 |
| 16 | 🟢 低 | “OTel 追踪、Prometheus 指标”列为进阶（§四.2） | 对持久执行系统，**事件日志即 trace 源**，审计/回放是刚需不是进阶 | MVP 就输出 OTel（哪怕只到 OTLP 文件/本地 collector）；评测与回放复用同一事件日志 |

---

## 8. 事实核查附录

### 8.1 Lofri 品牌检索

| 渠道 | 查询方式 | 结果（2026-11-05） | 结论 |
| --- | --- | --- | --- |
| GitHub 仓库搜索 | REST `/search/repositories?q=lofri+in:name` | `total_count: 4`（均为个人小仓库，无同名产品/组织） | 未发现同名产品；`lofri` 个人 handle 已被占用，组织名建议 `lofri-ai` / `lofri-labs` |
| npm | `GET https://registry.npmjs.org/lofri` | HTTP 404 | 包名空闲 `[已验证]` |
| PyPI | `GET https://pypi.org/pypi/lofri/json` | HTTP 404 | 包名空闲 `[已验证]` |
| GitHub 代码搜索 | 需认证，本次未执行 | 未覆盖 | README/代码内提及**未核查** `[无法验证]` |
| 域名 | DNS A 记录 | `lofri.com` 有解析（已注册）；`lofri.dev` / `lofri.io` / `lofri.ai` 无 A 记录 | 以后者为准，注册前用 WHOIS 复核 |
| 商标库（CNIPA/USPTO） | 本次未执行 | — | **发布前必须补做** `[无法验证]` |

> 注：2026-11-05 使用 GitHub Search API（匿名）+ npm/PyPI 直连；`SlomwAgent` 旧工作名的同名检索结果保留在 V1.0 归档与本报告上一版记录中（仓库 0 / npm 404 / PyPI 404）。GitHub 匿名 API 有速率限制（core 60/h），本次 handle 查询曾触发限流，已用页面访问交叉确认。

### 8.2 “DeepSeek SuperAgent 思想”（2026-11-05 修正）

- **结论：真实存在，上一版“无公开出处”的判断错误，已作废。**
- 事实：仓库 `deepseek-ai/dsh-superagent-prototype`（<https://github.com/deepseek-ai/dsh-superagent-prototype>）创建于 **2026-10-31 20:05:39 +0800**，仅 1 个 commit，TypeScript，**MIT**，约 1.21 万行 `.ts`；公开约 18.7k stars / 2.1k forks（页面数据）。README 首段自述 **“Research prototype for reference only, not an official DeepSeek product”**，并注明其对应文章《Exploring Super-agent Design: Towards a More Autonomous Agent System》，原型与文章/内部版本不完全一致。`[已验证-本地 clone]`
- 详细拆解见 **§1.5**（定位、领域模型、授权/注意力、stored-work-first 恢复、可复用/不可复用、与 Dify/Temporal/OpenHands 差异）。
- **为什么上一版会判错**：只查了 DeepSeek API 文档站与 GitHub 组织页，未查仓库搜索与 harness 生态；API 文档不列这类研究原型。教训：**“官方文档没有”≠“不存在”**，对“某某团队/某某思想”类断言必须先做 GitHub 搜仓库再下结论。
- 对 V1.0 的正确写法：写明“参考 DeepSeek Harness 团队 2026-10 开源的 dsh-superagent-prototype（研究原型、非官方产品、依赖 DSH 0.2.1-alpha）”，借鉴其领域模型与心智模型，不复用其插件技术形态。

### 8.3 主要来源 URL 汇总

**参照实现**：https://github.com/deepseek-ai/dsh-superagent-prototype （本地 clone：`.ref/dsh-superagent`）

**协议层（MCP / A2A / 指令文件 / OpenAI）**
- MCP：https://modelcontextprotocol.io/specification/versioning ｜ https://modelcontextprotocol.io/specification/2026-07-28/changelog ｜ https://modelcontextprotocol.io/specification/2026-07-28/basic/transports ｜ https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization
- MCP 扩展/Registry：https://modelcontextprotocol.io/extensions/overview ｜ https://modelcontextprotocol.io/extensions/apps/overview ｜ https://modelcontextprotocol.io/extensions/skills/overview ｜ https://modelcontextprotocol.io/extensions/tasks/overview ｜ https://modelcontextprotocol.io/registry/about ｜ https://registry.modelcontextprotocol.io/
- A2A / 指令文件 / OpenAI：https://a2a-protocol.org/latest/specification/ ｜ https://a2a-protocol.org/latest/whats-new-v1/ ｜ https://github.com/a2aproject/A2A ｜ https://a2a-protocol.org/latest/blog/2026/08/27/a-new-chapter-for-a2a-joining-the-agentic-ai-foundation/ ｜ https://agents.md/ ｜ https://aaif.io/ ｜ https://openai.github.io/openai-agents-python/

**持久化执行**：https://temporal.io/ ｜ https://docs.temporal.io/ ｜ https://restate.dev/ ｜ https://docs.restate.dev/ ｜ https://docs.dbos.dev/ ｜ https://www.inngest.com/docs ｜ https://github.com/Netflix/conductor

**沙箱与安全**
- https://gvisor.dev/ ｜ https://firecracker-microvm.github.io/ ｜ https://e2b.dev/docs ｜ https://www.daytona.io/docs
- https://webassembly.org/ ｜ https://component-model.bytecodealliance.org/ ｜ https://github.com/google/nsjail ｜ https://github.com/containers/bubblewrap ｜ https://genai.owasp.org/llm-top-10/ ｜ https://simonwillison.net/series/prompt-injection/

**可观测与评测**：https://opentelemetry.io/docs/specs/semconv/ ｜ https://opentelemetry.io/docs/specs/semconv/gen-ai/ ｜ https://opentelemetry.io/docs/specs/semconv/registry/attributes/mcp/ ｜ https://langfuse.com/ ｜ https://phoenix.arize.com/ ｜ https://www.langchain.com/langsmith ｜ https://www.promptfoo.dev/ ｜ https://inspect.aisi.org.uk/

**本地模型**：https://ollama.com/ ｜ https://docs.vllm.ai/ ｜ https://docs.sglang.ai/ ｜ https://github.com/ggml-org/llama.cpp ｜ https://lmstudio.ai/ ｜ https://github.com/songquanpeng/one-api ｜ https://api-docs.deepseek.com/

**竞品**
- https://github.com/langgenius/dify ｜ https://docs.n8n.io/n8n-community-license ｜ https://github.com/langchain-ai/langgraph ｜ https://github.com/All-Hands-AI/OpenHands
- https://github.com/anthropics/claude-agent-sdk-python ｜ https://github.com/crewAIInc/crewAI ｜ https://github.com/microsoft/autogen ｜ https://github.com/letta-ai/letta ｜ https://github.com/activepieces/activepieces ｜ https://github.com/FlowiseAI/Flowise ｜ https://github.com/simstudioai/sim

---

## 9. 给 Lofri 的 MVP 技术决议（建议直接采纳）

| 决策点 | 建议 | 理由 |
| --- | --- | --- |
| 复用策略 | **Reuse Before Build**：模型调用用 `openai` 官方 SDK、MCP 用官方 `mcp` SDK、CLI 用 typer、重试用 tenacity、日志用 structlog、SSE 用 sse-starlette、前端用 Naive UI、评测用 promptfoo、trace 用 OTel+Langfuse；自研仅限持久执行/授权审计/Ticket-Step/上下文裁剪 | 用户明确要求避免重复造轮子；完整复用地图见设计文档 §3.6 |
| 核心运行时语言 | **Python 3.12 单栈**（控制面 + Worker + CLI 同一 wheel）；不做 Go+Python 双运行时 | 单人效率优先；跨语言=两套工具链/CI/调试器，而单机 <50 线程时性能收益可忽略（见 mvp-engineering ADR-1） |
| 持久化 | **SQLite WAL 事件日志 + 投影表 + 幂等键**；接口抽象 `EventStore` | 离线单机、可回放、无外部依赖 |
| 任务模型 | 领域模型对齐 §1.5（Source/Trigger/Thread/Eval(Gate+Assessment)/Mandate/Ticket/Assignment），默认 accept mode = observe | 与生态术语一致，且自带授权语义 |
| 调度 | 单进程 asyncio 调度循环 + 项目级并发槽 + FIFO；不做抢占 | 先保证正确性 |
| 工具协议 | MCP Client（stdio 优先 + Streamable HTTP），版本协商 2026-07-28 / 2025-11-25 | 复用生态，不做 server |
| 沙箱 | **默认 local（开发/自用，明确非安全边界），生产建议 docker**；Windows 无 Docker 时降级 Job Object + 白名单 + 无网络 | 覆盖 Windows 真实环境，且与 dsh 原型（无沙箱）形成差异化 |
| 模型层 | OpenAI 兼容 `/v1/chat/completions` 抽象 + 能力探测 + 校验重试 + fallback | 本地网关现实约束 |
| 可观测 | 事件日志即 trace；导出 OTLP（`gen_ai.*` + `lofri.*`） | 审计/回放/评测复用 |
| 指令文件 | 读 AGENTS.md（最近优先）+ 兼容 SKILL.md 目录 | 复用生态格式 |
| 许可 | Apache-2.0 全量 + 商业支持 | 与“开源”定位自洽 |
| 工期 | 基准 55 人日（含测试）；v0.1 CLI 可用约 20 人日 / 4 周；完整 v1.0 约 9.5~10 周全职（累计 48.5 人日） | 范围决定工期，按垂直切片排期 |
