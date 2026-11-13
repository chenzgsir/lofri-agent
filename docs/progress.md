# 开发进度

> 以 `development_plan.md` 的里程碑为口径。每完成一个里程碑更新本文件，并在提交信息中引用。

## 2026-11-13 · P9 项目级依赖环境

**已完成**

- 独立 Office capability 项目：`lofri/capabilities/office/{pyproject.toml,uv.lock}`。
- provisioning 改为 `uv sync --project ... --frozen` 到 project env；不再维护手写单平台 hash JSON。
- `project_env.py`：`<LOFRI_HOME>/envs/<project>` venv，按 uv.lock digest 复用。
- `office_worker.py`：Office 工具在 project env Python 中生成文件。
- `shell_exec` 注入 project env `PATH/VIRTUAL_ENV`。
- 默认 per-thread workspace + per-project env；Office 实测：
  - PPT **6 steps / 6,512 tokens / 0 审批 / 3 slides**
  - DOCX 6 steps / 36,669 bytes
  - XLSX 4 steps / 4,882 bytes
  - shell `sys.prefix` = project env
  - 项目 workspace 无污染。
- schema **v8**；全量 **197 passed**。
- 详见 [docs/tooling-workflow-policy.md](./tooling-workflow-policy.md)。

## 2026-11-13 · P8 lock/hash、Office 工具与默认隔离

**已完成**

- `provisioning.lock.json`：package/version/module/sha256；`uv --require-hashes` 安装。
- 项目策略 `allowed_provisioning` + CLI `--allow-provision`。
- 专用 `slides_create` / `doc_create` / `sheet_create` 工具。
- 默认 per-thread workspace：git worktree 或复制；Superagent 保持 ticket worktree。
- PPT 实测：**6 steps / 6,966 tokens / 0 审批 / 5 slides**；隔离 workspace，项目目录无污染。
- schema **v7**；全量 **197 passed**。
- 详见 [docs/tooling-workflow-policy.md](./tooling-workflow-policy.md)、[docs/general-task-validation.md](./general-task-validation.md)。

## 2026-11-13 · Capability Preflight 策略

**已完成**

- `capabilities.py`：fast / standard / deep + provision/block。
- API `POST /preflight`、CLI `lofri preflight`。
- RunManager 在启动 Worker 前 preflight；缺能力自动 provision（pinned recipe + import 验证）。
- 复杂任务自动提高 recommended max steps。
- 验证：
  - 简单任务 fast → COMPLETED 8 steps；
  - 复杂 T1 deep/40 → 35 steps / 15 tests；
  - PPT provision → 安装 python-pptx → 40 steps / 187k → 5 页 `.pptx`。
- 全量 **193 passed**。
- 详见 [docs/tooling-workflow-policy.md](./tooling-workflow-policy.md)。

## 2026-11-13 · 通用任务修复 2–5

**已完成**

- 预算耗尽 → `SUSPENDED`（可 resume），不再 FAILED。
- Web Thread 完成时写 `workspace.audit` 事件。
- 项目级 `allowed_commands`（opt-in，免审批）。
- 15s recovery runner：recover 过期 lease 并重启 Thread。
- 全量 **189 passed**；ruff/mypy 全绿。
- 详见 [docs/general-task-validation.md](./general-task-validation.md)、[docs/tooling-workflow-policy.md](./tooling-workflow-policy.md)。

**未完成**

- 默认 per-thread workspace 隔离（共享代码工作区是有意设计）。
- Office/PPT 能力。
- 自动 preflight/capability registry。

## 2026-11-13 · 通用任务验证

**已完成**

- T1 中期编码：35 steps / 39.5k，15 tests passed。
- T2 研究：21 steps / 88k，1,446 words / 5 sections / 14 citations。
- T3 文稿：已产出 1,750 words，但 max steps 20 → FAILED。
- T4 PPT：无 python-pptx/docx；33 steps / 53k，无 .pptx。
- 路由：2 tickets/2 accept；follow-up 复用 ticket；follow-up input 已修复并 live 验证；stop 正常。
- 子会话：T2/T3 并发共享同一 workspace；Superagent Executor 使用独立 worktree。
- 看门狗：timeout → RUNNING；recover → PENDING。
- 详见 [docs/general-task-validation.md](./general-task-validation.md)。
- 全量 **187 passed**。

**发现**

- max steps 耗尽但产物完成仍 FAILED（文稿 T3）。
- Office 任务无工具/依赖（PPT T4）。
- Web Thread 共享 workspace，产物审计未覆盖。
- 审批摩擦高（pytest/pip）。

## 2026-11-11 · 产品验证（模拟用户）

**已完成**

- 质量门 187 tests / ruff / mypy / selfcheck / UI build 全绿。
- CLI demo 崩溃恢复、Web Thread 运行、Superagent webhook 全链路通过。
- Router SSE、幂等 webhook、错误签名 401、audit/backup/sandbox 验证。
- 详见 [docs/product-validation.md](./product-validation.md)。

**发现与修复**

- **P1（已修复）**：重复 webhook 会 reopen 已结束 Ticket 并新建 Assignment；纯读幂等返回 + 回归测试。
- **P2（已修复）**：所有 goal 含路径的任务完工后审计 worktree；越界文件 → blocked + Attention。
- **P3（已修复部分）**：严格 read-only shell 自动放行；worker 优先 fs_read；SSE 增量；steer 屏障。
- 旧验收文档已更新为 schema v6 / 185 tests。

**下一步**

- 产物完整性校验 / 更严格 worker 指令
- read-only shell 分类
- SSE 增量

---

## 2026-11-11 · P7.19 Main Session Reply

**已完成**

- `reply_ticket`：GitHub Channel（默认 dry-run）+ outbound message + 事件。
- Main Session `reply` 工具。
- 全量 **179 passed**；ruff/mypy 全绿。
- 详见 [docs/superagent-p7-19.md](./superagent-p7-19.md)。

**未完成**

- 真实 IM/Feishu Channel、Attention reply routing、orchestrator_eval。

**下一步 P7.20**

- Attention reply routing
- orchestrator_eval

---

## 2026-11-11 · P7.18 Candidate Aging

**已完成**

- effective_priority = priority + age aging（+50 上限）。
- 队列按 effective_priority 排序；UI 显示 Effective。
- 全量 **178 passed**；ruff/mypy 全绿；`pnpm build` 成功。
- 详见 [docs/superagent-p7-18.md](./superagent-p7-18.md)。

**未完成**

- reply/attention、orchestrator_eval、aging 参数化。

**下一步 P7.19**

- reply / attention
- orchestrator_eval

---

## 2026-11-11 · P7.17 Source 自动优先级

**已完成**

- Source config `candidate_priority` → webhook candidate priority。
- UI 新建 Source 支持 priority。
- 全量 **177 passed**；ruff/mypy 全绿；`pnpm build` 成功。
- 详见 [docs/superagent-p7-17.md](./superagent-p7-17.md)。

**未完成**

- reply/attention、orchestrator_eval、低优先级 aging。

**下一步 P7.18**

- reply / attention
- orchestrator_eval

---

## 2026-11-11 · P7.16 Candidate 优先级

**已完成**

- Schema v6：`sa_candidates.priority` + 索引。
- 队列按 `priority DESC, created_at` 排序；API/UI 支持 priority。
- 全量 **177 passed**；ruff/mypy 全绿；`pnpm build` 成功。
- 详见 [docs/superagent-p7-16.md](./superagent-p7-16.md)。

**未完成**

- reply/attention、orchestrator_eval、Source 自动优先级。

**下一步 P7.17**

- reply / attention
- orchestrator_eval

---

## 2026-11-11 · P7.15 结构化审批详情

**已完成**

- 审批详情 modal：风险、命令 JSON、原因、破坏性勾选确认。
- destructive 命令必须显式勾选后才可批准。
- `pnpm build` 成功；后端 **176 passed**。
- 详见 [docs/superagent-p7-15.md](./superagent-p7-15.md)。

**未完成**

- reply/attention、orchestrator_eval、队列优先级。

**下一步 P7.16**

- reply / attention
- orchestrator_eval

---

## 2026-11-11 · P7.14 Router SSE

**已完成**

- `/superagent/stream` SSE：Main Session / candidates / route decisions，2s 去重推送。
- Router tab 优先 EventSource，回退轮询。
- 全量 **176 passed**；ruff/mypy 全绿；`pnpm build` 成功。
- 详见 [docs/superagent-p7-14.md](./superagent-p7-14.md)。

**未完成**

- reply/attention、orchestrator_eval、结构化审批、队列优先级。

**下一步 P7.15**

- reply / attention
- orchestrator_eval
- 结构化审批

---

## 2026-11-11 · P7.13 Main Session Note 工具

**已完成**

- `note_ticket` 事件 + Main Session `note` 工具。
- 工具循环支持 read → note → route。
- 全量 **175 passed**；ruff/mypy 全绿。
- 详见 [docs/superagent-p7-13.md](./superagent-p7-13.md)。

