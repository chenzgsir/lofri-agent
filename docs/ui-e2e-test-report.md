# Lofri Web UI 用户视角端到端测试报告

日期：2026-12-03
环境：独立 `LOFRI_HOME=.ui-e2e-home`（schema v14，SQLite），模型 `opencode-go / step-5`（DSH 只读凭据桥），服务 `http://127.0.0.1:8420`，Vue3 + Naive UI 前端。
截图：`docs/screenshots/ui-e2e-01..08-*.png`

## 一、任务矩阵（全部经 UI 发起，真实模型，独立核验产物）

| # | 任务 | 复杂度 | 结果 | 证据 |
|---|------|--------|------|------|
| UI-01 | 写 `notes/hello.md` | 简单 | COMPLETED, 4,686 tok, 0 审批 | `.lofri-threads/th_01M8WWBFGP7JEEJNZMC2F0QJMP/notes/hello.md` |
| UI-02 | 实现 `calculator.py` + 测试 | 中等（含 shell 审批→批准→attempt 2） | COMPLETED, 10,389 tok, 独立 `pytest` 12/12 | `.lofri-threads/th_01M8WWDABPF9W28XRBFMQFABBH/` |
| UI-03 | 分析 `data/trades.csv` 出报告 | 中等（读+算+写） | COMPLETED, 12,842 tok，数值与手算一致 | `.lofri-threads/th_01M8WWF45ER7MCM93CM9WV44F2/{report.md,summary.json}` |
| UI-04 | 生成 DOCX 产品报告 | 复杂（触发 office 能力预检/环境） | COMPLETED, 9,205 tok；OOXML 7 段；**不支持表格**（见 D5） | `.lofri-threads/th_01M8WWGGR46Q2CYN9WZ6RVXMX9/product-report.docx` |
| UI-05 | 运行 shell 并落盘 | 审批**拒绝**路径 | COMPLETED, 4,535 tok；模型收到 DENIED 如实收尾，`reject-note.txt` 未创建 | `.lofri-threads/th_01M8WWR0GAC8R7DZ27XFT6KACE/`（无该文件） |
| UI-06 | 读 brief 写 300 字摘要（尝试取消，见 D1） | 简单-中等 | COMPLETED, 7,335 tok, 571 字节摘要 | `.lofri-threads/th_01M8WWSSQVRBKEE0PCKMK9S98N/brief-summary.md` |
| UI-07 | `sheet_create` 生成 `budget.xlsx` | 中等（新任务类型） | COMPLETED, 4,599 tok；解包核对表头/数值逐项一致 | `.lofri-threads/th_01M8WWX2GM2S80DC8Q26HEA7GB/budget.xlsx` |
| PR 预评审 | `ws-ui-review` e8dc9bd...27527c6 | 复杂（git diff→读码→审批跑测试→结构化输出） | COMPLETED, 23,456 tok；approve + 4 条 minor；**未 commit/push** | `ws-ui-review/review.md`（sha256 fb36027e…）、`review.json`（sha256 13b45323…） |

汇总校验：仪表盘“已完成 7 / 累计 Tokens 72,448”与 7 个线程 token 之和完全相等（截图 ui-e2e-08）。

## 二、页面与操作逻辑覆盖

| 页面 | 已验证行为 |
|------|------------|
| 仪表盘 | 统计准确、最近任务、版本/Schema/模型信息；任务结束后实时刷新 |
| Sessions | 列表、状态筛选（COMPLETED 生效）、项目筛选（ui-review）、两筛选可叠加；行点击进入详情 |
| 任务详情 | SSE 时间线、审批卡片（批准/拒绝）、模型消息页签、原始事件页签、取消/恢复按钮、404 友好“加载失败 + 重试” |
| 审批 | 待审批空态正确；批准→attempt 2 续跑；拒绝→“交回模型处理” |
| 预评审 | 表单（项目/Base/Head/关注点）、创建即自动运行、结果以分级表格渲染、产物文件落盘 |
| 项目 | 新建（名称+绝对路径）、重复名报错、列表含沙箱/信任等级/GitHub 列 |
| 模型 | 测试连接成功、应用模型、模型目录；页内无跳转异常 |
| Superagent | Overview/Source/Trigger/Router/Eval/Execution/Settings 七个页签均可渲染；Source 创建（后端校验 project 存在性）成功；Router 显示 Main Session `idle`；Settings 显示 Policy v1 + Sources 列表 |
| 主题 | 深/浅色切换正常（ui-e2e-03） |

