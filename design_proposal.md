# Lofri · 本地化开源持久化智能体平台（设计文档）

> **文档版本**：V2.0
> **日期**：2026-11-05（V1.0 初稿同日，已归档至 `docs/archive/design_proposal_v1.0.md`）
> **文档定位**：产品设计 + 架构设计 + 技术选型依据，是 `development_plan.md`（开发计划）的输入
> **命名释义**：Lofri = **Lo**cal（本地化）+ **fri**（北欧语 free，自由），中文名 **洛栖**（洛：流动/开放；栖：栖居/静默值守）。5 字母、2 音节，寓意"在自己的地方自由栖居"。主打长周期后台运行、数据全程不出域、稳定可靠的生产级智能体调度。

---

## 0. 摘要与版本说明

### 0.1 一页纸

- **是什么**：一套开源、离线优先、单机可部署的 **Agent 运行时与调度平台**——把"不可靠、跑一半会断、出了事查不清"的 Agent demo，变成"可托管、可审计、可断点续跑、可多项目隔离"的长期值守服务。
- **给谁**：①企业内网研发团队（PR 评审、Issue 修复、测试生成）；②有私有化硬要求的安全合规部门；③想在本地跑长任务但不想自己造调度轮子的个人开发者。
- **凭什么**（护城河按优先级）：
  1. **持久执行内核**：事件溯源 + 步骤级检查点 + 租约恢复，进程被 kill -9 也能续跑；
  2. **权限与审计原语**：工具能力白名单 + 审批 Gate + 全链路事件留痕，企业敢用；
  3. **协议原生**：MCP Client 接工具（MVP 必做）；MCP Server 把平台能力暴露给外部 Agent（v1.0 后生态布局）；
  4. **迁移成本**：单机 SQLite 起步、无需 Redis/PostgreSQL/K8s，5 分钟跑起来，后期再演进。
- **怎么做**：单人约 4 周出第一个可用版本（CLI，内核+Agent 循环+审批），6~7 周出带 Web UI 的 MVP，再用自己的产品开发自己的产品（Dogfooding，见 §13 与开发计划）。
- **不做什么**：不做通用聊天机器人、不做低代码工作流画布全家桶、不做模型训练/微调、MVP 不做多租户 SaaS 与 K8s。

### 0.2 V1.0 → V2.0 变更摘要

V1.0 的方向正确，但存在三类问题：**定位过宽**（通用平台）、**工程不可落地**（Go 控制面 + 内嵌 Python + PG + Redis，单人 4~6 周不可能交付）、**关键设计缺失**（无数据模型、无状态机、无 API 契约、无威胁模型、无成功指标）。V2.0 逐项修正：

| 主题 | V1.0 | V2.0 | 修订原因 |
| --- | --- | --- | --- |
| 产品定位 | 通用「智能体平台」 | 先做「Agent 运行时/调度层」，垂直打透内网研发自动化 | 平台型叙事无法验证，也无法在 4 周内交付 |
| 核心引擎 | Router + Worker + Watchdog（概念级） | **持久执行内核**（事件溯源 + 检查点 + 租约 + 幂等），Watchdog 降为 Reconciler | 可靠性是真正门槛，必须显式建模 |
| 技术栈 | Go 控制面 + 内嵌 Python Worker + PostgreSQL + Redis | **Python(FastAPI) 单体 + SQLite WAL + 可选 Docker**；PG/Temporal/K8s 均为演进选项 | 单人可交付；MVP 阶段分布式组件是负资产 |
| 协议层 | 仅"提及" MCP | **MCP 原生**（MVP 做 Client；Server 模式 v1.0 后）、AGENTS.md 兼容、A2A 预留 | 生态已标准化，工具不必自建 |
| 安全 | 沙箱 + 审批（笼统） | **威胁模型驱动**：注入防护、能力白名单、密钥代理、审批 Gate、审计 | 企业采购底线 |
| 可观测 | 列为"进阶扩展" | **一等公民**：OTel GenAI Trace、事件重放、成本账本、Eval 闭环 | 没有可观测就没有迭代 |
| 数据/API | 无 | 完整实体模型 + DDL + REST/SSE 契约（详见 `docs/research/mvp-engineering.md`） | 不具备可实现性 |
| 工期 | Phase1 4~6 周 + Phase2 3~4 周（团队口径） | 单人 v0.1 3.5~4 周、MVP 6.5 周、v1.0 9.5~10 周（累计约 48.5 人日） | 口径必须与资源匹配 |
| 开源策略 | 核心 Apache-2.0 + 高级功能 BUSL-1.1 | 核心 Apache-2.0；**v1.0 前不引入 BUSL**，Open-Core 待有企业客户后再评估 | 早期 BUSL 会劝退社区与二次开发 |
| 自举 | 无 | **Dogfooding 作为一等研发机制**（L0→L4 成熟度模型） | 用户核心诉求：用 MVP 迭代产品本身 |
| 复用策略 | 未讨论，默认倾向自研 | **Reuse Before Build（复用优先）**：先对照成熟开源 Agent/库，自研仅限四个模块，并给出复用地图（§3.6） | 用户明确要求：避免重复造轮子，设计不得弱于成熟开源产品 |
| 参考实现 | 声称「对齐 DeepSeek SuperAgent 思想」，但无出处、无法核对 | **已核验** DeepSeek 于 2026-10-31 开源 `dsh-superagent-prototype`（TypeScript/MIT，约 1.87 万 star，自述"研究原型、非官方产品"）；吸收其注意力优先哲学与 Source→Trigger→Eval→Mandate→Ticket→Assignment 领域模型（见 §3.5） | 用户提供地址 + 官方仓库与设计文档核验 |
| 品牌结论 | 声称"已检索、无重名" | 降级为"待核查"，核查过程与结论见 `docs/research/2026-landscape.md` | 不把未验证结论写成品牌资产 |
| 产品命名 | Slomw（Slow+Local；海外用户难发音、难拼写） | **Lofri / 洛栖**（Local + Free + 栖）；已完成 npm/PyPI/GitHub/DNS 初查（2026-11-05） | 用户要求：本地化、自由、精巧、简短；旧名不可自然发音 |

### 0.3 本版十一条结论

1. **模型能力不再是瓶颈，工程可靠性才是**。2026 年 Agent 的竞争点从"能不能做"转向"能不能稳定跑完、出事能不能查、权限能不能收住"。
2. **持久化执行（Durable Execution）应当是产品内核，而不是后期增强**。这是 Lofri 与 CrewAI/Dify 类产品的真正分界。
3. **单机优先不是妥协，是策略**。SQLite + 进程内调度足以支撑单机几十路并发（瓶颈在 LLM 延迟），把复杂度留给产品而不是基础设施。
4. **MCP 是必须原生支持的协议**（而非"可对接"）。工具生态交给社区，平台只做治理层：注册、权限、审计、成本。
5. **安全模型必须以"提示注入下的工具越权"为中心**。这是本地化 Agent 进入企业内网的唯一门槛。
6. **可观测与 Eval 是迭代基础设施**：没有 trace/重放/评测集，就无法判断一次改动是变好还是变坏。
7. **MVP 应是一条垂直切片**（Issue → 修复 → PR），而不是一堆并列功能。切片跑通即证明平台价值。
8. **前端只做"任务可观测性"**：列表、详情时间线、审批、模型配置。不做低代码编排画布。
9. **开源是获客与信任机制，不是商业模式**。核心永不阉割；企业能力（SSO/RBAC/HA/审计导出）后置。
10. **自举（用产品开发产品）必须工程化**：每周固定用 Lofri 完成真实仓库任务，失败模式反哺平台能力清单。
11. **复用优先是工程纪律，不是口号**：除持久执行、授权审计、Ticket/Step 语义、上下文裁剪外，其余组件一律用成熟开源；自研必须有对照基线与替换路径，否则就不做这个功能。

### 0.4 MVP 快速落地路径（与开发计划对应）

> **关键认知**："MVP 可用"不等于"UI 做完"。第一次真正可用的标志是 **CLI 能稳定跑真实任务**——那时就可以开始 Dogfooding，UI 是给内测团队的门面，可以后置。

| 阶段 | 周期（全职 5 天/周 ／ 每周 30h） | 交付 | 可验证的"完成"标准 |
| --- | --- | --- | --- |
| **v0.1 CLI 可用** | 3.5~4 周 ／ 5~6 周 | 持久内核（事件日志/状态机/租约/恢复）+ ReAct 循环 + 4 个内置工具 + local 沙箱 + CLI 审批 + 成本账本 | `kill -9` 后续跑成功；一条真实任务（读仓库/改文件/跑测试）从提交到完成；开发者可日常自用 |
| **v0.2 MVP 产品版** | 累计 6.5 周 ／ 8.5~9 周 | Web 四页（仪表盘/任务列表/详情时间线/模型配置）+ SSE + 项目策略 + docker 沙箱（可选）+ MCP Client + Source/Webhook + Gate 准入（observe） | 浏览器里可创建任务、看每步 token/成本、点审批；**真实 PR 预评审端到端跑通，≥3 条评论被采纳** |
| **v0.3 自举版** | 累计 8 周 ／ 10.5~11 周 | 场景模板、黄金任务评测集、审计导出、备份恢复、离线安装包、Doctor 自检 | 用 Lofri 处理自己仓库 3 个真实 Issue，产出可评审 PR |
| **v1.0 开源版** | 累计 9.5~10 周 ／ 12.5~13.5 周 | 文档、安全验证、发布流程、可选 Helm | 断网环境 30 分钟装好并跑通示例 |

> 以上基于约 55 人日的模块级基准估算（纯人工；借助编码 Agent 的实际投入约 40~49 人日），详见 `docs/research/mvp-engineering.md` §11；任务级分解、依赖、验收标准与风险应对见 **[development_plan.md](./development_plan.md)**。
> **若只服务自己**：做到 v0.1 即可停止投入 UI，把剩余时间全部用于 Dogfooding；UI 只在需要给第二个用户演示时再补。

---

## 1. 项目定位与核心价值

### 1.1 一句话定位（修订）

> **Lofri 是面向私有化环境的 Agent 运行时：让长周期、多步骤、需要动文件/动命令/动仓库的 AI 任务，在本地稳定跑完、随时可审计、断点可续跑。**