**未完成**

- reply、orchestrator_eval、SSE、结构化审批。

**下一步 P7.14**

- reply / attention
- orchestrator_eval
- SSE Router tab

---

## 2026-11-11 · P7.12 Main Session Read 工具

**已完成**

- Main Session `read`：ticket / thread / candidate。
- 最多 4 轮工具循环；结果截断；失败回传 error。
- 全量 **174 passed**；ruff/mypy 全绿。
- 详见 [docs/superagent-p7-12.md](./superagent-p7-12.md)。

**未完成**

- reply/eval 工具、SSE、结构化审批、队列优先级。

**下一步 P7.13**

- reply / ticket note
- orchestrator_eval
- SSE Router tab

---

## 2026-11-11 · P7.11 Steer 端到端验证

**已完成**

- `test_steer_e2e`：12-step fake worker 运行中 steer，Thread 出现 user message。
- fake worker 也支持 step 边界 drain。
- 全量 **173 passed**；ruff/mypy 全绿。

**未完成**

- Main Session 工具集、SSE、结构化审批、队列优先级。

**下一步 P7.12**

- Main Session eval/read/reply
- SSE Router tab
- 结构化审批

---

## 2026-11-11 · P7.10 Worker Input Steer

**已完成**

- `WorkerSupervisor.steer` + `ChildSession` steer 帧收集。
- worker 在 step 边界通过 `message.append` 持久化 steer。
- `RunManager.steer` 仅 live run 可用；delivery 优先 steer，空闲回退追加。
- 全量 **172 passed**；ruff/mypy 全绿。
- 详见 [docs/superagent-p7-10.md](./superagent-p7-10.md)。

**未完成**

- 慢任务端到端 steer 验证、Main Session 工具集、SSE、审批结构化表单。

**下一步 P7.11**

- Main Session eval/read/reply
- SSE Router tab
- 慢任务 steer 端到端测试

---

## 2026-11-11 · P7.9 Approval 安全策略

**已完成**

- `command_risk.classify_command`：read / write / external / destructive / unknown。
- `ApprovalOut.risk_class` + `ack_destructive` 强制确认。
- 审批 UI 风险标签 + confirm；CLI `--ack-destructive`。
- 全量 **170 passed**；ruff/mypy 全绿；`pnpm build` 成功。
- 详见 [docs/superagent-p7-9.md](./superagent-p7-9.md)。

**未完成**

- input steer、Main Session 工具集、SSE。

**下一步 P7.10**

- Input steer / worker inbox
- Main Session eval/read/reply
- SSE

---

## 2026-11-11 · P7.8 Project 级并发控制

**已完成**

- `RunManager.active_thread_ids()`。
- `EffectRunner.can_launch(thread_id)` 按 Project 的 `max_parallel` 控制 launch。
- Project 缺失时回退 `superagent_max_parallel`。
- 全量 **166 passed**；ruff/mypy 全绿。
- 详见 [docs/superagent-p7-8.md](./superagent-p7-8.md)。

**未完成**

- input steer、Main Session 工具集、SSE、approval 安全、队列优先级。

**下一步 P7.9**

- Approval 安全策略
- Input steer / Worker inbox
- Main Session eval/read/reply
- SSE

---

## 2026-11-10 · P7.7 Worker Slot 并发控制

**已完成**

- `superagent_max_parallel` 设置（默认 2）。
- `RunManager.active_count()`。
- EffectRunner launch 在 slot 满时 defer，effect 留 pending 等下一轮。
- 全量 **165 passed**；ruff/mypy 全绿。
- 详见 [docs/superagent-p7-7.md](./superagent-p7-7.md)。

**未完成**

- 运行中 input steer、完整 Main Session 工具集、SSE、approval 收紧、按 Project 并发。

**下一步 P7.8**

- Project 级并发与队列
- Worker steer
- Main Session eval/read/reply
- SSE

---

## 2026-11-10 · P7.6 Relay 与 Router 自动刷新

**已完成**

- `report` 自动入队 `relay` effect；EffectRunner 将 worker report 追加到 Main Session。
- Router tab 每 5s 自动刷新 Main Session / Candidates / Route Decisions。
- 全量 **164 passed**；ruff/mypy 全绿；`pnpm build` 成功。
- 详见 [docs/superagent-p7-6.md](./superagent-p7-6.md)。

**未完成**

- 实时 worker steer、worker slot/并发、完整 Main Session 工具集、SSE、approval 收紧。

**下一步 P7.7**

- Worker input steer / slot
- Main Session eval/read/reply 工具
- Approval 安全策略

---

## 2026-11-10 · P7.5 后台 Passes 与 Router Panel

**已完成**

- `PassRunner`：后台按 interval 执行 effect；`lofri web` 开启，测试默认关闭。
- Assignment launch / Input delivery 自动执行，不再依赖手动 `/passes`。
- Panel 新增 Router tab：Main Session 消息、Candidates、Route Decisions、Run Router/Passes。
- 全量 **163 passed**；ruff/mypy 全绿；`pnpm build` 成功。
- 详见 [docs/superagent-p7-5.md](./superagent-p7-5.md)。

**未完成**

- delivery 非实时 steer；无 relay；无 worker slot；Main Session 工具集不完整。

**下一步 P7.6**

- Worker input steer、relay、并发控制、完整 Main Session 工具集

---

## 2026-11-10 · P7.4 Effect / Passes 执行循环

**已完成**

- `EffectRunner`：launch / delivery / assessment，执行结果写 `sa_effects`。
- Assignment 创建后自动入队 launch；attach 后入队 delivery。
- `POST /superagent/passes`：启动 Executor、投递 Input。
- 全量 **161 passed**；ruff/mypy 全绿。
- 详见 [docs/superagent-p7-4.md](./superagent-p7-4.md)。

**未完成**

- 无后台 Passes 线程；delivery 非实时 worker steer；无 relay；无 Panel Router tab。

**下一步 P7.5**

- 后台 Passes + 并发控制
- relay / 通知
- Panel Router tab

---

## 2026-11-10 · P7.3 LLM Main Session

**已完成**

- `MainSession`：持久主会话消息 + LLM + `route` 工具。
- 显式 candidate 由 Main Session 决策；推断 candidate 仍走安全 Eval。
- Webhook 已接入 Main Session；LLM 失败回退 `auto_route`。
- API `POST /superagent/router/run`。
- 详见 [docs/superagent-p7-3.md](./superagent-p7-3.md)。

**验证**

- `test_main_session.py` 2 passed；全量 **159 passed**；ruff/mypy 全绿。

**仍未完成**

- 完整 Main Session 工具集、Effect 执行、Input delivery、独立 Main Thread role、Panel Router tab。

**下一步 P7.4**

- Effect/Passes 执行循环
- Input delivery
- Main Session 工具扩展
- Panel Router tab

---

## 2026-11-10 · P7.2 Webhook → Router Candidate

**已完成**

- GitHub webhook 新请求改为 `enqueue_candidate` → `auto_route`，不再直接创建 Ticket。
- 每次路由记录 `sa_route_decisions`；候选状态由 Router 管理。
- `attach`：Trigger 作为 `sa_inputs` 投递到已有 Ticket；ended Ticket 自动 resume。
- Router API 与 Main Session 持久化可用。
- `auto_route` 当前复用 Eval gate/LLM assessor 做决策，尚未换成 LLM Main Session。

**验证**

- webhook 测试断言候选/route decision/Main Session。
- Router attach 测试。
- 全量 **157 passed**；ruff/mypy 全绿。

**仍缺**

- LLM Main Session 自主路由；Effect handler；Input delivery；Panel Router tab。

---

## 2026-11-10 · P7.1 Router / Main Session 内核

**目标**：从 DSH 源码对齐 Main Session / Router 分层，先建持久化内核。

**已完成**

- Schema v5：`sa_main_sessions`、`sa_main_messages`、`sa_candidates`、`sa_route_decisions`、`sa_effects`、`sa_inputs`。
- `RouterEngine`：Main Session 幂等、candidate 队列/投递、accept/ignore/stop、batch、effects、inputs。
- Router API：main session / candidates / deliver / route decisions / route。
- 详见 [docs/superagent-p7.md](./superagent-p7.md)。

**验证**

- `test_router.py` 4 passed；Router API 测试；全量 **156 passed**；ruff/mypy 全绿。

**未完成**

- webhook 仍走旧同步路径，Router 未接管 intake。
- 无 LLM Main Session、attach、effect 执行循环、Panel Router tab。

**下一步（P7.2）**

- Webhook → candidate 队列
- Main Session role/tools
- attach / effect handlers / Panel

---

## 2026-11-09 · P6.3 LLM Assessor 实测

**已完成**