## 三、缺陷清单（按严重度）

| ID | 严重度 | 描述 | 证据 |
|----|--------|------|------|
| D1 | 高（操作逻辑） | ✅ 已修复（2026-12-03）：运行中取消改为协作式停止——supervisor 每轮询（≤0.2s）检查取消信号，在 RPC 边界杀掉 Worker、中断 running 步骤、`RUNNING→CANCELLED`；HTTP 立即返回 `{"status":"CANCELLING"}`，详情页提示并轮询到终态。注：正在进行的模型调用需自然结束才生效 | 真实链路：`POST /cancel` 0.02s 受理、约 2s 落定；事件含 `worker.exited(cancelled)`、`step.interrupted`、`RUNNING→CANCELLED`；UI 点击后页面自动变为 CANCELLED；单测 `test_cancel_stops_a_running_worker` |
| D2 | 高（数据一致性） | ✅ 已修复（2026-12-03）：`transition` 到 COMPLETED 时将 `finish` 摘要写入 `threads.summary`；详情页新增“结果摘要”面板 | 真实链路：脚本化 finish("d2-live-summary") → API `summary=d2-live-summary`，详情页显示“结果摘要”；单测 `test_thread_lifecycle` 断言落库 |
| D3 | 中（文件系统副作用） | ✅ 已修复（2026-12-03）：`create_project` 先在同一事务内查重，再 `mkdir` | 真实链路：重名建项目返回 `project already exists` 且目标目录不存在（脚本+UI 各验一次）；单测 `test_duplicate_project_rejected` |
| D4 | 中（操作逻辑） | ✅ 已修复（2026-12-03）：有活跃运行记录（`run.state=running`）时详情页隐藏“恢复”；`POST /recover` 对运行中任务返回 409 | 真实链路：启动真实模型运行后 UI 仅有“取消/预览”，`POST /recover` → 409 `thread is running; cancel it instead`；单测 `test_recover_rejects_a_live_run` |
| D5 | 中（能力缺口） | ✅ 已修复（2026-12-03）：`doc_create` 每个 section 支持可选 `table:{headers,rows}`（带表头样式） | 真实链路：经 provisioned env 的 office worker 生成 docx，OOXML 含 1 个 `<w:tbl>` 且单元格文本齐全；单测 `test_doc_create_supports_tables` |
| D6 | 中（UI 设计） | ✅ 已修复（2026-12-03）：详情双栏改为 `minmax(0,1.6fr) minmax(0,1fr)` 并加 ≤1100px 单列断点；长 JSON 统一 `pre-wrap` | 浏览器实测：网格列宽 724/453px（容器 1193px），事件/审批文案自动换行 |
| D7 | 中（引导缺失） | ✅ 已修复（2026-12-03）：无项目时新建任务弹窗显示提示条与“去创建项目”跳转 | 空 HOME 实测：弹窗出现“还没有项目：Agent 需要一个工作目录才能干活。”+ 跳转按钮 |
| D8 | 低（表单默认值） | ✅ 已修复（2026-12-03）：Executor project 改为真实项目下拉（必选校验）；Allowlist 默认空并注明“留空=不自动受理” | 浏览器实测：下拉列出 `ui-e2e/ui-review`，空白提交提示先选项目 |
| D9 | 低（国际化） | ✅ 大部分修复（2026-12-03）：导航/页签/统计/表头中文化，Naive UI 切换 zhCN（No Data→暂无数据），常见错误信息在 API 层映射为中文 | 浏览器实测：导航“任务”、页签“概览/来源/触发…”；重名项目提示“项目已存在：ui-e2e”。残留：未映射的后端异常仍为英文 |
| D10 | 低（显示转义） | ✅ 已修复（2026-12-03）：路径示例改为正斜杠，避免 SFC 模板对反斜杠再转义 | 浏览器实测占位符为 `例如 E:/project/SlomwAgent/workspaces/demo`、`例如 E:/work/trees（可留空）` |
| D11 | 低（信息裸奔） | ✅ 已修复（2026-12-03）：Source 卡片改为 repo/项目/worktree/优先级/dry-run/allowlist 字段化展示；Policy 保留 JSON 编辑器（高级）但去掉重复裸 dump，显示模式/版本/规则数 | 浏览器实测 Source 卡片为字段化文本 |
| D12 | 低（可访问性） | ✅ 已修复（2026-12-03）：全局为 Naive Tabs 补充 `role=tab`、`aria-selected`、roving `tabindex` 与 Enter/Space 切换 | 浏览器实测：7 个页签均有 role/tabindex；键盘 Enter 切到“触发”，aria-selected 同步 |