与 V1.0"平台"叙事的区别：平台是结果，不是起点。先用"运行时"占据一个清晰心智——**Agent 的进程管理与可靠性层**，再向平台扩展。

### 1.2 趋势判断（2025→2026）与设计含义

| # | 趋势 | 对设计的含义 |
| --- | --- | --- |
| 1 | **Agent 形态从"对话"转向"长时值守/后台任务"**（编码 Agent、运维 Agent、驻场 Agent） | 任务生命周期必须持久化，不能随进程/会话结束；断点续跑是刚需而非加分项 |
| 2 | **协议标准化**：MCP 成为工具接入的事实标准；A2A 解决 Agent 间互操作；AGENTS.md / SKILL 类约定统一指令入口 | 不做私有工具协议；MCP Client 先行、Server 后置；项目配置读取 `AGENTS.md` 约定 |
| 3 | **Durable Execution 从工作流社区进入 Agent 基础设施**（Temporal/Restate/DBOS 等理念下沉） | 借鉴其语义（幂等、检查点、重放），但自研轻量内核，避免 MVP 引入运维负担 |
| 4 | **沙箱从"容器"走向分层**（容器 → gVisor/microVM → WASM） | 抽象 Sandbox 后端接口；MVP 用 local/docker 两档，预留强隔离后端 |
| 5 | **本地推理栈成熟**（Ollama / vLLM / SGLang / llama.cpp），中小模型工具调用可用性提升 | 模型层只做 OpenAI 兼容 + 多后端路由，不做私有推理协议；离线部署成为卖点 |
| 6 | **成本工程一等化**（prompt caching、模型分级路由、预算治理） | 每个 Step 记 token/费用，项目/任务级硬预算，超限暂停而非烧钱 |
| 7 | **可观测从日志走向 GenAI 语义 Trace + Eval 一体化** | Thread→Step→LLM/Tool span 的 trace 模型；内置 eval 数据集与回放 |
| 8 | **安全焦点从"模型越狱"转向"提示注入下的工具越权"** | 权限模型必须与模型解耦（模型说不能信，策略引擎说了算）；默认最小权限 |
| 9 | **开源 Agent 平台竞争从"功能多"转向"可靠性与治理"** | 差异化押注持久执行、权限审计、项目隔离，而不是工具数量与画布 |
| 10 | **私有化 / 离线部署需求持续增长**（数据不出域、内网合规） | 全链路离线可安装：镜像、模型、依赖、字体、前端资源；支持私有 CA |
| 11 | **"主动式、注意力优先"的 Agent 开始有头部背书**：DeepSeek 于 2026-10-31 开源 `dsh-superagent-prototype`（研究原型，1.87 万 star），明确"尽可能少占用人的注意力、尽可能多交付价值" | 方向被验证；但它依赖 DSH Session 且面向单仓库，独立运行时/离线多项目/持久执行仍是空位（详见 §3.5） |

> 上述趋势的具体版本、协议细节与竞品证据，见 `docs/research/2026-landscape.md`（带来源链接）。

### 1.3 竞品格局与本产品空位

| 类别 | 代表 | 强项 | 对 Lofri 的启示 |
| --- | --- | --- | --- |
| 低代码编排平台 | Dify、n8n、Flowise、Activepieces | 上手快、集成多、可视化 | 不与其拼"画布"；可做其执行后端或互补 |
| Agent 框架/编排库 | LangGraph、CrewAI、AutoGen(AG2)、OpenAI Agents SDK | 开发体验、生态 | 不与其拼"框架 API"；做框架之上的运行时 |
| 编码 Agent 产品 | OpenHands、Claude Code、Codex 类 | 单机编码能力强 | 可被 Lofri 调度为"工具型 Agent"；差异化在值守与治理 |
| 持久执行平台 | Temporal、Restate、DBOS、Inngest | 可靠性语义完整 | **最强潜在竞品组合**：Temporal + 自研 Agent 循环；Lofri 的答案是"开箱即用的 Agent 语义" |
| 可观测/评测 | LangSmith、Langfuse、Phoenix | Trace 与评测 | 不自建全套，先 OTel 标准导出，可对接 |

**空位判断**：市场上"低代码编排"和"编码 Agent 单机工具"都已拥挤，但**"本地优先 + 持久执行 + 多项目隔离 + 权限审计"四者兼备的开源产品**仍然稀缺。Temporal 有可靠性但没有 Agent 语义；Dify 有编排但没有真正的崩溃恢复与权限原语；编码 Agent 有单体能力但没有多项目值守与审计。Lofri 的定位窗口成立，但窗口不会一直开着——**先发优势取决于 12 个月内能否把可靠性做成可演示的差异化**。

### 1.4 目标用户与场景（收敛）

- **P0 用户（MVP 唯一聚焦）**：5~50 人的内网研发团队，已有 GitLab/Gitea，愿意自建模型服务，痛点是"重复性研发杂活没人干、外包不安全"。
- **P0-a 场景（v0.2 第一个演示，已拍板）**：**PR 预评审**——对 PR diff 做风险点、测试缺口、风格与安全问题的结构化评论，直接发回拉取请求；轻、可控、当天可验证。
- **P0-b 场景（v0.3，自举主场景）**：内网仓库 Issue/Bug → Agent 定位 → 改代码 → 跑测试 → 提 PR → 人工评审。
- **P1 场景**：监控告警自动跟进（拿到告警 → 查日志 → 出初步结论 → 建工单）；定时巡检与周报生成。
- **P2 场景**：文档与知识库联动、数据批处理、多仓库治理。
- **明确非目标用户**：需要公网 SaaS 多租户的团队、需要拖拽画布的业务人员、只想聊天问答的用户。

### 1.5 非目标（Scope Guard，防止范围蔓延）

1. 不做通用聊天助手/知识库问答产品；
2. 不做低代码可视化编排画布（P2 之后再讨论）；
3. 不做模型训练、微调、推理引擎（只做网关适配）；
4. MVP 不做多租户、SSO、K8s Operator；
5. 不做 Agent 应用市场（先做协议兼容，让社区工具通过 MCP 接入）；
6. 不承诺"全自动无人值守"——人机协同（审批 Gate）是产品的一部分，不是缺陷。

### 1.6 命名与品牌（2026-11-05 已定）

**产品名：Lofri（中文：洛栖）**

| 维度 | 对应 | 说明 |
| --- | --- | --- |
| 本地化 | **Lo**cal | 离线、单机、数据不出域 |
| 自由 | **fri**（北欧语 free，与 freehold 同源） | 开源、可自持、不被 SaaS 绑定 |
| 精巧 | 5 字母 / 2 音节；中文名 2 字（洛栖） | 轻、完整、安静，不做大而全 |
| 静默值守 | 栖 | 停驻、栖息、只在需要时出现 |

- **读音**：英文 LOH-free；中文"洛栖"（luò qī）。
- **命名逻辑**：V1.0 的 Slow+Local 方向正确，但 "Slomw" 不可自然发音、难拼写；Lofri 保留 Local 的 "Lo"，用 "fri" 明确"自由/自有"，比抽象缩写更可解释，也比纯中文名更适合开源。
- **可用性核查（2026-11-05，非法律结论）**：
  - npm `lofri` = 404（空闲）；PyPI `lofri` = 404（空闲）；
  - GitHub 个人 handle `lofri` 已被占用 → 组织名建议 `lofri-ai` 或 `lofri-labs`；
  - `lofri.com` 已有解析记录（已注册）；`lofri.dev` / `lofri.io` / `lofri.ai` 当前无 A 记录（可能可注册，以注册商/WHOIS 为准）；
  - 商标（CNIPA/USPTO）与 GitHub 全站代码搜索未做——**发布前必须补**，在此之前不得宣称"品牌独占"。
- **备选名（若商标冲突）**：**Alod**（4 字母，allodial"自有地"，语义最正，读音需引导）、**Lokit**（本地工具箱，工具感更强）、**Lofy**（更轻快，但易与 lo-fi/lofty 混淆）。
- **对外一致写法**：品牌 `Lofri`；包名/CLI `lofri`；环境变量 `LOFRI_*`；组织 `lofri-ai`；中文名"洛栖"仅用于品牌语境，技术文档统一用 Lofri。

---

## 2. 设计原则

V1.0 的五条原则保留并升级为九条（第 1 条借鉴 DeepSeek `dsh-superagent-prototype`；第 2 条为 2026-11-05 新增的复用原则），按优先级排序（冲突时上位优先）：

1. **Attention First（注意力优先）**：产品只占用"必须由人决定"的注意力；默认静默，只在有结果、需要决策或无法完成时说话。每一条消息、通知、设置项、面板元素都必须证明"带来的价值 > 消耗的注意力"，否则删掉。落地：observe 模式、待办优先的首页、结构化提问（一次只问一个可执行的问题）、失败如实上报。
2. **Reuse Before Build（复用优先）**：功能设计、实现与组件选型**先对照成熟开源 Agent/库**。任何模块先列 2~3 个开源候选（维护度、许可证、与本地离线部署的匹配度），能用开源就用，能借鉴其设计就不自创概念。**如果自研版本在"持久执行 / 权限审计 / 本地离线"这三个差异化之外并不比开源更好，就不做这个功能。** 自研只保留在四个模块：持久执行内核、授权与审计、Ticket/Step 语义、上下文裁剪策略（详见 §3.6 复用地图）。
3. **Durable First（持久优先）**：任何执行状态都必须可重建；进程崩溃是正常事件，不是异常。
4. **Thin Control Plane（薄控制面）**：调度层不执行任务、不解析模型输出、不碰业务数据；执行层不直接面向用户。
5. **Protocol Native（协议原生）**：工具走 MCP，指令走 `AGENTS.md` 约定，Agent 间互操作预留 A2A；不自造私有生态。
6. **Least Privilege by Default（默认最小权限）**：新项目默认无网络、无写盘、工具白名单为空，逐项显式开启。
7. **Observable by Default（默认可观测）**：每个 LLM 调用、工具调用、审批都是事件；可重放、可审计、可计费。
8. **Local & Offline First（本地离线优先）**：不依赖任何公网服务；能做单机就不做集群。
9. **Dogfooding（自举优先）**：每个版本必须能用于开发下一个版本；不能自举的功能优先级下调。

---

## 3. 总体架构

### 3.1 分层架构（V2）

