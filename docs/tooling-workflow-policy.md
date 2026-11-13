# 工具与工作流预研策略（Q1）

**结论**：“工欲善其事，必先利其器”方向正确，但不能对所有任务强制前置研究；应采用**按任务复杂度/能力不确定性分级**的 preflight，简单任务走快速路径。

## 1. 什么时候“先利其器”

三个级别：

### Fast path（默认）

适用：已有能力、清晰路径、低风险的任务。

- 不增加 preflight 阶段。
- 只用现有工具清单/缓存能力做一次隐式检查。
- 直接进入 Executor。

这是防止“简单任务复杂化”的关键。

### Standard path（轻量检查）

适用：新任务类型、产物类型不确定、可能需要新工具。

- 同一 Session 内 1 步能力检查：
  - 需要什么产物（代码/文档/PPT/数据）；
  - 现有工具/依赖/权限是否满足；
  - 缺失时选择 fallback / ask / fail fast。
- 不生成独立研究任务，不重建整个工作流。

### Deep path（独立预研）

适用：复杂/长期/高风险/多阶段任务，或明确能力缺口。

- 独立、**有预算和交付物**的 tooling/preflight 子任务：
  - 输出 capability report（工具、版本、网络、权限、限制）；
  - 输出 provisioning plan / fallback plan；
  - 通过审批后再进入主任务。
- 不能无限 meta-work；必须有 token/step 上限和终止条件。

## 2. 判断依据

| 信号 | 快速路径 | 深路径 |
| --- | --- | --- |
| 任务类型已识别 | ✅ | |
| 工具/依赖已就绪 | ✅ | |
| 产物格式标准 | ✅ | |
| 新 artifact 类型（PPT/Office） | | ✅ |
| 最近同类任务失败/loop | | ✅ |
| 高风险/外部写/安装依赖 | | ✅ |
| 多阶段、长周期 | | ✅ |

## 3. 何时优化现有工作流

不要每个任务都重构；在以下时机优化：

1. **失败信号触发**：max steps、产物缺失、工具错误、审批 loop（T3/T4 就是例子）。
2. **新任务类别首次进入**：如 PPT/Office、研究型任务。
3. **能力/依赖变更后**：新包、新模型、新 sandbox。
4. **周期性回顾**：按周/月看 tool error rate、steps/tokens、approval 次数。
5. **架构变更前**：Router/Executor 边界调整。

## 4. Lofri 落地建议

- 增加 **capability registry**（工具、依赖、可用性、限制）和缓存能力 profile。
- Main Session 在路由/accept 前做 **capability preflight**，但只对 Standard/Deep 路径启用。
- 缺失工具时：
  - 可选：项目级安装（需审批）；
  - 否则 fail fast，明确说“不支持”，禁止 Worker 自行 pip install 循环。
- 预研本身作为独立任务，产物是“能力报告/工具脚本”，不是直接执行主任务。
- 主任务仍由 Executor 执行；不要把 preflight 结果变成实现计划。

## 4.1 已实现的 preflight

```text
preflight_task(goal)
  ├─ fast     : general/code + tools available → run, 12 steps
  ├─ standard : research/docx/pptx → run 或 block, 24 steps
  └─ deep     : multi-file/complex → run, 40 steps
```

- API：`POST /api/v1/preflight {goal}`
- CLI：`uv run lofri preflight "<goal>"`
- RunManager：创建 run 前执行 preflight；缺能力直接 400，不启动 Worker；
- 复杂任务自动提高 recommended max steps；
- 每次 preflight 写 `preflight` 事件。

### 验证结果

| 简单：create `docs/preflight-simple.md` | `fast`, 12 steps | 实际运行 preflight 后 COMPLETED，8 steps / 7.8k |
| 复杂：T1 multi-file package | `deep`, 40 steps | T1 运行于 preflight 之前；用其 goal 验证 plan 为 deep/40，实际 35 steps / 15 tests passed |
| 新任务：5-slide pptx | `standard`, `action=block`, missing `python-pptx` | 实际运行 preflight 后 400，0 steps，无 Worker 启动，fallback=Markdown/HTML |


## 5. 反例

T4 PPT：

```text
用户要 pptx
→ 环境无 python-pptx
→ Worker 反复 pip install / 审批
→ max steps 失败
```

正确流程：

```text
capability check: pptx 不可用
→ 选择 fallback（Markdown/HTML）
   或请求安装（审批）
   或 fail fast 说明限制
→ 再分配任务
```

这样既不把简单任务复杂化，也避免“工具缺失时盲目试错”。