| D13 | 低（导航缺失） | ✅ 已修复（2026-12-03）：Ticket 详情改为结构化头部（标题/状态/阶段/时间/结果），executor thread 变为可点击链接 | 浏览器实测：点 executor 按钮跳转 `/threads/th_...`（标题 `[ticket] D16 live`） |
| D14 | 中（分类不一致） | ✅ 已修复（2026-12-03）：风险分类按 `&&/||/; /|` 分段，全段只读才判 `read`；补充 `git rev-parse/ls-files/blame/describe/shortlog/grep` 等查询；重定向/命令替换/`| sh` 仍判 unknown；自动放行仍保持严格白名单 | 单测 `test_compound_read_segments_and_git_queries`（组合只读=read，`git log > out`/`echo $(rm)`/`git branch -D`=unknown，`rm -rf && git status`=destructive） |
| D15 | 中（效率/平台适配） | ⚠️ 部分缓解（2026-12-03）：系统提示新增“shell_exec 调用要少：非只读命令会等人工审批，避免试错式 shell 循环，优先 fs_* 或合并成一条命令”；未改自动放行白名单 | 提示词变更 + 门禁通过；真实 Windows 模型收敛效果需下一轮长跑验证 |
| D16 | 高（状态一致性） | ✅ 已修复（2026-12-03）：`stop_ticket` 事务后取消非终态 executor（PENDING/WAITING_APPROVAL/WAITING_INPUT/SUSPENDED）；Web 路由对 RUNNING executor 追加 `RunManager.cancel` | 真实链路双分支：parked executor(WAITING_APPROVAL+pending 审批) → stop → executor=CANCELLED、审批=expired；RUNNING executor → stop → 约 2s 后 CANCELLED，事件含 `worker.exited(cancelled)`/`step.interrupted`。单测 `test_stop_ticket_cancels_parked_executor_thread` |
| D17 | 中（数据卫生） | ✅ 已修复（2026-12-03）：线程离开 `WAITING_APPROVAL`（取消等）时同事务撤销 pending 审批（`status=expired`、reason=`thread cancelled`）、挂起 tool_call 置 `cancelled`、逐条写 `approval.expired` 事件；pending 列表只显示仍 parked 线程的审批，非 parked 线程详情不再渲染审批卡片。旧库遗留行同样被隐藏 | 复现→修复后实测：`/api/v1/approvals?status=pending` 为空；CANCELLED 线程详情 `approvals` 无 pending；真实停车线程经 `POST /threads/{id}/cancel` 后审批 `expired`、tool_call `cancelled`、事件含 `approval.expired`；对已撤销审批 decide 返回 409 `approval is already expired` |

补充：审批页原先只展示“待审批”，无历史视图；已于 2026-12-03 增加状态筛选（待审批/已批准/已拒绝/已过期），历史行仅可查看、不再显示批准/拒绝按钮。（注：服务器进程曾因本次测试工具 10 分钟超时被杀，重启后同库 schema v14、7 条线程与产物完整——这是测试夹具问题，不是产品缺陷，但侧面验证了重启后数据持久性。）