- 实测 LLM assessor：无 keywords 的 rule + 未列出的 actor → `accept/inferred`，matched `health-doc`，webhook 202 / 2.67s。
- 修复关键装配 bug：webhook 分支直接 new `SuperagentService`，绕过统一 `_superagent()` 工厂，导致 assessor 始终回退 keyword。
- 全量 **151 passed**。

**同时暴露**

- 同一 Ticket 的 Executor 33 步 / 123,515 tokens 后失败，未写目标文件；Ticket 自动 `person/failed`。
- 当前瓶颈：Executor 任务执行稳定性，而非 Eval 判断。

---

## 2026-11-09 · P6.2 LLM Assessment

**已完成**

- 新增 `lofri/superagent/assessor.py`：
  - `KeywordAssessor` 确定性 fallback
  - `LLMAssessor`：把 enabled rules + trigger text 交给模型，返回 matched rule ids
  - 模型返回未知 rule id 会被过滤；模型/网络失败自动回退关键词
- `SuperagentService` 支持注入 assessor；默认关键词，server 端在有 LLM 配置时使用 LLM assessor。
- Eval 流程保持不变：gate 仍确定性；LLM 只参与 inferred candidate 的 assessment。
- 全量 **151 passed**。

---

## 2026-11-09 · P6.1 自我升级问题逐条修复

**已完成**

- Goal 包含 Ticket 描述并改成 Requirement/Acceptance 模板。
- Assignment 运行 API + Panel“运行”按钮，默认 32 步。
- Executor COMPLETED/FAILED 自动回写 Superagent Report；测试覆盖。
- Webhook 用 curl 实测 202/0.13s；确认此前的 60s 挂起是 PowerShell 客户端路径。
- 产品链复测：Ticket `tkt_01M6ZJZRR3SG3GF9G5B1Q94A28` 的 Executor 14 步完成，创建 `docs/webhook-smoke.md`，自动 `ready`，Ticket `ended/completed`。
- 全量 **149 passed**。

详见 [docs/lofri-selfupgrade-eval.md](./lofri-selfupgrade-eval.md) 的“逐条解决”章节。

---

## 2026-11-09 · P6 Source/Policy 配置与验收

**目标**：完成最终产品体验闭环与验收材料。

**已完成**

- `POST /superagent/sources`：创建 GitHub Source + allowlist/bots/admission。
- `PUT /superagent/policy`：发布新 Policy，复制 Source 策略。
- Panel：Source 新建弹窗；Settings Policy 编辑（off/observe/auto + rules）。
- 本机 HMAC 签名 webhook 端到端验收：Source → Trigger → Eval → Ticket → Assignment。
- 最终验收指南：[docs/superagent-acceptance.md](./superagent-acceptance.md)。
- 详见 [docs/superagent-p6.md](./superagent-p6.md)。

**验证**

- 本机签名 webhook 返回 202，并创建 Ticket/Assignment/Executor Thread。
- Panel 实际渲染并截图：`docs/screenshots/superagent-acceptance.png`。
- 全量 **147 passed**；ruff/mypy 全绿；`pnpm build` 成功。

**边界**

- 真实公网 GitHub webhook 需要公网 URL；本地用签名请求验收。
- PR/CI 完整生命周期未建模；ready 直接完成。
- Recover 不自动重跑；Assessment 为关键词规则。
- Source/Policy 编辑器为基础版。

---

## 2026-11-09 · P5 Superagent Panel

**目标**：提供异常驱动的 Superagent Panel，替换“任务列表”为主入口。

**已完成**

- 新页面 `/superagent`：Overview / Source / Trigger / Eval / Execution / Settings。
- 导航新增 Superagent；原“任务”改为 Sessions（Executor 调试入口）。
- Overview 展示 Open Tickets、需要人、Attention、Sources 与待处理列表。
- Execution 支持 Ticket 详情、Assignment、Attention 回答、retry/stop。
- 使用 P4 API；新增只读 threads/evals/attentions/policy API。
- 详见 [docs/superagent-p5.md](./superagent-p5.md)。

**验证**

- `pnpm build` 成功。
- Chromium headless 实际渲染并截图：`docs/screenshots/superagent-panel.png`。
- 后端 API 测试；全量 **146 passed**；ruff/mypy 全绿。

**边界**

- Panel 只读 + ticket 操作；无 Source/Policy 编辑 UI。
- Trigger/Eval 只读；无手动 re-evaluate。
- 旧 Sessions 页面保留为调试入口。

**下一步（P6）**

- Source 配置 UI、Policy 编辑/accept mode 切换
- 真实 GitHub 端到端演练
- 最终验收文档与演示脚本

---

## 2026-11-09 · P4 Assignment 恢复、Attention 与 Ticket API

**目标**：让 Ticket 在失败/重启后可继续，并暴露 Panel 所需的 API。

**已完成**

- `retry_ticket` / `restart_assignment` / `recover_assignments`。
- Recover 把 running Assignment 标记 failed，Ticket 保持 open + person/failed，人工 retry。
- Attention：blocked report 带 question 时创建；回答后回 working/queued。
- Ticket/Source/Attention/Action API 全套。
- 详见 [docs/superagent-p4.md](./superagent-p4.md)。

**验证**

- retry / recover / attention 测试。
- Ticket API 全链路测试。
- 全量 **146 passed**；ruff/mypy 全绿。

**边界**

- Recover 不自动重跑；需 retry。
- PR/CI 生命周期未建模；ready 仍直接 completed。
- 无 Panel；无 worker 自动上报 Report 桥接。

**下一步（P5）**

- Panel：Overview / Source / Trigger / Eval / Execution / Settings
- 旧任务 UI 降级为 Executor Sessions 调试页

---

## 2026-11-09 · P3 Eval Policy、Mandate 重校验与 PR Review Source

**目标**：把显式 allowlist 升级为 gate + assessment + accept mode，并补 PR review 事件。

**已完成**

- Gate：allowlist / bot list / admission `unlisted: inferred`。
- Strength：explicit / inferred。
- Assessment：Policy rules 的 keywords 对 title/body 做确定性匹配。
- Accept mode：`off` / `observe` / `auto`；observe 只记录 would accept。
- Mandate 记录 policy_version/strength/rules；resume 时 inferred Mandate 重校验。
- `pull_request_review_comment` / `pull_request_review` 接入 Superagent Source。
- 详见 [docs/superagent-p3.md](./superagent-p3.md)。

**验证**

- observe / off / auto 三种 inferred 行为测试。
- policy 改 observe 后 resume Conflict 测试。
- PR review comment 建 Ticket 测试。
- 全量 **142 passed**；ruff/mypy 全绿。

**边界**

- Assessment 是关键词规则，不是 LLM 研判。
- Admission 仅 `unlisted: inferred`，无完整 admission table/membership sync。
- Policy 变更不主动通知 live Ticket，只在 resume 重校验。
- CI Source 事件未接；无 Panel。

**下一步（P4）**

- Assignment/retry/restart/recovery、Report 状态机、Attention
- PR/CI 生命周期

---

## 2026-11-09 · P2 GitHub Source 垂直切片

**目标**：GitHub Issue/comment → Trigger → allowlist Eval → Ticket → Assignment → Executor Thread → Channel 回执。

**已完成**

- GitHub webhook `issues` / `issue_comment` 接入 Superagent Source。
- Trigger 按 delivery 幂等；issue_comment 归并到同一 Ticket，不重复建单。
- allowlist actor 才 accept；非 allowlist 记录 ignore。
- Assignment 复用现有 ThreadService 创建 Executor Thread。
- 可选 worktree 隔离：`repo_workspace + worktree_root` 每个 Ticket 独立 worktree/project；follow-up 复用。
- Channel 回执 `add_issue_comment`，默认 dry-run。
- 详见 [docs/superagent-p2.md](./superagent-p2.md)。

**验证**

- `tests/test_superagent_github.py`：5 passed
- 签名 webhook API 端到端测试
- 全量 **138 passed**；ruff/mypy 全绿

**边界**

- 仅 Issue/comment；PR review/CI 事件未接。
- 真实评论默认 dry-run。
- 无 Eval assessment/accept mode、无 Panel。
- 不自动启动 Executor Worker，只创建 Executor Thread。

**下一步（P3）**

- Eval gate + assessment + accept mode（off/observe/auto）
- Mandate 重校验
- PR/CI Source 事件

---

## 2026-11-09 · P1 Superagent 领域核心（B 路线）