```
┌────────────────────────────────────────────────────────────────────────┐
│ 接入层  Web UI(Vue3) · REST/SSE API · CLI · Webhook(GitLab/Gitea/GitHub)│
│         鉴权：本地 Token / 项目级 API Key（MVP）；SSO 后置                 │
└──────────────────────────────┬─────────────────────────────────────────┘
                               ▼
┌────────────────────────────────────────────────────────────────────────┐
│ 控制面 Control Plane（单进程，可水平拆分但 MVP 不拆）                     │
│                                                                        │
│  API Server ── Thread Manager ── Scheduler ── Reconciler(Watchdog)     │
│      │              │                │              │                  │
│  Policy Engine ── Model Gateway ── Tool Registry(MCP) ── Cost Ledger   │
│      │                               │                                 │
│  Approval Gate（人工审批队列）        Eval Harness（离线评测）           │
└──────────────┬───────────────────────────────┬─────────────────────────┘
               │                               │
┌──────────────▼──────────────┐  ┌─────────────▼─────────────────────────┐
│ 持久层 Durable Store        │  │ 事件总线 Event Log                     │
│ SQLite WAL（MVP）            │  │ append-only + SSE 推送                 │
│ threads/steps/events/       │  │ 可重放、可审计、可导出                  │
│ approvals/tool_calls/       │  │ 未来：PG / Kafka（仅集群版）            │
│ usage_ledger/leases         │  │                                       │
│ Artifact Store（文件/对象）  │  │                                       │
└──────────────┬──────────────┘  └─────────────┬─────────────────────────┘
               │                               │
┌──────────────▼───────────────────────────────▼─────────────────────────┐
│ 执行层 Worker Runtime（独立子进程或容器，可随时被回收/重建）              │
│  ReAct 循环 · 上下文构建 · 工具执行 · 沙箱 · 检查点上报 · 预算熔断        │
└──────────────┬──────────────────────────────────────────────────────────┘
               │
┌──────────────▼──────────────┐  ┌───────────────────────────────────────┐
│ 工具与沙箱运行时             │  │ 模型层 Model Gateway                  │
│ 内置工具（git/fs/shell/http）│  │ OpenAI 兼容协议（chat/completions）    │
│ MCP Client（stdio / HTTP）   │  │ Ollama · vLLM · SGLang · OneAPI      │
│ local / docker / (wasm)      │  │ 路由 · fallback · 结构化输出 · 缓存    │
└──────────────────────────────┘  └───────────────────────────────────────┘
```

### 3.2 核心组件职责

| 组件 | 职责 | 边界（不做什么） |
| --- | --- | --- |
| **API Server** | 鉴权、REST/SSE、参数校验、Webhook 标准化 | 不直接执行业务逻辑 |
| **Thread Manager** | 创建/唤醒 Thread，管理生命周期与待办队列 | 不选择工具、不解析模型 |
| **Scheduler** | 按项目配额/优先级/公平性分配 Worker 槽位 | 不做资源级调度（那是容器/K8s 的事） |
| **Reconciler（原 Watchdog）** | 租约超时回收、心跳检测、卡死/死循环检测、失败重试、资源释放 | 不介入业务逻辑、不修改任务内容 |
| **Policy Engine** | 工具权限、路径/域名白名单、审批规则、预算上限 | 不做密钥存储（由 Secret Broker 提供） |
| **Approval Gate** | 高风险操作暂停并等待人工决策 | 不做自动降级（宁可暂停，不可越权） |
| **Model Gateway** | 统一 OpenAI 兼容调用、多后端路由、结构化输出解析、token/费用计量 | 不做 prompt 编排（属于 Worker） |
| **Tool Registry / MCP** | 工具发现、schema 校验、MCP Client 连接池、内置工具 | 不做业务逻辑 |
| **Worker Runtime** | ReAct 循环、上下文构建、执行工具、上报步骤检查点 | 不直接写数据库（仅通过事件 API 上报） |
| **Event Log** | append-only 事件、SSE 推送、重放、审计导出 | 不被业务逻辑就地修改 |
| **Cost Ledger** | 每次调用记账，项目/任务/模型维度聚合 | 不阻断调用（由 Policy 前置拦截） |

### 3.3 核心数据流（时序）

1. 事件源（Webhook / UI / CLI）→ API Server 标准化为 `Event`，写入 Event Log。
2. Thread Manager 查 `threads` 表：无匹配则创建 Thread（状态 `PENDING`），有匹配则追加待处理项。
3. Scheduler 按项目配额取 Thread，校验 Policy（工具/预算/网络），分配 Worker 槽位，状态 `PENDING → RUNNING`。
4. Worker 领取租约（lease + heartbeat），按 `messages` + `summary` 重建上下文，进入 ReAct 循环。
5. 每一步（LLM 调用 / 工具调用）完成即写 `steps` + `events` 检查点；涉及高风险动作时创建 `approvals` 并挂起（`WAITING_APPROVAL`，Worker 退出）。
6. 审批通过/驳回 → 事件唤醒调度器，拉起新 Worker 继续执行。
7. 任务完成/失败/超时 → 写终态事件，释放租约与槽位，产物归档到 Artifact Store。
8. Reconciler 旁路巡检：租约过期 → 抢占并标 `PENDING`（attempt+1，幂等重放）；预算超限 → `SUSPENDED`。

### 3.4 关键架构决策（摘要，ADR 详见 `docs/research/mvp-engineering.md`）

| 决策 | 选择 | 核心理由 | 何时重评 |
| --- | --- | --- | --- |
| 控制面语言 | Python 3.12 + FastAPI | 单人交付效率；Agent 生态在 Python；性能瓶颈在 LLM 延迟而非调度 | 单机并发 > 200 路且 CPU 瓶颈明显时，拆分热路径为 Go/Rust |
| 状态存储 | SQLite WAL（MVP） | 零运维、单文件备份、事务可靠；WAL 支持读写并发 | 多节点部署、> 50 写 TPS 持续时迁 PostgreSQL |
| 事件总线 | 库内 Event Log + SSE | 不需要 Redis；事件本身就是审计资产 | 集群版引入 NATS/Kafka |
| Worker 形态 | 独立子进程（MVP）→ 容器（生产） | 崩溃隔离 + 可 kill；容器提供文件/网络隔离 | 多租户强隔离时上 gVisor/microVM |
| 自研 Durable 内核 | 是（约 1k LOC） | MVP 引 Temporal 运维成本过高；语义只需 80% | 需要跨机长事务/复杂补偿时接 Temporal |
| 多智能体 | MVP 单 Agent，P2 支持子 Agent 委派 | 多 Agent 编排是"玩具陷阱"，先证明单 Agent 稳定 | 单 Agent 成功率 > 80% 后再评估 |
| 前端 | Vue3 + Vite + 轻组件库 | 用户既有经验；MVP 只做可观测页面 | 需要复杂交互时再评估 React 生态 |

### 3.5 与 DeepSeek `dsh-superagent-prototype` 的对齐与差异