### D17 修复记录（2026-12-03）

- 根因：`ThreadService.transition` 只改线程状态，不处理 pending 审批；`GET /approvals` 与线程详情直接列出 pending 行，点击后 `decide_approval` 的 parked 校验才 409。
- 改动：`lofri/service/thread_service.py`（离开 `WAITING_APPROVAL` 时 `_withdraw_pending_approvals`）、`lofri/store/repo_approvals.py`（`expire_pending` + `require_parked_thread` 过滤）、`lofri/store/repo_tool_calls.py`（`cancel_awaiting`）、`lofri/server/app.py`（详情接口隐藏非 parked 线程的遗留 pending 行）。
- 验证：`pytest` 新增 3 个用例（撤销、旧遗留行隐藏、详情过滤）全绿；`ruff`/`mypy` 通过；真实服务上以脚本化 LLM 造停车线程 → HTTP cancel → 行级核对 expired/cancelled/事件；UI 审批页与 CANCELLED 线程详情均不再显示可操作审批。
- 未合并 D16（停止 Ticket 不取消 executor thread）——用户仅报审批错误，按逐项修复另一项单独处理。

### D1 修复记录（2026-12-03）

- 根因：取消路由在 `run_manager` 有活动记录时直接 409，Worker 无取消通道。
- 改动：`lofri/runner/supervisor.py`（`cancel()` 信号 + 循环内检查 + `_cancel_thread` 收尾：杀 Worker、`interrupt_steps`、`RUNNING/WAITING_APPROVAL→CANCELLED`）、`lofri/server/runs.py`（`RunManager.cancel`）、`lofri/server/app.py`（受理即返回 `CANCELLING`）、`web/src/views/ThreadDetail.vue`（提示 + 轮询到终态）。
- 取舍：Python 线程无法中断进行中的 HTTP 模型调用，取消会在该调用返回后落定；因此接口先回 `CANCELLING`，避免 UI 阻塞数十秒或误报失败。
- 验证：单测（hang Worker + cancel → CANCELLED、无 running 步骤、租约释放）与真实服务双验；UI 点击“取消”后 1.5s 内页面显示 CANCELLED。

### D2–D16 修复记录（2026-12-03，逐项验证）

- D2：`ThreadService.transition` 在 COMPLETED 时把 `extra["summary"]` 写入 `threads.summary`；详情页新增“结果摘要”。脚本化 finish 实测 API 与页面一致。
- D3：`create_project` 在事务内先查重再 `mkdir`；重名不再产生孤儿目录（脚本与 UI 双验）。
- D4：`canRecover` 增加 `run.state !== "running"` 条件；`POST /recover` 对活跃运行返回 409。真实运行中 UI 无“恢复”按钮。
- D5：`doc_create` section 支持 `table:{headers,rows}`，走 office worker 生成 `Table Grid` 表；OOXML 核验通过。
- D6：详情双栏改 `minmax` + 1100px 单列断点。
- D7：无项目时“新建任务”弹窗显示引导与“去创建项目”。
- D8：Source 表单项目改真实下拉、allowlist 默认空并注明规则；提交前校验。
- D9：导航/页签/表头/统计中文化，Naive UI 用 zhCN，常见 API 错误在 `api.ts` 映射中文；未映射异常仍英文。
- D10：路径示例改正斜杠，消除模板反斜杠二次转义。
- D11：Source 卡片字段化；Policy 保留 JSON 编辑器但去掉重复裸 dump。
- D12：全局增强 Naive Tabs 的 `role=tab`/`aria-selected`/roving `tabindex`/Enter-Space 切换。
- D13：Ticket 详情结构化，executor thread 可跳转对应任务页。
- D14：`classify_command` 按复合命令分段判定只读，补充 git 查询命令；自动放行白名单未放宽。
- D15：系统提示要求少调用 shell、避免试错循环；真实收敛效果待长跑验证（部分缓解）。
- D16：`stop_ticket` 取消非终态 executor；Web 路由对 RUNNING executor 触发 `RunManager.cancel`。parked executor 实测变 CANCELLED、审批 expired。
- 门禁：`ruff`/`mypy`/`pytest` 全绿（仅 `test_api.py::test_projects_threads_and_llm` 因本机 opencode-go 在线目录缺 `hungerg-free` 失败，属既有环境问题）；`web` 构建通过。

