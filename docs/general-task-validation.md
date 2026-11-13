# 通用任务验证报告（模拟用户）

**日期**：2026-11-13  
**代码**：`3c09dd6` + 本轮修复  
**环境**：Windows / schema v6 / `general-validation` 项目  
**LLM**：opencode-go / deepseek-v4.1-flash  
**质量门**：193 tests / ruff / mypy 全绿

## 1. 编码任务 T1

目标：`general_tasks` 包（stats/cli/tests）+ 运行 pytest。

| 指标 | 结果 |
| --- | --- |
| Thread | `th_01M799ZH92TS9VCKXB8ZQDX8FQ` |
| 状态 | COMPLETED |
| 步数 / tokens | 35 steps / 39,531 |
| 审批 | 6 次（`python -m pytest` 等） |
| 独立复跑 | 15 tests passed；mean/median 正确 |

**问题**：workspace 根目录出现 `cli.py`、`stats.py`、`test_general_tasks.py`、`__init__.py` 的重复副本；目标只要求 `general_tasks/` 与 `tests/`。

## 2. 研究任务 T2

目标：读取 `sources/*.md`，产出 600+ words、5 节、引用来源的研究报告。

| 指标 | 结果 |
| --- | --- |
| Thread | `th_01M79A7MMJ1SHD4Z4GTRQR3M3F` |
| 状态 | COMPLETED |
| 步数 / tokens | 21 steps / 88,147 |
| 产物 | `docs/research-validation.md` = 1,446 words / 5 sections / 14 处 `sources/` 引用 |

**质量**：结构、引用、内容可用。

**问题**：根目录也出现 `research-validation.md`，`docs/` 下才是目标位置。

## 3. 文稿任务 T3

目标：1200+ words 产品 brief；与 T2 并发运行，观察子会话/共享 workspace。

| 指标 | 结果 |
| --- | --- |
| Thread | `th_01M79A7P9NBR070FD6SNJAYM85` |
| 状态（旧逻辑） | **FAILED（max steps exceeded 20）** |
| 新逻辑验证 | budget smoke：SUSPENDED → resume → COMPLETED |
| 步数 / tokens | 21 steps / 93,623 |
| 产物 | `docs/product-brief.md` = 1,750 words，结构完整 |
| 根目录副本 | `product-brief.md` 也存在 |

**关键问题**：文档已经写完，但 step budget 耗尽后 Thread 被标 FAILED，没有 finish；用户看到失败，实际产物可用。**现已改为 SUSPENDED**，允许 resume；live budget smoke 验证通过。

## 4. PPT 任务 T4

目标：5 页 `.pptx`。

| 指标 | 结果 |
| --- | --- |
| 旧 Thread | `th_01M79AC9JR7GQ7CT6MM83D6J8D` FAILED |
| provision Thread | `th_01M79DMGGVT0ZF3P7W7JKSQ3AP`：40 steps / 187k，5 slides |
| **新 Office 工具** | `th_01M79F6KQ964HEB7Z9WNDQC0AE`：6 steps / 6,966 tokens / 0 审批 / 5 slides |
| **项目 env 隔离** | `th_01M79GJZS7KJSVFC9R50SVXQ97`：6 steps / 6,570 tokens / 3 slides；env=`<HOME>/envs/general-validation` |
| DOCX（项目 env） | `th_01M79P5K...`：6 steps / 6,448 tokens / 36,669 bytes |
| XLSX（项目 env） | `th_01M79P7E...`：4 steps / 4,167 tokens / 4,882 bytes |
| shell env | `python -c "print(sys.prefix)"` → `<HOME>/envs/general-validation` |
| 产物 | 隔离 workspace 下 `slides/env2-deck.pptx`；项目 workspace 不存在该文件 |

## 5. 子会话管理

- T2 与 T3 同时 RUNNING，同一 `general-validation` 项目、同一 workspace。
- 两个 Thread 各自独立状态/步骤/审批；**没有独立 workspace 隔离**。
- 隔离：**未做默认隔离**；审计事件已覆盖 Web Thread；共享 workspace 仍是已知限制。
- Superagent 的 Executor 使用 per-ticket worktree，隔离性更好。

## 6. 路由

Source：`routing/self`（`auto_assign=false`）。

- 两个 issue webhook：202 / 2 tickets / 2 accept decisions / 0 assignments。
- follow-up comment：`follow_up=true`，复用同一 Ticket，未创建第二个 ticket。
- **修复前**：follow-up 只 resume，没有写入 `sa_inputs`，Worker 看不到补充内容。
- **修复后**：follow-up 写入 input；Assignment launch 时自动排队 delivery effect。
- **live 复验**：routing-204 comment → `follow_up=true`，`sa_inputs` 1 条，body=`Follow-up: include the new acceptance note.`，`delivered_at=None`（auto_assign=false，无 Assignment）。
- stop：Ticket `ended/stopped`。
- candidate priority：Source 配置 3，队列可见；Main Session route 正常。