**事实（2026-11-05 核验）**：仓库 [`deepseek-ai/dsh-superagent-prototype`](https://github.com/deepseek-ai/dsh-superagent-prototype) 创建于 2026-10-31，TypeScript，MIT，约 1.87 万 star；README 明确声明 **"research prototype for reference only, not an official DeepSeek product"**。它是 DeepSeek Harness（DSH）的一个 bundle：面向单个 GitHub 仓库的主动式 coding agent，监听 GitHub（可选飞书），被允许的人 @ 它即可开工单，在独立 Session 与目录中执行，以 PR/评论回复；Web 面板只展示"需要人处理的事"。设计文档 000~008 覆盖哲学、领域模型、授权、执行、提示词、面板、部署、架构、Cookbook。
补充核验：约 92 个 `.ts`、1.2 万行；依赖 `dsh ^0.2.1-alpha.2` 与 `@deepseek-ai/cordis 4.0.5-alpha.1`，以独立 DSH profile 安装；状态为单个 `orchestrator.sqlite`（目录锁、schema 11）+ Outbox/effect 队列，stored-work-first；**没有沙箱**——worker 以 operator 的 OS 用户直接执行命令，文档自述命令 shim 与目录只是默认值、**"not a security boundary"**。

**为什么值得对齐**：它用一套克制且自洽的领域模型，把"长周期值守、注意力优先、授权与策略版本、崩溃恢复"表达清楚，是目前公开资料中最接近 Lofri 目标的设计；其"单 SQLite + Outbox + stored-work-first"路线与我们的持久化方案同源，相当于提前验证了可行性。而它**没有沙箱、没有多项目隔离、绑定 DSH alpha**——这正是 Lofri 的差异化空间。V1.0 提到"对齐 SuperAgent 思想"方向正确，但当时缺少出处与可核对的细节，本版补齐。

**概念映射**：

| dsh-superagent | Lofri | 说明 |
| --- | --- | --- |
| Source | Source 适配器 | GitHub/Gitea/Webhook/IM 接入；持有读取位点、去重、自身身份 |
| Trigger | Trigger（入站事件） | 不可变、幂等；与内部 `events` 区分：Trigger 是外部输入，Event 是内部审计流 |
| Thread（事件流） | Thread 的事件流 | 同一来源的 Trigger 按时间聚合，作为研判上下文 |
| Eval（Gate + Assessment） | 准入层（MVP 只做规则 Gate） | 先确定性判断"谁可以要求工作"，再让模型研判"这件事是否值得接下" |
| Mandate（授权） | 审批授权 + 策略版本 | 记录批准范围、依据、策略版本；恢复前重新校验 |
| Ticket（工单） | Thread（工作单元） | 命名冲突：本项目沿用 Thread 表示工作单元，对外文档标注映射 |
| Assignment | Worker Run | 一次执行实例（Worker 子进程） |
| Subscription | 事件自动投递（P1） | 后续 PR 评论 / 工单更新自动进入同一 Thread |
| Channel | 回复通道 | GitHub 评论/PR、IM 回复、Web 通知 |
| Attention | WAITING_INPUT / 待审批 | 结构化"等待人决定"，不是自由文本 |

**采纳的八个设计**：

1. **注意力优先**：默认静默；首页先列"待人工决定"，健康状态不占空间；执行报告分 `progress / waiting / ready / blocked / failed / dropped` 六态，而不是长篇叙述。
2. **observe 模式**：自动接活前先"只记录如果是我会做什么"（would-accept），人工复核后再切 `auto`。→ 直接用于 Lofri 的灰度与自举。
3. **Gate + Assessment 两层准入**：规则层（允许名单/范围/强度）做确定性判断，模型层只做研判，避免每条 Webhook 都唤醒 Agent。
4. **Policy version + Mandate 再校验**：策略变更不撤销正在执行的任务，只向相关 Thread 投递变更；恢复/续跑前重新校验授权。
5. **Stored work first（先落库再执行）**：回复、投递、启动 Worker 等外部动作先写 outbox 再执行，失败重试，重启可恢复。
6. **阶段化状态**：把"等人 / 等投递 / 等评审 / 工作中 / 排队 / 空闲"作为一等状态，直接映射 UI 文案与通知策略。
7. **恢复注记**：重启后的新 Worker 先核对工作目录、git 历史与外部真实状态，再决定是否重放外部动作（对应我们的 `unknown` 工具处理）。
8. **每 Thread 一个目录 + 并发槽 + 人类专用槽**：人工消息可占用额外槽位，保证"人不会被机器任务挤占"。

**不采纳 / 差异**：

| 维度 | dsh-superagent | Lofri | 理由 |
| --- | --- | --- | --- |
| 运行形态 | DSH bundle（依赖 DSH 进程与会话） | 独立运行时（Python 单进程 + 子进程） | 离线、单机、无云端依赖 |
| 范围 | 单仓库、单团队 | 多项目隔离、可多仓库 | 产品定位不同 |
| 实现语言 | TypeScript | Python | 单人效率与 Agent 生态 |
| 执行器 | DSH Session | 自研 Worker + 沙箱 | 需要进程级崩溃隔离与资源上限 |
| 安全边界 | 无沙箱（以 operator 的 OS 用户直接执行命令，文档自述"not a security boundary"） | local（开发）/ docker（生产）/ 后续 microVM | 企业内网是核心场景，沙箱是底线 |
| 成熟度 | 研究原型（README 明示） | 目标生产可用 + 离线交付 | 定位不同，需补齐测试/文档/安全验证 |
| 多租户 / K8s | 无 | 明确非目标（v1.0 前） | 判断一致 |

**结论**：借"哲学与领域模型"，不抄"实现与依赖"。保持术语映射以降低用户迁移成本，同时避免与 DSH 生态重复造轮子。

### 3.6 Build vs Borrow：开源复用地图（2026-11-05 新增）

> 原则（见 §2 第 2 条）：功能设计、实现、组件使用都**先对照成熟开源**；自研只保留在四个与护城河相关的模块，其它一律复用或直接砍掉。逐项登记与评审清单见 [docs/reuse-map.md](./docs/reuse-map.md)。

**四条判定规则**

1. **先搜后写**：任何模块先列 ≥2 个开源候选，记录维护状态、许可证、与"本地/离线/单机"约束的匹配度；没有候选才允许自研。
2. **对照基线**：每个自研模块必须写明"对照哪个开源实现、在哪个维度更好"；写不出来 → 改用开源或砍功能。
3. **差异化纪律**：自研只允许集中在 **持久执行、授权与审计、Ticket/Step 语义、上下文裁剪** 四块；其余（模型调用、协议、UI、评测、可观测、沙箱内核）全部复用成熟实现。
4. **借鉴实现思路 ≠ 复制代码**：可以借鉴 dsh-superagent 的领域模型、LangGraph 的 checkpointer/interrupt、DBOS 的幂等、Temporal 的 durable timer，但不复制其代码与运行时形态。

**复用地图（MVP）**

| 模块 | 采用 | 候选 / 借鉴来源 | 说明 |
| --- | --- | --- | --- |
| Web / API | FastAPI + Uvicorn + Pydantic | — | 直接复用 |
| 模型调用 | **openai 官方 SDK + anthropic 官方 SDK** + 自研 thin provider registry（18 厂商 + custom/scripted） | LiteLLM、Cline/Continue 的厂商矩阵、OpenRouter 动态目录 | 不手写 HTTP/SSE/工具块解析；协议差异只在适配层处理；Key 仅父进程持有 |
| MCP | **官方 `mcp` Python SDK**（stdio + Streamable HTTP） | 手写 JSON-RPC（否决） | SDK 负责协议与版本协商；我们只包权限、登记、审计 |
| 工具 schema / 校验 | Pydantic | — | 复用 |
| Agent 循环 | 自研 300~400 行 | LangGraph（checkpointer/interrupt）、OpenAI Agents SDK、dsh-superagent 执行模型 | **不整体引入框架**：其持久化/会话模型与我们的 Ticket/Step/租约冲突，硬缝会变两套状态机；但逐项借鉴其模式（ADR-9） |
| 持久执行内核 | 自研（SQLite 事件日志 + 检查点） | Temporal、Restate、DBOS、dsh-superagent（单 SQLite + Outbox） | 单机零运维 + Step 语义同事务，无现成库可直接满足；接口保留替换 Temporal/DBOS 的余地（ADR-2/5） |
| 沙箱 | 系统级组件：Docker / nsjail / bubblewrap / Windows Job Object | E2B、Daytona、gVisor | 不写沙箱内核，只写适配层与策略（ADR-6） |
| 重试 / 退避 | tenacity | — | 复用 |
| 日志 | structlog（JSON 输出） | — | 复用 |
| CLI | typer | click / argparse | 复用 |
| SSE | sse-starlette（或 Starlette 原生） | — | 不手写事件循环 |
| DB 迁移 | 自研 ~60 行（对照 yoyo/alembic 后） | yoyo-migrations、Alembic | 无 ORM、单库、初始表 < 15 张，集成成本高于自研；v0.5 若表数 > 20 再迁 Alembic |
| 前端 | Vue3 + Vite + **Naive UI**（或 Element Plus）+ vue-query / vueuse | Ant Design Vue | 不手写组件与 CSS 体系 |
| 图表 | ECharts（按需引入） | — | 复用 |
| 可观测 | OTel SDK + **Langfuse**（自托管，P1） | Phoenix、LangSmith | 不写 trace/评测后端 |
| 评测 | **promptfoo** + 自研 cassette 回放 | Inspect、OpenAI evals | 评测执行用开源；任务集与回放自研（与事件存储强耦合） |
| 鉴权 | 本地 Token（MVP）→ 后期 OIDC（Keycloak/Authelia） | — | 不自研 SSO |

**"绝不自研"清单**：模型推理、容器/沙箱内核、协议 SDK（MCP/OpenAI）、UI 组件库、trace/评测后端、密码学。

**"必须自研"清单**：持久执行状态机与检查点、授权/审计/策略、Ticket/Step/Attention 语义、上下文裁剪策略。每项必须有：对照基线（开源项目 + 版本）、"为什么它不够"的一段理由、未来替换路径。

**冒烟判定（防止"设计还不如开源"）**：若某功能开源已有等价物，且 2 周内无法在三大差异化（持久执行 / 权限审计 / 本地离线）上做出可演示优势 → 直接用开源或砍掉。每季度做一次 Build vs Borrow 复盘，把新增自研项与开源最新版本对照，能换就换。

---

## 4. 持久化执行模型（核心章节）

> 本章是 Lofri 与"一次性脚本 + 日志"类产品的本质区别，也是开发计划中 M1 的全部内容。

### 4.1 三个原语

| 原语 | 定义 | 关键属性 |
| --- | --- | --- |
| **Thread（线程）** | 一个长期目标/会话，跨多次事件与重启存活 | 项目归属、状态、预算、租约、优先级 |
| **Step（步骤）** | 一次不可再分的动作：一次 LLM 调用或一次工具调用 | 序号、输入摘要、输出摘要、token 用量、幂等键、检查点 |
| **Event（事件）** | append-only 的事实记录，是状态重建的唯一真相源 | 类型、payload、时间戳、因果父 ID、序列号 |

**真相源原则**：`threads` 表的状态是事件流的**投影**（projection），任何状态都可以由事件重放得到；数据库中的 `status` 字段只是加速查询的物化视图，重启时可校验并修复。

### 4.2 线程状态机

> 以 `docs/research/mvp-engineering.md` §4 为准（含逐条迁移表与守卫条件），此处给设计层视图。

```
                      ┌──────────┐
         创建 ───────▶│ PENDING  │◀──────────────────────┐
                      └──┬───┬───┘                       │ 恢复(attempt<3)
                         │   │ 用户取消                  │ 补预算/重入队
        调度 claim        │   └──────────────▶ CANCELLED  │
                      ┌──▼───────┐                       │
                      │ RUNNING  │───────────────────────┘
                      └──┬─┬─┬─┬─┘
        高风险工具/需输入  │ │ │ └──── 完成 ────▶ COMPLETED
                 ┌───────┘ │ └──── 致命错 ───▶ FAILED
                 ▼         ▼
      WAITING_APPROVAL   SUSPENDED（预算/时长超限，可恢复）
                 │ 审批通过/驳回
                 └──▶ RUNNING（拒绝原因作为工具结果喂回模型）
      WAITING_INPUT ──用户补充──▶ RUNNING
```

| 状态 | 含义 | 允许迁移 | 触发者 |
| --- | --- | --- | --- |
| `PENDING` | 已创建，等待调度 | RUNNING / CANCELLED | Scheduler / 用户 |
| `RUNNING` | Worker 持有有效租约并执行中 | WAITING_APPROVAL / WAITING_INPUT / SUSPENDED / COMPLETED / FAILED / PENDING（恢复） | Worker / Reconciler |
| `WAITING_APPROVAL` | 高风险操作挂起，Worker 已退出 | RUNNING / CANCELLED | 审批人 / 超时策略 |
| `WAITING_INPUT` | 需要用户补充信息，Worker 已退出 | RUNNING / CANCELLED | 用户 |
| `SUSPENDED` | 预算/时长超限冻结，检查点完整保留 | PENDING（补预算后）/ CANCELLED | Policy / 用户 |
| `COMPLETED` / `FAILED` / `CANCELLED` | 终态 | —（只读） | Worker / 用户 |

**不变量**：
- 同一 Thread 任意时刻最多一个活跃 Worker（`leases` 表唯一性 + DB 条件更新保证）；
- **暂停即退出**：`WAITING_APPROVAL / WAITING_INPUT / SUSPENDED` 时 Worker 子进程立即退出，不占内存/进程——"等审批一小时"和"服务重启"走同一套恢复代码；
- 终态不可逆（重跑需创建新 Thread，携带 `parent_thread_id`）；
- 每次状态迁移必须在同一事务内写一条事件（携带单调 `seq`）与幂等键；非法迁移由状态机守卫拒绝并记录 `system.error`。

### 4.3 检查点与断点续跑协议

**落盘内容（三张表各司其职）**：
- `messages`：模型下一步真正要看到的内容（含 assistant 的 tool_calls 结构），恢复时必须逐字还原，**不从事件重放重建**；
- `steps`：步骤级检查点（`step_no`、`phase`、`status`、幂等键、输出摘要、用量）；
- `tool_calls`：工具"意图"与"结果"**两段式写入**——执行前先落 `running`（意图），执行后更新结果；这是崩溃后判断"副作用是否可能已发生"的唯一依据；
- `events`：给人看的审计/UI 时间线（追加写，永不修改）。

**恢复流程（精确步骤，`scheduler/recovery.py`）**：
1. 启动时取进程级单实例锁（`leases['system:server']`，心跳 20s 内视为已有实例 → 退出）；
2. 抢占上一进程遗留的 `thread:<id>` 租约，把它们标记为"需要恢复"；
3. 把 `steps.status='running'` → `interrupted`；把 `tool_calls.status='running'` → `unknown`（并写事件，payload 保留完整参数）；
4. `RUNNING` 的线程：`attempt < 3` → 回到 `PENDING` 并 `attempt+1`；否则 → `FAILED('attempts exhausted')`；`WAITING_* / SUSPENDED` 原状保留（它们本来就没有 Worker）；
5. 新 Worker 从 `threads.summary + messages(未压缩) + last_step_no` 重建上下文，从下一步继续；
6. 若上一步是 `unknown` 的工具调用：注入一条合成工具结果——"该调用结果未知，不要假设成功，先用只读工具核对当前状态"；若该工具是 `at_most_once`（写/提交/推送），**首次重放强制重新审批**，不因上次已授权而放行。

**幂等键分层**：
| 层级 | 键 | 作用 |
| --- | --- | --- |
| 任务提交 | `threads.idempotency_key` | Webhook 重放不产生重复任务 |
| 步骤 | `sha256(thread_id + step_no + attempt)` | 恢复不写重复步骤 |
| 工具副作用 | `sha256(thread_id + tool + 规范化参数)` | `retry_safe` 工具直接回放上次结果；`at_most_once` 工具置 `unknown` 并强制审批 |

**语义声明**：Lofri 提供 **at-least-once 执行 + 工具级幂等/补偿 + 副作用未知时强制人工确认**，不承诺跨外部系统的 exactly-once。这是必须写进用户文档的诚实边界。

### 4.4 并发与冲突

- **线程锁**：租约（lease，TTL 默认 60s，心跳 15s）保证单 Worker；
- **资源锁**：项目级命名锁（如 `repo:<path>:main`），写操作串行化；等待超时 → 挂起为 `WAITING_APPROVAL` 或排队；
- **产物冲突**：写文件前记录版本/哈希，提交前校验；冲突 → 事件 `conflict_detected` → 触发人工介入，不自动覆盖。

### 4.5 存储演进路线

| 阶段 | 方案 | 迁移触发条件 |
| --- | --- | --- |
| MVP | SQLite WAL 单文件 + 文件系统 Artifact Store | — |
| 增长期 | SQLite + 定时快照/VACUUM + 分库（按项目） | 单库 > 5GB 或写入竞争明显 |
| 企业期 | PostgreSQL + 对象存储 + NATS | 多节点/HA/多租户 |

> 关键：所有 DB 访问走 Repository 接口，MVP 不允许业务代码直接写 SQL，确保后期可迁移。

---

## 5. 多任务并行调度与隔离体系

### 5.1 四层身份边界

`租户（Tenant，v1.0 前固定为单租户）→ 项目（Project）→ 线程（Thread）→ 执行实例（Worker）`

- 同 Thread 同时刻仅一个活跃 Worker；
- 同 Project 可并行多 Thread，受项目并发配额限制；
- 不同 Project 默认强隔离：记忆、事件、工具权限、密钥、工作目录互不互通。

### 5.2 三级调度

| 层级 | 机制 | MVP 实现 |
| --- | --- | --- |
| 业务层（Scheduler） | 项目配额、优先级 P0/P1/P2、加权公平 | 单进程内存队列 + DB 状态；先到先服务 + 优先级插队 |
| 资源层（OS/容器） | 单 Worker CPU/内存上限、工作目录隔离 | 子进程资源限制（MVP）；Docker `--cpus/--memory`（生产） |
| 回收层（Reconciler） | 超时回收、失联重建、队列唤醒、预算冻结 | 每 5s 巡检；租约/TTL 双阈值 |

### 5.3 隔离矩阵

| 维度 | MVP（local 后端） | 生产（docker 后端） | 企业（后续） |
| --- | --- | --- | --- |
| 逻辑隔离 | 事件按项目分区 + 行级 project_id 校验 | 同左 | 同左 + RLS |
| 执行隔离 | 独立子进程 + 独立工作目录 | 单任务单容器 | gVisor / microVM |
| 资源隔离 | 进程级 ulimit | 容器 cgroup 限制 | Namespace ResourceQuota |
| 网络隔离 | 默认禁网（白名单域名代理） | 容器网络策略 | 项目级 egress 策略 |
| 工具权限 | 能力位 + 路径/命令白名单 | 同左 + 容器内只读挂载 | 同左 + 动态授权 |
| 密钥隔离 | Secret Broker 按需注入，不落盘不进模型上下文 | 同左 + 短期凭证 | 同左 + KMS/Vault |

### 5.4 配额、抢占与冻结

- 项目级：`max_concurrent_threads`、`daily_token_budget`、`max_task_duration`；
- 抢占（P1，MVP 不做）：P0 任务可抢占 P2 任务的槽位（P2 转 `SUSPENDED`，稍后续跑），**不抢占正在写外部资源的任务**；
- 冻结：超预算/连续失败/人工暂停 → `SUSPENDED`，保留全部检查点，可恢复。

---

## 6. Agent 运行时

### 6.1 执行循环

采用 **ReAct + 显式计划**混合模式（MVP 不引入复杂 planner）：

```
load_context(thread_id)                     # messages + summary + 项目配置 + AGENTS.md（不从事件重放）
loop (max_steps, budget):
    decision = model.chat(messages, tools)  # 结构化输出：thought / tool_call / final
    if decision.tool_call:
        policy.check(tool, args)            # 权限/白名单/预算
        if requires_approval: gate.pause()  # 挂起等待（Worker 退出）
        result = sandbox.execute(tool, args)
        checkpoint(step)                    # 落盘后继续
    else:
        finalize(decision.result)
```

**约束**：
- 每步必须落检查点；LLM 输出必须通过 JSON Schema 校验，失败走"修复 prompt"重试（最多 2 次）；
- 死循环检测：连续 N 步（默认 8）工具+参数指纹重复 → 注入警告 → 仍重复则失败；
- 预算：Step 级 token 上限 + Thread 级总预算 + Project 级日预算，超限 `SUSPENDED`；
- 上下文：工具输出超阈值时落 artifact，只在上下文保留摘要引用。

### 6.2 上下文工程

| 层 | 内容 | MVP 策略 |
| --- | --- | --- |
| 系统层 | 角色、约束、输出格式、安全规则 | 代码内模板 + 项目级 `AGENTS.md` 追加 |
| 任务层 | Thread 目标、验收标准、项目上下文 | 创建时固化，重放时重建 |
| 历史层 | 事件摘要（非全量消息） | 滑动窗口 + 超长时摘要压缩（LLM 生成） |
| 记忆层 | 项目约定、历史经验、失败教训 | P1：项目级 markdown 记忆；P2：向量检索（sqlite-vec） |
| 工具层 | 工具 schema 与使用约束 | 动态裁剪：只注入当前项目授权的工具 |

> 明确取舍：**MVP 不做 RAG/向量库**。理由是检索会掩盖"上下文管理"这个真问题，且本地 embedding 增加部署复杂度。先用"项目记忆文件 + 摘要压缩"验证需求。

### 6.3 工具系统

**内置工具（MVP 七个，恰好够跑研发场景）**：

| 工具 | 能力 | 默认权限 |
| --- | --- | --- |
| `fs_read` / `fs_list` | 读取/列出项目目录内文件 | 允许（路径 jail） |
| `fs_write` | 写/改文件 | 允许（路径 jail；可配置为需审批） |
| `shell_exec` | 在工作目录执行命令 | **需审批**；危险命令 deny-list 直接拒绝；超时/输出截断 |
| `git` | status/diff/log/commit/push | status/diff/log 允许；commit/push 需审批 |
| `review_submit` | 提交结构化 PR 评审（verdict/comments/test_suggestions） | 允许；只写 review.json/review.md artifact |
| `http` | 发起 HTTP 请求 | 默认禁止（P1，域名白名单） |

### 6.4 沙箱分层与信任等级

**决策**：不把 Docker 作为唯一/默认沙箱，也不把 OS 沙箱冒充安全边界；用"信任等级 → 后端"的显式映射，配置不可用时 fail-closed。

| 后端 | 隔离能力 | 默认场景 |
| --- | --- | --- |
| `local` | 无（普通子进程） | 本机开发、可信仓库；结果带 warning |
| `os` | Linux bwrap / macOS Seatbelt；只读系统目录、workspace 可写、默认禁网 | 内网服务器、可信代码 |
| `docker` | 加固容器：禁网、只读根、非 root、cap-drop、资源限额 | 不可信代码、CI |

**信任等级**（项目 `policy_json`）：

| trust_level | auto 后端 | 约束 |
| --- | --- | --- |
| `dev` | `local` | 仅本机开发；显式 `local` 允许 |
| `trusted` | `os`（不可用则 `docker`） | 禁止 `local` |
| `untrusted` | `docker` | 仅允许 Docker；不可用则拒绝执行 |

**约束**：
- 显式配置后端不可用 → 抛错，不静默降级；
- 每次工具执行记录 `sandbox` 到结果与 `tool_call.result` 事件；
- Windows 没有 bwrap 等价物：`os` 不可用，需要真实隔离时用 Docker Desktop/WSL2；
- microVM（Firecracker/Kata）与 gVisor 留到多租户/敌对代码阶段，不在 MVP 自研。

详见 [docs/sandbox.md](./docs/sandbox.md)。

**MCP 支持（双向，MVP 只做 Client）**：
- **Client**：连接外部 MCP Server（stdio / Streamable HTTP），工具以 `mcp:<server>:<tool>` 命名进入注册表，权限与审计规则一视同仁；
- **Server**：把 Lofri 的 Thread 管理、审批、产物读取能力以 MCP 暴露，让外部 Agent/IDE 能"调度"Lofri，这是生态位布局。

**协议版本是硬约束（2026-11 现状）**：现行 MCP 规范为 **2026-07-28**，已无状态化——移除 `initialize` 握手、协议级 session、`Mcp-Session-Id`、`Last-Event-ID` 续传；每个请求在 `_meta` 携带 `protocolVersion`，新增 `server/discover` 强制 RPC、`subscriptions/listen` 与 MRTR（`input_required`）模式。`[已核验]` 若按 2025 年"有状态长连接"模型实现，会直接返工。
**MVP 策略**：Client 同时支持 **2026-07-28（优先，`server/discover` 探测）** 与 **2025-11-25 及更早（回退 `initialize` 握手）**；传输 stdio（换行分隔 JSON，首选）+ Streamable HTTP；内网鉴权用 PAT/mTLS，OAuth 2.1 后置；MCP Server 模式（把 Lofri 暴露给外部 Agent/IDE）列为 v1.0 后生态布局，不进 MVP。

**错误语义**：工具结果统一为 `{ok, data, error_code, retryable, hint}`；可重试错误（网络、限流）自动退避，不可重试错误交回模型决策；工具崩溃不能拖垮 Worker。

### 6.4 多智能体策略

- **MVP**：单 Agent。理由：多 Agent 协作在弱模型上显著提升失败率与调试成本，而 MVP 的价值在可靠性。
- **P2**：`subagent` 委派原语（父 Thread 派生只读子 Thread，结果作为工具返回），用于"并行调研/多文件分析"。
- **明确拒绝**：角色扮演式多 Agent 圆桌、自动 Agent 社会模拟——不可调试、不可审计，与产品调性冲突。

### 6.5 模型网关

- **厂商/模型入口**：内置 19 个厂商（OpenAI、Anthropic、DeepSeek、Gemini、Groq、Mistral、xAI、Moonshot、Qwen、GLM、SiliconFlow、OpenRouter、OpenCode Go、Together、Fireworks、Ollama、vLLM、LM Studio、Azure OpenAI）+ `custom`（任意 OpenAI 兼容端点）+ `scripted`（离线演示）；协议族为 OpenAI 兼容 / Anthropic 原生 / Azure。
- 选择顺序：命令行参数 > 环境变量 > `~/.lofri/llm.json`（`lofri llm use`）> 厂商默认；Key 支持厂商标准环境变量或 `LOFRI_LLM_API_KEY`，**只在父进程**。
- 模型目录：内置 seed + `lofri llm models --refresh` 从厂商 `/models` 拉取实时列表并缓存（24h）；模型 id 可任意覆盖，注册表不是白名单。详见 [docs/llm-providers.md](./docs/llm-providers.md)。
- 统一 `POST /v1/chat/completions` 语义，兼容 OpenAI 工具调用格式；对本地模型做能力探测与适配（是否支持 tools / JSON mode / 流式工具调用）；
- 路由策略：按项目/任务类型指定模型；失败 fallback（主模型 5xx/超时 → 备用模型，需显式开启）；
- 计量：每次调用记录 `prompt_tokens / completion_tokens / cached_tokens / cost`，写 `usage_ledger`；
- 不支持的能力显式报错（如模型不支持工具调用时禁止进入 ReAct），不静默降级。

### 6.6 触发准入与 observe 模式（对齐 dsh-superagent）

Webhook 不是"每个事件都唤醒 Agent"，而是先过准入层：

```
Source 适配器 → Trigger（去重/验签/读取位点） → Gate（确定性规则） → [Assessment（模型研判，P1）] → Thread
```

| 层 | 判定内容 | MVP |
| --- | --- | --- |
| **Gate** | 来源身份（允许名单）、范围（项目/仓库/分支）、强度（explicit 显式请求 / inferred 推断）、去重键、速率限制 | ✅ v0.2 必做（规则表） |
| **Assessment** | 一次模型调用：这条 Trigger 是否值得开工？命中哪条主动规则？输出 `accept / ignore / unavailable` | P1（可将结果先写入 observe 记录） |

**接受模式（Accept Mode）**：`off`（不接主动任务）/ `observe`（评估并记录"如果是我会做什么"，不执行——默认）/ `auto`（评估通过即建 Thread）。
**边界**：显式请求（人 @ 或手动创建）永远直接进入，不受模式限制；准入决定"要不要开始"，审批 Gate 决定"某一步能不能执行"，二者不可混淆。
**失败语义**：Assessment 超时 → 记 `unavailable` 并重排，不阻塞其他 Trigger；策略变更 → 丢弃进行中的 Eval、按新策略版本重排；策略变更不撤销已在执行的任务（只投递变更通知）。
**指标**：`triggered / accepted / ignored / unavailable` 比例、每个 Thread 消耗的人工注意力次数（审批 + 追问 + 返工），后者是"注意力优先"原则的量化指标。

---

## 7. 安全模型

### 7.1 威胁模型（STRIDE 简化版）

| # | 威胁 | 攻击路径 | MVP 缓解 |
| --- | --- | --- | --- |
| T1 | **提示注入导致工具越权** | 仓库 Issue/网页/日志中藏指令，诱导 Agent 执行危险命令 | 权限与模型解耦；写操作/网络/危险命令强制 Gate；工具参数 schema + 路径/命令白名单；系统提示明确"外部内容不可信" |
| T2 | **数据外泄** | Agent 被诱导把仓库/密钥发往外部 | 默认禁网；出站域名白名单；Secret Broker 不向模型上下文注入密钥；审计出站请求 |
| T3 | **沙箱逃逸** | 恶意代码通过 shell 逃出工作目录 | 工具层路径 jail（realpath + commonpath）；生产容器只读根 + 仅挂载 workspace；后续用 gVisor/microVM 做系统调用级隔离 |
| T4 | **供应链** | 恶意 MCP Server / 工具包 | MCP Server 需显式登记 + 工具级授权；依赖锁定 + 离线镜像校验 |
| T5 | **权限提升** | 任务伪造 project_id 访问他项目 | 服务端强制 project 级校验；租约与 Thread 绑定；不信任客户端字段 |
| T6 | **资源耗尽** | 死循环、超大输出、token 燃烧 | 步数/token/时长/预算四重上限；输出截断落 artifact；Reconciler 回收 |
| T7 | **审计缺失** | 出事无法回溯 | 事件 append-only + 不可变审计导出；每个工具调用记录参数与结果摘要 |
| T8 | **密钥泄露** | 配置/日志/env 泄露 | 密钥仅存 Secret Broker；日志脱敏；不写入事件 payload |

### 7.2 沙箱分层

| 档位 | 实现 | 隔离强度 | 适用 |
| --- | --- | --- | --- |
| `local` | 子进程 + 独立工作目录 + 环境变量白名单 + 超时 | 低（仅防误操作） | 个人开发、可信任务 |
| `docker` | 单任务单容器，只读根 + 挂载工作目录 + 网络策略 + cgroup | 中 | 生产默认推荐 |
| `microvm`（P2） | Firecracker/Cloud Hypervisor | 高 | 多租户/不可信代码 |
| `wasm`（P2） | Wasmtime + WASI（无网络/受限 FS） | 高（能力受限） | 纯计算类工具 |

> **默认档决策（2026-11-05）**：v0.2 默认 `local` 沙箱（Windows 可原生跑，开发/内测顺滑），`docker` 作为可选后端；但必须诚实标注 **`local` 不是安全边界**——处理不可信代码或对外生产部署时，应在项目策略中强制 `docker`（或更强隔离）。

### 7.3 权限模型

- **能力位（Capability）**：`fs.read / fs.write / shell.exec / net.http / git.push / mcp.call`，按项目授权；
- **范围约束**：路径白名单（glob）、命令白名单（前缀匹配 + 危险命令黑名单）、域名白名单；
- **审批 Gate 规则**（默认可配置）：
  - `fs_write` 到白名单外 → 审批；
  - `shell` 任何命令 → 审批（MVP），或白名单内命令免审；
  - `git push` / `http` 出站 → 审批；
  - 单任务累计费用超阈值 → 审批继续或终止；
- **审批体验**：UI 展示"要做什么/为什么/影响范围/命令原文"，支持一次批准、本任务批准、永久批准（写入项目策略），全部留痕。

### 7.4 安全基线（安装即生效）

1. 默认 `local` 沙箱（非安全边界）+ 网络工具默认关闭 + 工具白名单仅保留 `fs.read`；
2. 默认开启审计与事件保留（默认 90 天，可配置）；
3. 默认项目配额（并发 2、日预算、单任务 30 分钟）；
4. 默认禁止 `git push`、`http`、包管理器安装（需显式开启）；
5. 启动自检：数据目录权限、密钥是否被写入日志、SQLite 文件权限、模型端点连通性。

---

## 8. 可观测性与评测

### 8.1 Trace 模型

```
Trace(thread_id)
 ├─ Span: step#1 (llm)   → model, tokens, cost, latency, finish_reason
 ├─ Span: step#2 (tool)  → tool, args_digest, ok, duration, output_ref
 ├─ Span: approval#1     → decision, reviewer, latency
 └─ Span: step#3 (llm)   → ...
```

- 导出：OTel（GenAI 语义约定草案，跟进标准化演进）+ 内置 JSONL；可对接 Langfuse/Phoenix（P1）。
- **重放**：用录制的 LLM 响应（cassette）+ 同一份 `messages` 历史重放决策链（事件流用于 UI 与审计，不保证逐字重建模型上下文）；用于回归测试与事故复盘。

### 8.2 指标

| 类别 | 指标 |
| --- | --- |
| 可靠性 | 任务成功率、失败原因分布、断点续跑成功率（kill -9 测试）、平均修复时间 MTTR |
| 效率 | 每任务步数、每步耗时、端到端时长、人工干预率（审批次数/任务） |
| 成本 | 每任务 token、每任务费用、项目日费用、缓存命中率 |
| 质量 | 工具调用错误率、JSON 解析失败率、死循环触发次数、PR 采纳率（研发场景） |
| 自举 | Dogfood PR 占比、Agent 完成的任务数、人工返工率 |

### 8.3 Eval 体系（MVP 轻量版）

- **伪造 LLM 录制回放**：把真实任务录成 fixture，CI 中离线回放，杜绝"改一处坏一片"；
- **黄金任务集**：10 个真实研发任务（读文件/改代码/跑测试/开 PR），每次发版前跑 pass@1 与成本；
- **回归门禁**：成功率下降 > 5% 或成本上升 > 20% 阻止发版；
- **人工评分**：每周抽样 10 个任务打分（正确性/安全性/可读性），形成质量曲线。

---

## 9. 数据模型与 API（摘要）

> 完整 DDL / 接口契约 / 状态机细节见 `docs/research/mvp-engineering.md`，此处只给设计意图。

### 9.1 核心实体

| 实体 | 说明 | 关键字段 |
| --- | --- | --- |
| `projects` | 项目（隔离与配额单元） | id、name、workdir、quota、policy_json、created_at |
| `threads` | 任务线程 | id、project_id、goal、status、priority、budget、lease_owner、lease_expires |
| `steps` | 执行步骤（检查点） | id、thread_id、step_no、kind、status、input_digest、output_ref、idempotency_key、usage |
| `events` | 事件日志（真相源） | id、thread_id、seq、type、payload、created_at |
| `approvals` | 审批记录 | id、thread_id、step_id、risk、action、decision、reviewer、decided_at |
| `tool_calls` | 工具调用明细（审计） | id、thread_id、step_id、tool、args_digest、result_digest、ok、duration |
| `artifacts` | 大产物（日志/文件/补丁） | id、thread_id、kind、path、size、sha256 |
| `model_configs` | 模型端点配置 | id、name、base_url、model、capabilities、api_key_ref |
| `usage_ledger` | 成本账本 | id、thread_id、step_id、model、tokens、cost、created_at |
| `leases` | 租约（含 `system:server` 单实例锁） | resource、owner_epoch、expires_at、heartbeat_at |
| `sources` | 事件源配置（v0.2 增量） | id、project_id、kind、config_json、cursor、enabled |
| `triggers` | 入站事件（v0.2 增量） | id、source_id、external_id、dedupe_key、payload、disposition |
| `mandates` | 授权凭证（v0.2 增量） | id、thread_id、approval_id、policy_version、scope_json、strength |

> `sources / triggers / mandates` 用于对齐 §3.5 的触发准入；MVP 可先用「Webhook + 项目策略 + approvals + `policy_version` 字段」近似实现，v0.2 再补齐独立表。

### 9.2 API 契约（MVP，前缀 `/api/v1`）

| Method | Path | 说明 |
| --- | --- | --- |
| POST | `/projects` | 创建项目（workspace、policy、max_parallel） |
| GET / PATCH | `/projects`、`/projects/{id}` | 列表/详情/修改策略（写审计事件） |
| POST | `/projects/{id}/threads` | 创建任务（title/input/model/budget），支持 `Idempotency-Key` |
| GET | `/threads?project_id=&status=&cursor=` | 任务列表（游标分页） |
| GET | `/threads/{id}` | 详情（状态、用量/预算、attempt、pending 审批数） |
| GET | `/threads/{id}/steps` · `/events` · `/messages` | 步骤 / 事件 / 模型可见消息 |
| GET | `/threads/{id}/stream` | **SSE 实时事件**（`Last-Event-ID` 断线重连） |
| POST | `/threads/{id}/cancel` · `/resume` · `/messages` | 取消 / 补预算续跑 / 人工插话 |
| GET | `/approvals?status=pending` | 待审批列表（含完整命令与风险等级） |
| POST | `/approvals/{id}/decision` | 审批（approve/reject + `remember=once\|thread`） |
| GET/POST/PATCH/DELETE | `/model-configs`、`/model-configs/{id}` | 模型配置 CRUD（api_key 只写不读） |
| POST | `/model-configs/{id}/test` | 连通 / 工具调用 / 流式三项探测 |
| GET | `/artifacts/{id}?download=1` | 产物下载（realpath 必须在 workspace 内） |
| GET | `/dashboard` | 仪表盘聚合指标 |
| GET | `/healthz`、`/system/info` | 健康检查与系统自检 |
| POST | `/events/ingest` | Webhook 入口（HMAC 验签 + 幂等键，P1） |
| POST | `/internal/llm/{run_id}/chat/completions` | 内部：仅 127.0.0.1 + 一次性 token；Worker 的模型代理与记账 |

**错误结构**：`{"error":{"code":"...","message":"...","detail":{...}}}`，`code` 稳定可枚举；分页统一 `{"items":[...],"next_cursor":"..."}`。
**SSE 事件信封**：`{id, seq, thread_id, type, actor, step_id, payload, schema_v, ts}`，支持 `Last-Event-ID` 断线重连补发。

### 9.3 事件类型（核心集合）

`thread.created / thread.status_changed / thread.completed / thread.failed / thread.suspended / thread.cancelled / scheduler.queued / scheduler.claimed / scheduler.recovered / worker.started / worker.exited / worker.heartbeat_lost / step.started / step.finished / step.interrupted / llm.request / llm.usage / llm.fallback / llm.error / assistant.delta / message.appended / tool_call.proposed / tool_call.awaiting_approval / tool_call.granted / tool_call.denied / tool_call.result / tool_call.unknown / approval.requested / approval.decided / approval.expired / context.compacted / budget.warning / budget.exhausted / artifact.created / user.message / user.cancel / trigger.received / trigger.ignored / trigger.admitted / eval.decided / source.error / system.error`

---

## 10. 产品功能与 UI

### 10.1 功能优先级（MoSCoW，MVP 即 Must）

| 优先级 | 功能 | 说明 |
| --- | --- | --- |
| **Must** | 持久执行内核、任务列表/详情、审批 Gate、模型配置、项目与配额、CLI、Webhook（GitLab/Gitea） | 缺一不可跑研发切片 |
| **Should** | 极简仪表盘、任务重试/克隆、产物查看与下载、SSE 实时、费用展示 | 体验与可运营 |
| **Could** | 审计导出、任务模板、定时触发、多模型对比 | 增强 |
| **Won't（本期）** | 多租户、SSO、可视化编排、Agent 市场、K8s | 明确不做 |

### 10.2 页面与交互

> MVP 页面收敛为四页（仪表盘 / 任务列表 / 任务详情 / 模型配置），其余为 P1。审批在任务列表与详情内以"待你处理"卡片出现，不单独设页。

1. **仪表盘**：最上方"待你处理"（待审批 / 待补充信息 / 失败需关注），**无待办时整块收起**；下方五个指标卡（运行/排队/今日完成/失败率/今日成本）+ 最近任务 + 系统自检（离线状态、模型连通、磁盘/权限）。
2. **任务中心**：筛选（项目/状态/时间/来源）、批量取消、新建任务（选项目 + 目标 + 预算）；顶部"观察模式"提示（observe 下 Agent 只记录不执行）。
3. **任务详情（核心）**：时间线式步骤列表（默认折叠模型思考，展开看工具参数/结果/耗时/token）；右侧固定"审批卡片"与"回答卡片"（结构化提问）；顶部阶段化状态（工作中 / 等待审批 / 等待补充 / 排队 / 空闲 / 已完成）；关联事件流与产物。
4. **模型配置**：端点、模型名、能力探测、连通性测试、默认路由。
5. **项目设置（P1）**：工作目录、配额、工具权限、网络白名单、模型绑定、`AGENTS.md`、接受模式（off/observe/auto，默认 observe）。
6. **审批中心（P1）**：待办列表、风险等级、命令原文、一键通过/驳回；MVP 内嵌于列表与详情。
7. **系统设置（P1）**：数据目录、保留策略、审计导出、备份。

**交互原则**：注意力优先（只呈现需要人决定的事，健康状态不占空间）；状态优先（任何页面先答"现在怎么样"）；错误全量可见（失败必须展示完整链路与原始错误，不做"友好化"隐藏）；危险操作双确认；深色/浅色主题；中文优先（内网用户）。

### 10.3 UI 不做的事

- 不做聊天式主界面（Agent 是任务不是对话）；
- 不做拖拽画布；
- 不做复杂图表库（首版用轻量图表）；
- 不做移动端适配（P2）。

---

## 11. 技术栈与部署

### 11.1 选型表

| 层 | MVP 选择 | 复用 / 来源 | 演进选项 |
| --- | --- | --- | --- |
| 语言 | Python 3.12+ | — | 热路径 Go/Rust 插件 |
| Web | FastAPI + Uvicorn + Pydantic | 复用 | — |
| 模型调用 | **openai 官方 SDK + anthropic 官方 SDK + 自研 thin provider registry** | 复用 + 薄自研 | 多协议适配器 / 路由 fallback |
| MCP | **官方 `mcp` Python SDK**（stdio + Streamable HTTP）+ 权限/审计包装 | 复用 | MCP Server 模式（v1.0 后） |
| 工具与重试 | Pydantic schema + tenacity | 复用 | — |
| 存储 | SQLite（WAL）+ 自研 Repository / 迁移 | 自研（内核） | PostgreSQL |
| 调度 | 单进程 asyncio + DB 队列 + 租约 | 自研（内核） | NATS/Kafka |
| 执行 | 子进程 + Docker / nsjail 适配层 + Windows Job Object | 复用系统组件 | gVisor/microVM/WASM |
| CLI | typer | 复用 | — |
| 日志 | structlog（JSON） | 复用 | — |
| SSE | sse-starlette | 复用 | — |
| 前端 | Vue3 + Vite + **Naive UI** + ECharts | 复用 | — |
| 可观测 | OTel SDK + Langfuse（P1） | 复用 | Phoenix/LangSmith |
| 评测 | promptfoo + 自研 cassette 回放 | 复用手执行 + 自研数据层 | 混沌测试 |
| 测试 | pytest + pytest-asyncio + respx + 自研 cassette 回放 | 复用 | 混沌测试 |
| 打包 | uv / pipx / 单镜像 / docker compose | 复用 | Helm |

### 11.2 部署形态

- **个人/单机**：`pip install` 或 Docker Compose（`api` + 可选 `ollama`），一条命令启动，浏览器访问 `localhost:8420`。
- **内网服务器**：镜像离线导入 + 模型服务（vLLM/Ollama）+ 反向代理（Nginx，自签证书）。
- **企业集群（v1.0 后）**：API 无状态化 + PG + NATS + K8s Job 执行器 + Helm Chart。

### 11.3 资源占用目标（MVP）

| 项 | 目标 |
| --- | --- |
| 空载内存 | < 200 MB（不含模型） |
| 单 Worker 内存 | < 300 MB（不含模型调用） |
| 冷启动 | < 3 s |
| 单机并发 | ≥ 8 个活跃 Thread（瓶颈在模型吞吐） |
| 数据目录 | 单文件 SQLite + artifacts，可整目录备份 |

### 11.4 离线交付清单

镜像/依赖 wheel 包、前端静态资源、模型权重（可选打包）、Ollama/vLLM 安装脚本、离线文档（HTML）、许可证清单、自检脚本、升级/回滚脚本。

---

## 12. 开源策略与商业模式

### 12.1 许可证

- **核心引擎**：Apache-2.0（含调度、执行、工具、UI），企业友好、无传染，允许商用与二次开发；
- **暂不引入 BUSL**：V1.0 的"高级功能 BUSL-1.1"在 v1.0 前撤回。早期混合许可会显著降低社区信任与采用意愿，且当前也没有需要保护的企业功能；
- **未来（有企业客户后）**：可评估 Open-Core 边界（SSO/RBAC/HA/合规审计导出），并承诺"核心能力永不阉割"。

### 12.2 社区与贡献

- 贡献入口：`AGENTS.md` + `CONTRIBUTING.md` + good-first-issue；提供本地一键开发环境；
- 发布节奏：每两周一个 minor，语义化版本；破坏性变更提前一个版本公告；
- 信任机制：安全政策（SECURITY.md）、行为准则、公开 roadmap、发布物签名与 SBOM；
- 自举宣传：公开"用 Lofri 开发 Lofri"的周报（Dogfooding 日志），这本身就是最好的产品演示。

### 12.3 商业模式（后置，不阻塞 MVP）

1. 企业版（私有化支持、SSO/RBAC、审计合规包、HA 部署）；
2. 商业支持与实施服务（内网部署、场景定制）；
3. 托管版（合规允许的客户，后期）；
4. 生态：MCP 工具认证/市场（长期）。

### 12.4 发布里程碑

| 版本 | 目标 | 对外动作 |
| --- | --- | --- |
| v0.1 | 内核可跑（CLI） | 内部 self-host |
| v0.2 | MVP 可用（Web 四页 + 审批 + Webhook/Gate + docker 沙箱） | 邀请 3~5 个内测团队 |
| v0.3 | 自举可用 + 生产加固（审计导出、备份恢复、离线包） | 公开 Dogfooding 日志 |
| v1.0 | 首个正式开源版 | GitHub 发布 + 5 分钟快速开始 + 场景模板 |

---

## 13. 路线图（摘要）

| 版本 | 周期（全职） | 核心能力 | 验收（可演示） |
| --- | --- | --- | --- |
| v0.1 | 第 1~4 周 | 持久执行内核、ReAct、4 个工具、local 沙箱、CLI 审批、成本账本 | `kill -9` 后续跑完成；真实任务端到端 |
| v0.2 | 第 4~6.5 周 | Web 四页 + SSE、docker 沙箱（可选）、MCP Client、Source/Webhook + Gate 准入（observe 模式） | 真实 PR 预评审端到端（≥3 条评论被采纳） |
| v0.3 | 第 6.5~8 周 | **Issue→PR 场景**、黄金任务评测集、审计导出、离线安装包、Doctor | Lofri 处理自己仓库 3 个真实 Issue |
| v1.0 | 第 8~10 周 | 安全验证、文档、发布流程、（可选）Helm Chart | 断网环境 30 分钟装好并跑通示例 |

> 任务级分解、依赖关系、工时与风险应对见 **[development_plan.md](./development_plan.md)**。

---

## 14. 风险登记册

| # | 风险 | 概率 | 影响 | 应对 |
| --- | --- | --- | --- | --- |
| R1 | 范围蔓延导致 MVP 无限延期 | 高 | 高 | 非目标清单 + 每周演示物 + MoSCoW 冻结 |
| R2 | 单人开发精力耗尽 | 中 | 高 | 每周一个可演示垂直切片；不做"看不见进展"的基础设施 |
| R3 | 本地模型工具调用不可靠 | 高 | 中 | 结构化输出校验 + 修复重试；优先支持已验证模型；文档给推荐组合 |
| R4 | 提示注入导致安全事故 | 中 | 高 | 权限与模型解耦、默认禁网、Gate、审计；安全默认配置 |
| R5 | 与 Dify/Temporal 等正面竞争 | 中 | 中 | 差异化押注持久执行 + 治理；不拼功能数量 |
| R6 | 持久执行内核自研出 bug | 中 | 高 | 先写故障注入测试（kill/断电/并发）；租约与幂等设计评审 |
| R7 | 品牌/商标可用性 | 低 | 中 | 发布前完成检索；备选名预案 |
| R8 | 开源后社区冷启动 | 高 | 中 | Dogfooding 日志 + 场景模板 + 5 分钟快速开始 |
| R9 | 合规/数据驻留要求 | 低 | 中 | 全离线交付、审计导出、数据目录可迁移 |
| R10 | 模型成本超预期 | 中 | 中 | 预算硬上限、缓存、模型分级路由、成本看板 |
| R11 | 参考实现（DSH / dsh-superagent）快速演进，术语与预期漂移 | 中 | 低 | 保持概念映射表、不依赖 DSH 运行时；每季度复核一次上游设计 |
| R12 | **重复造轮子：自研模块不如成熟开源** | 中 | 中 | 执行 §3.6 复用地图与"对照基线"规则；每季度 Build vs Borrow 复盘；自研仅限四个模块 |
| R13 | 过度复用导致依赖膨胀 / 许可风险 / 升级失控 | 中 | 中 | 依赖白名单 + 许可证审查 + 版本锁定 + 每层保留可替换接口；优先宽松许可（MIT/Apache-2.0） |

---

## 15. 成功指标（MVP）

| 维度 | 指标 | 目标值（MVP 发布后 30 天） |
| --- | --- | --- |
| 激活 | 从安装到第一个成功任务的时间 | < 15 分钟 |
| 可靠性 | 任务成功率（研发切片） | ≥ 70%（首版），持续提升 |
| 可靠性 | kill -9 后续跑成功率 | 100%（测试覆盖） |
| 治理 | 高风险操作 100% 经过 Gate 或白名单 | 100% |
| 成本 | 单任务平均成本可见率 | 100% |
| 自举 | 用 Lofri 完成的真实研发任务 | ≥ 3 个/周 |
| 采用 | 内测团队数 / 周活跃任务数 | 3~5 团队 / 50+ 任务 |
| 质量 | PR 被人工采纳比例 | ≥ 50% |

---

## 16. 附录

### 16.1 术语表

- **Durable Execution**：把长任务拆成可检查点的步骤，崩溃后可从中断处恢复的执行模型。
- **Event Sourcing**：以追加事件为真相源，状态由事件重放得到。
- **Lease / Heartbeat**：租约与心跳，用于判定 Worker 是否存活，避免双写。
- **Admission Gate（触发准入门）**：决定一条 Trigger 是否值得开工的确定性规则层（§6.6）。
- **Approval Gate（审批门）**：高风险工具执行前的人工确认点（§7.3）。
- **MCP**：Model Context Protocol，工具/上下文接入协议。
- **A2A**：Agent-to-Agent 互操作协议方向。
- **Dogfooding（自举）**：用产品自身开发产品，失败模式反哺路线图。

### 16.2 配套文档

| 文档 | 内容 |
| --- | --- |
| [development_plan.md](./development_plan.md) | 开发计划：里程碑、任务分解、工期、质量门禁、自举迭代机制 |
| [docs/research/2026-landscape.md](./docs/research/2026-landscape.md) | 技术趋势、协议生态、竞品、事实核查（带来源） |
| [docs/research/mvp-engineering.md](./docs/research/mvp-engineering.md) | MVP 工程细化：DDL、状态机、API、沙箱、ADR |
| [docs/reuse-map.md](./docs/reuse-map.md) | 开源复用地图：已锁定依赖、自研模块对照基线、候选评估留档、G6 评审清单 |
| [docs/llm-providers.md](./docs/llm-providers.md) | LLM 厂商矩阵、协议族、选择顺序、模型发现与新增厂商步骤 |
| [docs/archive/design_proposal_v1.0.md](./docs/archive/design_proposal_v1.0.md) | V1.0 历史版本 |
| `.ref/dsh-superagent/`（本地只读参考） | DeepSeek `dsh-superagent-prototype` 源码与 000~008 设计文档，已 clone 供对照（不入库、不修改）；哲学与领域模型见 §3.5 |

### 16.3 待决问题（Open Questions）

1. ~~品牌名最终确认~~ **已定（2026-11-05）：Lofri / 洛栖**；商标（CNIPA/USPTO）与域名注册仍待补做，发布前必须完成；
2. ~~首发场景是"GitLab Issue→PR"还是"PR 预评审"~~ **已定（2026-11-05）：v0.2 首个演示用 PR 预评审**（轻、当天可验证），Issue→PR 作为 v0.3 自举主场景；
3. ~~是否在 v0.2 就提供 Windows 原生运行（default `local` 沙箱），还是要求 Docker~~ **已定（2026-11-05）：v0.2 默认 `local` 沙箱，Windows 可原生跑；Docker 为可选后端，不可信代码必须切换**；
4. 内测团队的获取方式（社区/朋友圈/公司内部）；
5. 长期是否维护自有 Web 框架（Vue3）与 MCP Server 生态的投入比例；
6. 是否在 v1.0 后提供 DSH 集成（把 Lofri 作为 DSH 的 Source/Executor 适配器，或反向把 DSH 作为 Worker 后端）——这是与 DeepSeek 生态互补的潜在增长点，但不进 MVP。

---

*本文档以"可交付、可验证、可迭代"为准绳。所有无法在一个迭代周期内验证的宏大叙事，都已降级为路线图或非目标。*