**目标**：按 DSH Superagent 领域模型建立 Source → Trigger → Thread → Eval → Ticket → Assignment → Executor 的最小闭环，复用现有执行内核。

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| Schema v4 | `sa_sources/sa_triggers/sa_threads/sa_evals/sa_decisions/sa_mandates/sa_tickets/sa_subscriptions/sa_assignments/sa_reports/sa_attentions/sa_events` 等 | `migrations/0004_superagent_core.sql` |
| Repository | 所有 Superagent SQL 集中在 store 层；trigger 幂等、ticket/assignment/report 状态持久化 | `store/repo_superagent.py` |
| 状态机 | Ticket open/ended/resume；Assignment pending/running/ended；Report effect（progress/waiting/ready/blocked/failed/dropped） | `superagent/state.py` |
| Service | 注册 Source、建 Thread、ingest Trigger、Eval accept/stop、Assignment、Report、Resume/Stop、Ticket detail | `superagent/service.py` |
| 复用 Executor | Assignment 通过 `ThreadService` 创建现有 Lofri Thread，不重写 worker/工具/沙箱 | `superagent/service.py` |
| 不变量 | 同一 Trigger 只接受一次；Assignment 创建失败结束为 ended；stop 结束活跃 Assignment | service/test |

**验证**

- `tests/test_superagent.py`：9 passed（含幂等、ready 结束、blocked 保持 open、resume 后重新派工、非法迁移、创建失败清理）。
- 全量 **132 passed**；ruff/mypy 全绿；schema v4 迁移幂等。

**边界（P1 刻意未做）**

1. 没有 Source adapter（GitHub/Feishu）与真实 webhook intake；Trigger 目前手工/测试注入。
2. 没有 Eval gate/assessment/Policy 规则；显式 accept 直接创建 Ticket。
3. 没有 Panel/API；现有 `/threads` UI 仍是调试入口。
4. `ready` 直接结束 Ticket（尚无 PR review 生命周期）。
5. `resume` 尚未重新校验 Mandate/Policy。

**下一步（P2）**

- GitHub Source 垂直切片：Issue/PR comment → Trigger → Thread
- 显式 allowlist Eval → Ticket → Assignment → Executor Thread
- 完成后通过 Channel 回 PR/Issue
- 真实端到端测试

---

## 2026-11-06 · M10 黄金任务集 + Dogfood PR #2/#3