## 三·补、Superagent 控制面闭环（本地真实签名投递）

以 `GITHUB_WEBHOOK_SECRET=ui-test-secret` 启动后，用 HMAC-SHA256 签名向 `/api/v1/webhooks/github` 投递 `issues.opened`（repo `chenzgsir/lofri-agent`，actor `alice` 在 allowlist 内）：
- 202 返回：`thread_id=sat_...`、`trigger_id=trg_...`、`ticket_id=tkt_...`、`assignment=asg_...`、`executor_thread_id=th_...`、`channel.dry_run=true`（未向 GitHub 发布任何评论）。
- UI：Execution 页出现 Ticket（open/working），详情含 Assignments；Trigger 页可见线程；Approvals 页出现带 `[ticket]` 前缀的待审批项，批准→续跑生效。
- 结束：UI「停止」将 Ticket/Assignment 置为结束，但暴露 D16；D17（停止/取消后审批残留）已于 2026-12-03 修复并实测。
- 残留：GitHub 端的真实 webhook 重投递/App installation token/commit status 未覆盖（需外部凭据）。

## 四、未覆盖 / 残留

- Superagent 的 GitHub 端真实 webhook 重投递（需公网端点）、Router「运行 Passes」/Main Session 的实际决策质量、Eval/Execution 在更多 Ticket 形态下的流转。
- GitHub App installation token 兑换、failure/pending 阻塞、旧式 commit status（沿用 `docs/progress.md` 既有口径）。
- 并发多任务、崩溃恢复（L3）本轮未重复；见历史矩阵记录。

## 五、完成度对照（目标：多任务类型/复杂度/UI 设计/操作逻辑）

- 多任务类型：文件写入、编码+测试、数据分析、DOCX、XLSX、PR 评审、shell 审批（批准/拒绝）——✅ 均有产物级独立核验。
- 复杂度梯度：简单（UI-01/06）→ 中等（UI-02/03/07）→ 复杂（UI-04/评审）——✅。
- UI 设计：8 张全页截图 + 逐页 AX 审查，形成 D6–D12 ——✅（缺陷已定位到源码位置）。
- 操作逻辑：创建/运行/审批批准/审批拒绝/取消尝试/404/重名/筛选/主题 ——✅（D1/D3/D4 为真实逻辑缺陷）。
- 未完成：Superagent 外部触发的真实闭环——⚠️ 需要外部授权，保持 open。

## 六、产品化方案（原型，2026-12-03，未实施）

基于本轮测试结论与 SuperAgent 设计理念（Router/Worker、事件驱动、注意力稀缺、Session 是实现细节），新增三份方案与一个可交互原型：

- [简单模式 UI 方案](design/simple-mode-ui.md)：一个输入框 + 收件箱；任务/审批/结果以卡片呈现，过程折叠；原导航降级为「专家模式」。
- [飞书渠道 MVP 方案](design/feishu-channel-mvp.md)：一个 Bot + 两类消息（卡片出站、事件入站）；覆盖新建任务、进度、追加需求、审批、通知；Web 为唯一事实源。
- [项目/任务/对话路由讨论](design/project-vs-chat-routing.md)：项目是执行上下文而非用户必答题；归属 + 意图 + 确认预算三轴判定；一次确认后写入渠道绑定。
- 原型：[docs/design/prototype/index.html](design/prototype/index.html)（简单模式 / 飞书渠道 / 路由判定三个页签，含 `shot-*.png` 截图）。功能已在浏览器中点击验证：任务卡流转、审批批准、追加需求、飞书卡片状态、路由判定用例。

以上均为原型与方案，未改动产品代码。