## 7. 看门狗

隔离 home 测试：

```text
worker inactive for more than 0.5s
status_after_timeout: RUNNING
recover(force=True): ['th_...']
status_after_recover: PENDING
```

- 超时杀 Worker、保留 RUNNING/lease、recover 回 PENDING 均正常。
- Web `RunManager` 不自动 recover，需要人工 retry/recover。

## 8. 结论

| 能力 | 结果 |
| --- | --- |
| 中期编码 | 可用但有 root duplicate + 审批摩擦 |
| 研究 | 可用，质量好，但产物位置重复 |
| 文稿 | 内容可用，但 budget 耗尽被标 FAILED |
| PPT/Office | **不可用**（无依赖/工具） |
| 子会话 | 独立状态，但共享 workspace |
| 路由 | 多候选/ follow-up / stop 可用；follow-up input 已修复并 live 验证 |
| 看门狗 | timeout/recover 可用；Web 不自动恢复 |

## 8.1 核心发现

1. **max steps 失败但产物完成**：T3 已写出 1,750 words 文档，仍被标 FAILED；现已改为 **SUSPENDED + 可 resume**，不再直接失败。
2. **Office 任务不可用**：T4 无 `.pptx`，worker 反复尝试 pip install；应给模型明确能力边界或内置 Office 工具。
3. **共享 workspace**：T2/T3 并发同项目，都写 root duplicate；现已新增 Web Thread `workspace.audit` 事件，但**没有强制 per-thread 隔离**（共享代码工作区是产品设计，强制隔离会破坏编码任务）。
4. **审批摩擦**：T1 6 次、T4 8 次审批；新增项目级 `allowed_commands`（opt-in），例如 `python -m pytest` 可免审批。
5. **follow-up input**：已修复，auto_assign=false 时 input 保留待后续 Assignment delivery。
6. **看门狗**：timeout → RUNNING → recover→PENDING；Web 新增 15s recovery runner，自动 recover 过期 lease 并重新启动。

## 8.2 本轮修复（2–5）

| 项 | 实现 | 验证 |
| --- | --- | --- |
| 2 max steps | `thread.suspend` RPC；Worker 预算耗尽 → SUSPENDED；RunManager 可 resume | budget smoke：1 step → SUSPENDED；resume → COMPLETED / `budget ok` |
| 3 workspace | 所有 Web Thread 完成时写 `workspace.audit` 事件；生成目录过滤；不做默认隔离 | 事件 `workspace.audit` 可见 |
| 4 approval | 项目策略 `allowed_commands`；CLI `project set --allow-command` | `evaluate` 测试：pytest 免审批，组合命令不放行 |
| 5 watchdog | `recovery_runner` 每 15s `recover(force=False)` 并重启 recovered Thread | timeout/recover 单元 + live 恢复 |

**说明**：3 没有做默认 per-thread workspace 隔离；共享代码工作区是产品设计，强制隔离会让简单编码任务复杂化。当前选择是**审计 + 明确限制**，隔离应做成 opt-in。

## 8.3 Capability preflight + auto provisioning 验证

| 任务 | preflight 结果 | 实际 |
| --- | --- | --- |
| 简单 `docs/preflight-simple.md` | fast / 12 steps | `th_01M79CZ...` COMPLETED，8 steps / 7,790 tokens，artifact 正确 |
| 复杂 multi-file package | deep / 40 steps | T1 运行于 preflight 之前；用其 goal 验证 plan 为 deep/40，实际 35 steps / 15 tests passed |
| PPT 新任务 | run + `slides_create` | **6 steps / 6,966 tokens / 0 审批 / 5 slides** |
| PPT 旧任务 | provision + 脚本 | 40 steps / 187k，作为成本对照 |

- lock：`lofri/capabilities/office/uv.lock`（universal lock，uv 选择平台 wheel/hash）；
- 项目策略 `allowed_provisioning` 限制直接能力包；
- 专用 Office 工具把 PPT 从 40 steps 降到 6 steps；
- 默认 workspace 隔离 + project env 已生效，项目目录未被污染。

## 9. 建议优先级

1. **P1**：PPT/DOCX/XLSX 工具或文档转换能力；至少给模型明确的“不支持”提示，避免 pip install 循环。
2. **P1**：文档/长任务在 max steps 耗尽时，若产物已存在，应标记 `SUSPENDED/NEEDS_REVIEW` 或允许续跑，不能直接 FAILED。
3. **P2**：Web Thread 也做 workspace 审计；至少报告 unexpected files。
4. **P2**：同一 project 的并发 Thread 使用独立 workspace 或锁；避免共享目录污染。
5. **P3**：测试/lint 命令审批体验；可增加项目级“允许命令”策略。

## 10. 证据

- T1/T2/T3/T4 Thread ID 见上
- 产物：`.ui-home/general-validation/workspace/`
- 路由：`.ui-home/routing-validation/`
- 看门狗：`.ui-home/watchdog-validation/`