**目标**：把"可评测"和"能用自己改自己"变成可执行证据。

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| 黄金任务集 | `lofri eval`：fs_write、approval park/resume、review_submit、MCP 四个确定性任务；JSON 输出；FAIL 退出 1 | `lofri/eval.py`、`cli.py` |
| 上下文裁剪 | 120k 字符预算；工具输出 8k 截断；保留首条 user + 最近消息；`context.compacted` 事件 | `lofri/context.py`、`supervisor.py` |
| 大文件编辑 | `fs_read` 支持 `offset/limit`；新增 `fs_search`、`fs_edit`（精确唯一替换）；系统提示要求用文件工具编辑 | `tools/runtime.py`、`policy.py`、`supervisor.py` |
| 环境隔离 | local shell 剥离 `VIRTUAL_ENV/PYTHONPATH/PYTHONHOME`，避免 worktree 测试串味 | `sandbox/backends.py` |
| 自举验证 | worktree + Issue 任务 + 人工门；Lofri 产出 CLI 改动/测试，人工核查后开 PR | [PR #2](https://github.com/chenzgsir/lofri-agent/pull/2)、[PR #3](https://github.com/chenzgsir/lofri-agent/pull/3) |
| 审批续跑修复 | 审批刚创建就被 API 批准时，旧 run 可能仍标记 running；resume 等待状态落定，避免 409 后线程停在 PENDING | `server/runs.py` |

**验证**

- `lofri eval`：4/4 PASS（本地约 2.5s）。
- 全量 **123 passed**；ruff/mypy 全绿。
- Dogfood 记录：PR #2（Lofri 产出 `selfcheck --json` CLI 改动，人工补测试）、PR #3（Lofri 产出 context trim 回归测试）；两次均 open 待审。
- 修复来自 dogfood 的真实问题：349k tokens 上下文膨胀（现裁剪）、worktree 主 venv 污染、`fs_read` 截断后无法安全编辑大文件、审批自动续跑竞态。
- 全量 **123 passed**；ruff/mypy 全绿。

**边界**

1. PR #2/#3 仍 open，未合并；Dogfood 尚未达到"全自动产出 PR"（测试补写/PR 创建由人工完成）。
2. 黄金任务集是运行时回归，不是模型质量评测；未接入 CI（workflow 权限待加）。
3. 上下文裁剪是"丢旧消息"而非摘要；超长任务仍可能重复读取。
4. 离线安装只提供脚本/文档，未在断网机器实测。

**下一步**

- 评审/合并 PR #2/#3，然后用 Lofri 对 PR 做一次自动 review，形成完整 dogfood 闭环。
- M11：安全验证清单、离线安装实测、CI workflow 权限补齐。

---

## 2026-11-06 · M10/M11 审计、备份、CI 与离线交付基础

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| 审计导出 | `lofri audit export -o audit.jsonl [--thread]`：thread/events/steps/tool_calls/approvals/artifacts/messages | `thread_service.export_thread_snapshot`、`cli.py` |
| 备份 | `lofri backup -o file.db --force`：SQLite `VACUUM INTO` 一致性快照 | `Database.backup_to`、`cli.py` |
| 离线交付 | `scripts/offline_build.ps1` + [docs/offline.md](./offline.md)：wheel + 前端 dist + 依赖 wheels | `scripts/`、`docs/offline.md` |
| 审计文档 | [docs/audit.md](./audit.md)：导出字段、备份/恢复步骤 | — |
| CI | 现有 Python CI（Ubuntu/Windows）；frontend+selfcheck job 待 Token 增加 workflow 权限后补 | `.github/workflows/ci.yml` |

**验证**

- 本地 `.ui-home` 实跑：`audit export` 导出 13 个线程；`backup` 生成 589KB DB。
- **离线安装实测**：wheelhouse + `pip install --no-index` 成功，安装后的 `lofri --help/selfcheck` 可运行；期间发现缺少运行时 `httpx` 依赖已修复（`pyproject.toml` + `uv.lock`）。
- 测试新增 snapshot/backup；全量 **123 passed**，ruff/mypy 全绿。
- CI 未在 GitHub Actions 上实际跑过（尚未 push 触发验证）。

**边界**

1. wheel 未内嵌前端；离线运行用 `LOFRI_WEB_DIST` 指向 `web-dist`。
2. 无 Docker 镜像导出脚本；无签名/校验和。
3. 备份恢复需停服务手工替换 DB；无自动降级。
4. 黄金任务集/评测门禁（M10-01）仍是 pytest + selfcheck，不是模型质量评测。

**下一步**

- M10-01：黄金任务集 + CI 回放/成功率/成本门禁。
- 首次真实 Dogfood：用 Lofri 在 worktree 实现一个真实 Issue，产出可评审 PR。

---

## 2026-11-06 · M9b Issue→PR 自举基础（v0.3）

**目标**：为"用 Agent 升级自己"准备隔离与流程，而不是直接在运行中的 checkout 上改。

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| Worktree 隔离 | `lofri worktree create --project --branch [--name]`：`git worktree add`，可注册为新 Lofri 项目 | `lofri/worktree.py`、`cli.py` |
| Issue 场景 | Issue→PR goal 模板 + `lofri implement --project --issue/--issue-file`；约束只改必要文件、跑测试、写 `PR_DESCRIPTION.md`、不 commit/push | `lofri/issue.py` |
| GitHub 开 PR | `github.create_pull_request` + `lofri github create-pr`（默认 dry-run，`--post` 发布） | `lofri/github.py`、`cli.py` |
| 文档 | [docs/issue-to-pr.md](./issue-to-pr.md) | — |
| 测试 | issue 模板/线程、worktree、create-pr dry-run/mock；全量 **114 passed** | `tests/test_issue.py`、`test_github.py` |

**验证**

- `tests/test_issue.py`：worktree 创建在分支上且文件正确；issue 模板包含测试/PR 描述/保护约束。
- `tests/test_github.py`：create-pr dry-run 与 mock POST。
- 未做 3 个真实 Issue 的 Dogfood（v0.3 验收项），也未用 Agent 自改本仓库。

**边界（下一步）**

1. Agent 没有自动 commit/push/开 PR 工具；当前保留人工门。
2. worktree 内需要独立 `uv sync`；未做自动环境准备。
3. 未做黄金任务集/评测（M10）、离线/审计（M11）。
4. 未做受保护路径策略与 diff 预算硬门禁。

---

## 2026-11-06 · M9 v0.2 收尾（验收/清理）

**目标**：v0.2 功能闭环可验收，补运维清理与自检。

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| Webhook TTL | `lofri webhook prune --days N`；delivery 表按 created_at 清理 | `repo_webhooks.py`、`cli.py` |
| 自检 | `lofri selfcheck`：DB/schema/WAL、LLM、沙箱、MCP、Webhook secret、UI 构建状态；FAIL 退出 1 | `lofri/selfcheck.py` |
| 验收文档 | 一键质量门 + 7 个场景 + 退出标准 | [docs/acceptance.md](./acceptance.md) |
| 测试 | selfcheck、delivery claim/prune 用例；全量 **109 passed** | `tests/test_selfcheck.py` |

**验收结果**

- `uv run lofri selfcheck`：database/journal/sandbox/mcp/ui PASS；未配置 LLM/Webhook 时 WARN（符合预期），退出 0。
- `uv run lofri webhook prune --days 30`：可执行。
- 全量 109 tests；ruff/mypy 全绿。

**剩余 v0.2（可选）**

- 前端 code split（bundle 约 810KB）、任务列表分页。
- 真实公网 Webhook 回调验收（需要公网地址）。

**下一步（v0.3）**

- Issue→PR 自举场景、worktree 隔离、评测/审计/离线交付。

---

## 2026-11-06 · M8 GitHub Webhook 自动预评审

**目标**：PR 事件自动触发评审，不依赖人工点“预评审”。

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| Webhook | `POST /api/v1/webhooks/github`：HMAC-SHA256 校验、`pull_request` opened/synchronize/reopened、ping、无 secret 503 | `lofri/server/app.py` |
| 项目映射 | 项目 policy `github_repo`；`lofri project set <name> --github-repo owner/repo` | `thread_service.py`、`cli.py` |
| 自动任务 | 按 payload 的 base/head 创建 review Thread，`RunManager` 以 `max_steps=32` 自动运行 | `app.py`、`review.py` |
| 持久去重 | migration 0003 `webhook_deliveries`：delivery_id 唯一；失败释放占位 | `migrations/0003_webhooks.sql`、`repo_webhooks.py` |
| 自动 fetch | 项目 policy `github_auto_fetch`：`git fetch` base + `refs/pull/<N>/head`，ref 为 `origin/<base>` / `origin/pr-<N>`；失败回退 head 分支 | `lofri/git_sync.py` |
| 文档 | [docs/webhooks.md](./webhooks.md) | — |
| UI | 项目表展示 GitHub 仓库映射 | `Projects.vue` |

**验证**

- `tests/test_api.py::test_github_webhook`：正确签名创建 thread、持久去重、错误签名 401、缺 secret 503。
- `tests/test_git_sync.py`：PR ref 拉取、无 refs/pull 时回退 head 分支。
- 全量 **107 passed**，ruff/mypy 全绿。
- 本地服务实测：签名 `ping` → `202 {"ok":true,"pong":true}`；错误签名 → `401`；项目列表返回 `github_repo` 字段。
- 未对真实 GitHub Webhook 做公网回调测试（本机无公网地址）；使用本地签名请求覆盖协议路径。

**边界**

1. 自动 fetch 默认关闭；打开后依赖 workspace 自己的 remote/凭据（Lofri 不注入 Token）。
2. 自动 fetch 只取 base 与 PR head；不处理 fork 的 base 仓库差异、不清理旧 refs。
3. 去重表会持续增长，暂无 TTL/清理任务。
4. 只处理 pull_request 三种 action；不做 GitHub App 权限安装。
5. 自动运行使用服务端 LLM 配置；没有按项目覆盖模型。

**下一步**

- v0.2 验收：webhook delivery TTL/清理、演示脚本与验收清单。
- 或进入 v0.3：Issue→PR 自举、上下文压缩、多 Agent。

---

## 2026-11-06 · M7 MCP Client（stdio）完成

**目标**：按 v0.2 计划接入外部 MCP Server，工具权限/审批/审计与内置工具一致。

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| MCP Client | 官方 `mcp` SDK 2.x；后台 event loop + stdio 持久 session；发现/调用工具 | `lofri/mcp_client.py` |
| 配置 | `<LOFRI_HOME>/mcp.json`：name/command/args/env/cwd/tools/approval；loader 容错 BOM | `load_mcp_config` |
| 工具命名 | `mcp_<server>_<tool>`（provider-safe）；allowlist；描述按不可信处理 | `MCPTool.schema` |
| Supervisor 集成 | bootstrap 注入 MCP schemas；`tool.exec` 路由到 MCP；默认需审批；结果落 `tool_calls`/事件 `sandbox=mcp:<server>` | `lofri/runner/supervisor.py` |
| CLI | `lofri mcp`（配置）、`lofri mcp --discover`（拉起并列出工具） | `lofri/cli.py` |
| 文档 | 新增 [docs/mcp.md](./mcp.md) | — |

**验证**

- 测试：MCP manager 发现/调用、配置加载/非法 JSON、supervisor + scripted LLM 调 MCP 工具；全量 **104 passed**，ruff/mypy 全绿。
- **真实模型**：`deepseek-v4.1-flash` 任务 `COMPLETED`（4 步，2454 tokens），调用 `mcp_demo_add(2,3)`：
  工具结果 `{"ok":true,"content":"5","structured":{"result":5}}`，事件 `tool_call.result.sandbox=mcp:demo`。
- 本地配置：`.ui-home/mcp.json` 指向 `tests/fixtures/mcp_demo_server.py`（`approval=false`，仅 demo）。

**边界**

1. 只支持 stdio；Streamable HTTP/SSE 未接。
2. 无重连/健康检查/连接池；每个 Thread 启停一次。
3. 只做 tools，无 resource/prompt/sampling。
4. 无 UI 配置入口（JSON + CLI）；approval 默认 true，demo 才关。
5. MCP server 的 command 属于本地代码执行，配置本身必须可信。

**下一步**

- v0.2 收尾：Source/Webhook（GitHub PR 事件触发）、MCP HTTP 传输、演示脚本与验收清单。
- 或者进入 v0.3：Issue→PR 自举、多 Agent、上下文压缩。

---

## 2026-11-06 · M5 PR 预评审端到端跑通

**目标**：v0.2 首个真实场景——对分支 diff 做结构化评审，产出可用的 `review.md`。

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| 场景模板 | PR 评审 goal：diff → 读上下文 →（可选）跑测试 → `review_submit` → finish；限制步数与只读约束 | `lofri/review.py` |
| 结构化评审 | 新增 `review_submit` 工具：verdict / 分级 comments / test_suggestions → 自动生成 `review.json` + `review.md` 两个 artifact | `lofri/tools/runtime.py` |
| git 工具 | `git diff/log` 支持 `base...head` / `base..head`，ref 校验防参数注入 | `lofri/tools/runtime.py` |
| CLI | `lofri review <project> --base --head --focus` 创建评审线程 | `lofri/cli.py` |
| API | `POST /review`（创建 + 可选自动运行）；`POST /github/review`（dry-run/发布）；`GET /artifacts/{id}/text` 文本预览 | `lofri/server/app.py` |
| GitHub 发布 | 读取 `review.json` → PR Review payload（verdict→APPROVE/REQUEST_CHANGES/COMMENT，可选行内 comments）；`GITHUB_TOKEN` 只在父进程；默认 dry-run | `lofri/github.py`、`lofri/cli.py` |
| UI | 新增"预评审"页；任务详情渲染结构化评审卡片 + "发布到 GitHub"卡片（预览/发布）；产物支持预览 | `web/src/views/Review.vue`、`ThreadDetail.vue` |
| 大 diff | `git diff/log` 支持 `path` 过滤；沙箱结果带 `truncated`，评审提示按文件读取 | `lofri/tools/runtime.py`、`sandbox/backends.py` |
| 运行时修复 | 审批恢复沿用原 `max_steps/mode/provider/model`；LLM 429/5xx 重试；Worker 超时 30s→120/180s | `server/runs.py`、`llm/client.py`、`config.py` |

**实测证据（真实模型 + 真实审批 + 真实 git 仓库）**

- 示例仓库 `review-demo`：`main` → `feature` 新增 `average()` 与测试。
- 通过 **UI 同款 API** 发起评审，真实模型 `deepseek-v4.1-flash` 执行：
  **COMPLETED，13 步，13,288 tokens，2 个产物（review.json / review.md）**；
  结构化结果 **request_changes，4 条 comments**：
  - blocker：`divide()` 异常类型从 `ZeroDivisionError` 改 `ValueError`，公开契约静默变更且无测试
  - major：`average([])` 抛裸 `ZeroDivisionError`；生成器输入 `TypeError`，API 语义不清
  - major：测试覆盖不足（空列表/单元素/负数/浮点/生成器）
  - minor：缺少 docstring/类型提示
  - 测试阶段 `python -m pytest -q test_calc.py` 触发审批并获准，走 `local` 沙箱
- 截图：`docs/screenshots/review.png`（发起页）、`docs/screenshots/review-result.png`（结构化结果）、`docs/screenshots/github-publish.png`（发布卡片）。
- GitHub 发布：API/CLI dry-run 已验证；**真实发布已跑通**：`chenzgsir/lofri-agent#1` 收到评论（review id `5797156933`，state `COMMENTED`，body 2,655 字符）。
  GitHub 不允许对自己的 PR `REQUEST_CHANGES/APPROVE`（422），实现自动降级为 `COMMENT`，内容与 verdict 不变；PR 作者是他人时仍走原事件。
- 测试：**100 passed**；ruff、mypy 全绿。

**当前边界**

1. GitHub 真实发布需要 `GITHUB_TOKEN`；行内评论要求 line 落在 diff hunk 内，落在外部会 422（默认关闭行内，仅提交 summary body）。
2. 自己是 PR 作者时 GitHub 拒绝 `REQUEST_CHANGES/APPROVE`，Lofri 自动降级为 `COMMENT`（已实现并测试）；团队 PR 不受影响。
3. 评审结果写到仓库根目录 `review.json/review.md`，尚未自动清理/归档到 `.lofri/reviews/`。
4. 大 diff 只有单文件 `path` 过滤，还没有自动分片/摘要；一次一个 Thread。
5. 示例仓库是本地 `main...feature`；真实 PR 需要先把仓库拉到本地。
6. 429 重试是固定 3 次/退避，没有全局供应商级熔断。

**下一步**

- 把 `review.md` 解析成结构化 comments，接 GitHub Review API（需 token 配置与网络策略）。
- 大 diff 分片摘要 + 逐文件评审；UI 展示行级评论。
- 然后进入 v0.2 收尾：MCP Client、Webhook/Source、演示脚本与验收。

---

## 2026-11-06 · M3.1 沙箱分层 + 信任等级 + fail-closed

**目标**：把"审批"和"隔离"拆开——审批管意图，沙箱管边界；Docker 不强制、不冒充唯一方案，Windows 明确降级。

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| 后端抽象 | `Sandbox` 接口 + `LocalSandbox`（无隔离，dev-only）、`OsSandbox`（Linux bwrap / macOS Seatbelt）、`DockerSandbox`（禁网/只读根/非 root/cap-drop/资源限额） | `lofri/sandbox/backends.py` |
| 信任等级 | 项目 policy：`trust_level=dev/trusted/untrusted`、`sandbox=auto/local/os/docker`、`sandbox_image`；解析规则与 fail-closed | `resolve_sandbox()` |
| 工具接入 | `shell_exec`、`git` 统一走 sandbox；结果带 `sandbox` 与 local warning；事件 `tool_call.result.sandbox` 审计 | `lofri/tools/runtime.py`、`supervisor.py` |
| 配置入口 | `lofri sandbox`（检测平台/后端）、`lofri project set --sandbox --trust --image`；`doctor` 增加沙箱行 | `lofri/cli.py` |
| API/UI | 项目列表返回 `sandbox/trust_level`，项目页展示；审批/任务详情仍可看到工具调用 | `lofri/server`、`web/` |
| 文档 | 新增 [docs/sandbox.md](./sandbox.md)；设计文档 §6.4 记录 ADR | `docs/sandbox.md`、`design_proposal.md` |

**验证**

- 本机（Windows）：`lofri sandbox` → `local=yes / os=no / docker=yes`；
  `sandbox=os` + `trust=trusted` 执行 shell **fail-closed**（抛 `ToolError`，不降级）；
  Docker 后端用 `busybox:latest` 实跑 `echo docker-sandbox-ok` 成功（结果 `sandbox=docker`）。
- **Docker 全链路**：`docker-demo`（`trust=untrusted`、`sandbox=docker`、`busybox`）真实模型任务：
  `WAITING_APPROVAL → 批准 → 自动续跑 → COMPLETED`（1571 tokens，5 步）；
  `tool_call.result` 事件带 `sandbox=docker`，工具输出 `docker-from-ui`。
- 测试：**87 passed**（新增 sandbox 9 个：local、trust 规则、fail-closed、policy roundtrip、Docker 集成）；ruff、mypy 全绿。
- 原有审批/恢复/LLM 测试全部保持通过。

**边界/待办**

1. Linux bwrap 与 macOS Seatbelt 的代码路径已实现，但本机是 Windows，**未在真实 Linux/macOS 上执行过**；需要 CI 或服务器验证（测试会按平台跳过）。
2. Docker 镜像必须自带工具链（默认 `python:3.12-slim` 无 git）；后续可做 per-project image 构建/缓存。
3. 网络策略目前是"shell 禁网、git push 放行"，还没有域名白名单/代理；`http` 工具未实现。
4. `fs_*` 工具仍在父进程直接执行（路径 jail），没有进沙箱；它们不启动子进程，风险面小，但严格模式可后续统一。
5. 还没有 gVisor/microVM；多租户/敌对代码阶段再评估。

**下一步（M5）**

- PR 预评审场景：拉 diff → 结构化评论 → Review API 回写；用 sandbox 跑 lint/test。
- 补 Docker 镜像预置、CI 上的 bwrap 集成测试、网络白名单。

---

## 2026-11-05 · M3 审批 Gate + 权限策略 + shell/git 工具完成

**目标**：让高风险操作真正"停下来等人批"，批准后自动续跑、拒绝后把拒绝作为工具结果交回模型；同时补上 shell/git 工具，使 Agent 能处理真实研发任务。

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| 数据模型 | `tool_calls.tool_call_id` + 审批索引；migration `0002_approvals.sql` | `lofri/store/migrations/0002_approvals.sql` |
| 工具审计 | 工具调用意图/结果持久化；approval 关联；状态 `running/succeeded/failed/denied/awaiting_approval/approved` | `repo_tool_calls.py`、`repo_approvals.py` |
| 权限策略 | 能力位（fs.read/write、vcs.read/write、exec）+ 默认策略；shell 默认审批；危险命令 deny-list；git commit/push 审批；未知工具拒绝 | `lofri/service/policy.py` |
| 暂停/恢复 | `tool.exec` → policy → 创建审批 + 工具行 + 步骤 `interrupted` + 线程 `WAITING_APPROVAL` + 释放租约 + Worker 退出；批准 `→ PENDING`，拒绝写入 `DENIED` 工具消息 | `ThreadService.park_tool_call / decide_approval`、`supervisor.py` |
| 新工具 | `shell_exec`（工作目录、超时、输出截断、deny-list）、`git`（status/diff/log/commit/push） | `lofri/tools/runtime.py` |
| API | `GET /approvals`、`POST /approvals/{id}/decide`（支持 auto-run）；线程详情包含 approvals | `lofri/server/app.py` |
| UI | 新增"审批"页；任务详情显示待审批卡片（批准并继续/拒绝）；仪表盘"待审批"统计 | `web/src/views/Approvals.vue` 等 |
| CLI | `lofri approvals`、`lofri approve <id> [--reject]` | `lofri/cli.py` |

**实测证据（真实模型 + 真实审批）**

- 任务：让 `deepseek-v4.1-flash` 调用 `shell_exec echo approved-from-ui`：
  `RUNNING → WAITING_APPROVAL`（审批 `apv_...`）→ Web/API 批准 → 自动续跑 → **COMPLETED（attempt=2，5 步，1582 tokens）**；
  工具消息 `stdout: approved-from-ui`。
- 拒绝路径（单元测试）：审批拒绝后写入 `DENIED by user: ...` 工具消息，模型继续执行替代方案并完成。
- 策略拒绝（单元测试）：`rm -rf /` 被 deny-list 直接拒绝，不进入审批。
- 测试：**78 passed**（新增 policy 6、approval 3、API 1）；ruff、mypy 全绿。
- 截图：`docs/screenshots/approvals.png`（当前 UI 里保留了一个待审批 demo 任务可直接试）。

**当前边界**

1. **审批暂停时 Worker 直接退出**（不占进程），批准后自动重新拉起；符合"审批即退出"设计，但审批等待期间 SSE 页面会一直保持连接（已确认无资源泄漏）。
2. shell 执行依赖"默认策略 + deny-list + 人工审批"，还没有 Docker/gVisor 沙箱；M3 只完成策略与审批层。
3. 审批没有超时自动拒绝、没有"永久允许此命令"、没有多级审批；策略 UI 尚未开放（项目策略只支持 API/配置写入）。
4. shell 的 Windows 进程树/Job Object 还未接入；长输出只截断不落 artifact。
5. 任务详情截图在 SSE 长连接页面下 headless 截图会挂起（浏览器工具限制），审批页截图正常。

**下一步（M5）**

- 第一个真实研发场景：PR 预评审（拉取 diff → 结构化评论 → Review API 回写），把 M3 的审批/工具链用于真实仓库。
- 同时补 Docker 沙箱后端与 shell 输出 artifact 化；M4 遗留的 run 状态持久化、前端 code split 可顺手做。

---

## 2026-11-05 · M4 Web API + UI 完成（可用界面）

**目标**：从 CLI-only 推进到"打开浏览器就能建任务、看实时执行、切模型、下载产物"的完整交互。

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| REST API | `/api/v1`：health、projects、threads（创建/列表/详情/events/messages/artifacts）、run/recover/cancel、run 状态、LLM（info/providers/models/use/test）、artifact 下载 | `lofri/server/app.py` |
| SSE 实时流 | `/threads/{id}/stream`：按 `seq` 回放 + 0.4s 轮询增量 + `done` 事件；UI 用 EventSource 实时追加 | `lofri/server/app.py` |
| 服务端 Runner | `RunManager` 在 FastAPI 进程内启动后台 `WorkerSupervisor` 线程，复用同一持久化内核；run 状态可查 | `lofri/server/runs.py` |
| Web UI | Vue3 + Naive UI + vue-router：仪表盘、任务列表/新建、任务详情（时间线/步骤/消息/产物）、项目、模型；深浅主题 | `web/src/**` |
| 静态托管 | `lofri web` 启动 uvicorn，自动托管 `web/dist`；SPA 深链接回退；未构建时给出提示 | `lofri/cli.py` |
| 测试 | 新增 5 个 API 用例（health、project/thread、run 全流程、SSE、错误） | `tests/test_api.py` |

**实测证据（真实模型 + 真实 Web 流程）**

- 通过 API 创建项目/任务并 `POST /threads/{id}/run`（`opencode-go / deepseek-v4.1-flash`）：
  **COMPLETED（attempt=1，6 步，2083 tokens，1 个产物）**；
  产物 `ui-hello.txt` 内容 `hello from the Lofri web UI`。
- SSE 时间线可看到 `thread.created → scheduler.claimed → worker.started → step.started → llm.request → llm.usage → tool_call.result → thread.completed`。
- 截图：`docs/screenshots/dashboard.png`、`docs/screenshots/thread-detail.png`、`docs/screenshots/models.png`。
- 测试：**68 passed**（63 + 5 API）；ruff、mypy 全绿。

**联调中发现并修复**

- OpenCode Go 上游要求工具名 `^[a-zA-Z0-9_-]+$`，原 `fs.write` 被 400 拒绝 → 统一改为 `fs_write / fs_read / fs_list`，并在 `execute_tool` 保留旧名别名；测试与演示脚本同步更新。

**仍未完成（M3/M5）**

1. **审批 Gate 尚未实现**：UI 已有详情/时间线，但没有"待审批"卡片与暂停/恢复交互；这是 M3 的核心。
2. 无鉴权（仅本地 127.0.0.1 使用）；SSE 用 DB 轮询而非进程内事件总线（单机可接受）。
3. RunManager 状态在服务重启后丢失（线程本身可从 DB 恢复，但 UI 的 run 状态显示 idle）。
4. 前端 bundle 810KB（Naive UI 全量）；未做路由级 code split。
5. UI 暂不能设置 custom provider 的 base_url（只走环境变量/CLI）；无分页/搜索（任务列表最多 200）。
6. 多标签页/长任务大量事件时未做虚拟滚动。

**下一步（M3）**

- Policy Engine + 审批 Gate + `shell.exec`/`git` 工具 + local 沙箱；UI 加"待审批"卡片与审批记录。
- 然后 M5 场景模板（PR 预评审）与真实仓库演示。

---

## 2026-11-05 · M2.6 真实模型联调完成（本机 DSH / OpenCode Go）

**目标**：找到本机已有的 DeepSeek 大模型配置，并用它跑通真实模型 + 工具调用 + 持久执行。

**发现（只读，Key 未打印/未落盘）**

| 位置 | 内容 |
| --- | --- |
| `~/.dsh/profiles/desktop/cordis.patch.yml` | provider `opencode-go`、model `deepseek-v4.1-flash` |
| `~/.dsh/.credentials.yaml` → `refs` | `OPENCODE_GO_API_KEY`（与 `DEEPSEEK_API_KEY` 同值） |
| DSH `app.asar` 的 pi-ai provider 元数据 | OpenCode Go OpenAI 兼容端点 `https://opencode.ai/inference/go/v1`；必需请求头 `x-opencode-session` |
| `~/.opencode2dsh/agent-config.json.models.dev.json` | 80 个可选模型（deepseek-v4.1-flash / v4-pro / qwen3.8-flash / glm-5.3 …） |

**已完成**

| 交付 | 内容 |
| --- | --- |
| 新增厂商 | `opencode-go`（OpenAI 兼容、5 个模型、`x-opencode-session` 每客户端自动生成） |
| DSH 凭据桥 | 只读解析 `~/.dsh/.credentials.yaml` 的 refs；`LOFRI_DSH_CREDENTIALS=0` 可关闭；`llm info` 显示 `key_src=dsh` |
| 模型能力 | 注册表补 `deepseek-v4.1-flash`（1M ctx / 384k max / vision）等 |
| 配置持久化 | `~/.lofri/llm.json` 保存 `opencode-go/deepseek-v4.1-flash`；后续 `lofri run` 默认使用 |

**实测证据**

- `lofri llm test`：`reply=ok`，prompt=37 / completion=12，延迟 2250ms。
- 真实 Agent 任务（`lofri run`，deepseek-v4.1-flash）：6 步（3 次 LLM + fs_write / fs_read / finish），**2123 tokens**，attempt=1 直接 COMPLETED；产物 `agent-hello.txt` 内容为 `hello from deepseek-v4.1-flash`。
- 说明：LLM Key 仍只在父进程；Worker 子进程只走 `llm.chat` RPC。

**仍未完成（M3+）**

1. 网关返回 `cost=0`，`usage_ledger.usd` 仍为 0；厂商计费/价格映射未接。
2. `reasoning_content` 未持久化（本机 deepseek-v4.1-flash 多轮实测通过，但部分 DeepSeek 兼容实现要求回传）。
3. DSH 凭据桥是本机便利功能，非通用能力；其他机器仍需环境变量或 Key。
4. 真实模型 + 真实 `kill -9` 的联合故障测试待 M3 后补。
5. 未接流式输出；真实模型首 token 等待约 1~2s。

**下一步（M3）**

- 审批 Gate + Policy（能力位/路径/命令白名单）+ shell/git 工具 + local 沙箱；把"真实模型 + 真实崩溃 + 审批恢复"串成 v0.2 演示。

---

## 2026-11-05 · M2.5 厂商 / 模型可选项完成

**目标**：参考成熟 Agent 的模型入口，把"单一 OpenAI 兼容客户端"升级为可选的厂商 + 模型 + 协议 + 发现体系。

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| 厂商注册表 | 19 个厂商 + `custom` + `scripted`；每个厂商含协议、默认模型、base_url、Key 环境变量、文档链接、内置模型目录 | `lofri/llm/registry.py` |
| 协议适配 | OpenAI 兼容（`openai` SDK）、Anthropic 原生 Messages（`anthropic` SDK，消息/工具/usage 归一）、Azure OpenAI、Scripted | `lofri/llm/client.py` |
| 选择顺序 | 命令行 > 环境变量 > `~/.lofri/llm.json`（`lofri llm use`）> 厂商默认；Key 支持厂商标准 env 或 `LOFRI_LLM_API_KEY` | `registry.resolve_config` |
| 模型发现 | OpenAI 兼容 `GET /models`、Anthropic `GET /v1/models`；结果缓存 `<home>/models/<provider>.json`（24h，`--refresh` 强制） | `lofri/llm/discovery.py` |
| CLI | `llm providers / models / use / info / test`；`run` 支持 `--provider/--model` 覆盖 | `lofri/cli.py` |
| 文档 | 厂商矩阵、协议族、选择优先级、新增厂商步骤、限制 | `docs/llm-providers.md` |

**验证结果**

- 测试：**61 passed**（新增 registry 10 例、Anthropic 适配 1 例、discovery 3 例、CLI 厂商命令 1 例）；ruff、mypy 全绿。
- 冒烟：`llm providers` 列出 18+2 项；`llm models --provider deepseek` 输出模型能力表（无 Key 也可看目录）；`llm use ollama --model qwen2.5:14b` 写入偏好；`llm info` 正确解析；`llm test --provider scripted` 离线通过。

**仍未完成（M3+）**

1. **真实端点联调**：代码路径已就绪，但还没有用真实 Key 跑过任何厂商（需要用户提供端点/Key）。
2. 工具调用细节未按厂商调优：`tool_choice`、并行工具调用、流式（`assistant.delta`）、vision 输入均未接。
3. 模型元数据（ctx/max_out/tools/vision）为**提示性目录**，不是白名单；未接厂商计费/上下文自动探测。
4. `model_configs` 表仍未被 CLI/UI 使用（当前偏好是 JSON 文件）；多模型路由/fallback 未做。
5. Anthropic max_tokens 取注册表值（缺省 4096）；未做长输出分块。

**下一步（M3）**

- 审批 Gate + Policy（能力位/路径/命令白名单）+ shell/git 工具 + local 沙箱；这是接真实仓库前的安全底线。
- 之后 M4 REST/SSE、M5 Web UI；LLM 侧补流式与厂商能力探测。

---

## 2026-11-05 · M2 LLM 接入完成（Agent 循环跑通）

**目标**：让 Worker 真正调用大模型并通过工具改文件，同时保持 M1.5 的崩溃恢复语义。

**已完成**

| 交付 | 内容 | 文件 |
| --- | --- | --- |
| LLM 客户端 | 官方 `openai` SDK 封装（OpenAI 兼容：Ollama / vLLM / DeepSeek / OpenAI）；`ScriptedLLM` 离线确定性回放 | `lofri/llm/client.py` |
| Key 隔离 | Worker 子进程不持有 API Key：`llm.chat` 走父进程 RPC，父进程调用模型并记账 | `lofri/runner/supervisor.py` |
| Agent 循环 | Worker 内 ReAct：LLM → tool_calls → 工具执行 → 工具结果 → 下一轮；`finish` 工具收尾；`max_steps` 熔断 | `lofri/runner/worker_main.py` |
| 消息持久化 | `messages` 表保存模型可见历史；Worker 重启后从 DB 恢复上下文 | `lofri/store/repo_messages.py` |
| 断点续跑 | 崩溃后若已有 assistant tool_call 但无 tool 结果，恢复时先执行 pending 调用；LLM 步骤未完成则重做 | `worker_main.py` + `test_agent.py` |
| 工具 | `fs_read` / `fs_write` / `fs_list` / `finish`，父进程执行、路径 jail、写入记 artifact | `lofri/tools/runtime.py` |
| 记账 | `usage_ledger` 记录 prompt/completion tokens 与延迟；线程累计 `used_tokens` | `lofri/store/repo_usage.py` |
| CLI | `run` 默认 Agent 模式（`--fake` 回退）；新增 `lofri llm test`；`doctor` 显示 LLM 配置 | `lofri/cli.py` |

**验证结果**

- 测试：**46 passed**（新增 LLM 3 例、Agent 4 例）；ruff、mypy 全绿。
- `lofri demo`：scripted LLM + 真实子进程崩溃 → 恢复 → 重跑 → `fs_write` → `finish` → COMPLETED；事件含 `llm.request`、`llm.usage`、`tool_call.result`、`artifact.created`；tokens=82。
- 接真实端点方式（无需改代码）：

```bash
export LOFRI_LLM_BASE_URL=http://127.0.0.1:11434/v1   # Ollama
export LOFRI_LLM_MODEL=qwen2.5:14b
uv run lofri llm test
```

DeepSeek / vLLM / OpenAI 同理，只需改 `base_url` / `model` / `LOFRI_LLM_API_KEY`。

**仍未完成（M3+）**

1. **审批 Gate 与沙箱**：目前工具只有 fs 四件套，父进程执行；还没有 shell/git、策略白名单、审批暂停；这些是 M3。
2. 上下文裁剪/压缩（长对话会持续增长 `messages`）；prompt caching 未接。
3. `model_configs` 表尚未被 CLI 使用（当前走环境变量）；多模型路由未做。
4. REST/SSE 与 Web UI 未开始（M4/M5）。
5. `thread.completed` 仍与其他状态事件分两个事务；后续合并。
6. 流式输出（`assistant.delta`）未做；当前一次性返回。

**下一步（M3）**

- Policy Engine：能力位 + 路径/命令白名单；审批 Gate（暂停 Worker、等待人工批准、恢复）。
- 新增 `shell.exec` / `git` 工具，先 local 子进程沙箱（非安全边界），docker 后端随后。
- 为审批与拒绝路径补故障注入/恢复测试（等待审批时 Worker 退出、重启后恢复）。


---

## 2026-11-05 · M1.5 真实子进程 Worker 完成

**目标**：把执行单元从进程内 FakeRunner 换成真实子进程，验证"真实 kill -9 后可从检查点续跑"。

**已完成**

| 交付 | 内容 | 证据 |
| --- | --- | --- |
| Worker 子进程 | `python -m lofri.runner`，无数据库凭据、无租约，只通过 stdin/stdout JSONL RPC 与父进程交互 | `lofri/runner/worker_main.py` |
| RPC 协议 | `req/res/ping/pong/hello/bye` 帧；父进程是唯一 DB 写入者；每步 `step.begin/finish`、`artifact.write`、`thread.complete` 均走 RPC | `lofri/rpc/protocol.py` |
| 监督器 | 租约获取/续期、心跳 ping、失活超时杀进程、stderr 收集、worker.started/exited 事件 | `lofri/runner/supervisor.py` |
| 真实崩溃 | 子进程在指定步骤 `os._exit(9)`（无 cleanup/flush），父进程读到 exit code 9 → 线程保持 RUNNING → `recover --force` → 新进程从检查点续跑 | `tests/test_supervisor.py` |
| 挂死检测 | 子进程 `--hang-at` 停止响应；父进程超时后 kill，线程可恢复 | 同上 |
| CLI | `lofri run` 默认使用子进程 Worker（`--in-process` 回退 Fake）；`demo` 走真实子进程崩溃链路 | `lofri/cli.py` |

**验证结果**

- 测试：**39 passed**（新增 supervisor 3 例）；ruff、mypy 全绿。
- 演示（`uv run lofri demo`）事件时间线：
  `worker.started(pid)` → `step.started` → `worker.exited(exit_code=9)` → `step.interrupted` → `scheduler.recovered` → 新 `worker.started` → `step.finished` → `thread.completed`。
- 进程证据：崩溃进程 exit code 9，恢复后 attempt=2；`hello.txt` 仅由 worker 经父进程写入一次。

**M1.5 遗留项（后续状态）**

- ~~真实模型调用 / 工具循环 / usage 记账~~ → **已由 M2 解决**（见上）。
- 仍待后续：shell/git 工具与审批 Gate（M3）、REST/SSE 与 Web UI（M4/M5）、Windows 工具子进程需 Job Object 树杀（M3）。
- `complete()` 的 `thread.completed` 仍是第二个事务，待合并。

---

## 2026-11-05 · S0 骨架完成

**目标**：验证"持久内核 + 崩溃恢复"方向，拿到第一个可演示闭环。

**已完成**

| 里程碑 | 内容 | 状态 |
| --- | --- | --- |
| M0 基建 | `pyproject.toml`（uv）、ruff/mypy/pytest、CI 双平台（Ubuntu/Windows）、`AGENTS.md`、`docs/reuse-map.md` 依赖锁定 | ✅ |
| M1.1–M1.2 | SQLite WAL、迁移器（`PRAGMA user_version`）、12 张表、Repository 层（SQL 仅在 `lofri/store/`） | ✅ |
| M1.2 事件日志 | append-only、每线程 `seq` 严格递增、状态投影一致 | ✅ |
| M1.3 状态机 | 8 状态、合法迁移表、CAS 更新、非法迁移拒绝 | ✅ |
| M1.4 租约 | `leases` 表、TTL、单写者、线程租约 | ✅ |
| M1.7 恢复 | 过期/强制恢复：`running→interrupted`、`tool_calls→unknown`、`RUNNING→PENDING`（attempt 上限→FAILED） | ✅ |
| CLI | `init / project add / project ls / submit / run / recover / show / ls / doctor / demo` | ✅ |
| Fake Runner | 3 步脚本（llm→tool→llm）+ `--crash-after` 故障注入 | ✅ |
| 测试 | 36 个用例（迁移/ID/状态机/线程生命周期/崩溃恢复/CLI），ruff + mypy 全绿 | ✅ |

**可复现证据**

```bash
uv run lofri demo
# 1) submitted th_...
# 2) running; will crash after step 1
#    CRASHED: simulated crash at step 1 (attempt 1)
#    status after crash: RUNNING
# 3) recovering (force=True, simulating lease expiry)
#    status after recover: PENDING
# 4) resuming from the last checkpoint
#    final status: COMPLETED
# steps: #1 attempt=1 interrupted, #1..3 attempt=2 succeeded
```

**已知偏差 / 技术债（按优先级）**

1. 存储层目前是同步 `sqlite3` + RLock（S0 简化）；M1.5 起子进程 Worker 已落地，异步 API 层仍待接入（用 `to_thread` 包装）。
2. ~~Worker 仍是进程内 Fake Runner，尚未落地子进程 + stdio JSONL RPC + 心跳~~ **已由 M1.5 解决**（见上）。
3. ~~`heartbeat` 接口已存在但 Runner 未周期调用~~ **已由 M1.5 解决**（父进程 ping + 租约续期）。
4. 审批 Gate、工具注册表、真实模型调用、REST/SSE、Web UI 均未开始（M2–M5）。
5. `complete()` 的 `thread.completed` 事件在第二个事务写入；待合并为单事务（状态与事件原子）。

**下一步（M1.5）**

- Worker 子进程（`python -m lofri.runner`）+ stdin/stdout JSONL RPC + 超时 kill。
- 父子心跳（5s）+ 租约续期；真实 `kill -9` 后续跑集成测试。
- `lofri recover` 覆盖"进程被杀、租约未过期"的快速恢复路径（测试用短 TTL）。
- 迁移器补 `0002` 时验证幂等与降级拒绝。
