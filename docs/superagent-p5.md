# P5 — Superagent Panel

**状态**：完成（2026-11-09）

## 交付

- 新页面 `/superagent`：`web/src/views/Superagent.vue`
- 导航新增 **Superagent** 一级入口；原“任务”改名为 **Sessions**（Executor Session 调试入口）。
- Tabs：
  - **Overview**：Open Tickets / 需要人 / Open Attention / Sources；待处理 Ticket + 待回答问题
  - **Source**：Source 列表与 config
  - **Trigger**：SA Thread 列表 + Triggers + Evals
  - **Eval**：最近 Decisions
  - **Execution**：Ticket 表格、详情、Assignment、Attention 回答、retry/stop
  - **Settings**：当前 Policy、Sources
- Panel 直接使用 P4 API：
  - `/superagent/sources|tickets|threads|evals|attentions|policy`
  - `/tickets/{id}/retry|stop`、`/attentions/{id}/answer`

## 验收截图

![Superagent Panel](./screenshots/superagent-panel.png)

真实运行页面显示：
- 1 个 Open Ticket，stage `person/answer`
- 1 个 Open Attention
- 1 个 Source
- Ticket 操作：详情 / 重试 / 停止
- Attention 回答入口

## 验证

- `pnpm build` 成功（Vite 2691 modules）
- Chromium headless 实际渲染 `/superagent` 并截图
- 后端新增只读 API 测试；全量 **146 passed**
- ruff/mypy 全绿；服务 `schema v4`

## 边界

1. Panel 目前只读 + ticket 操作；没有 Source 新建/Policy 编辑 UI。
2. Trigger/Eval 是只读列表；没有手动 re-evaluate。
3. Attention 回答使用单个输入框；结构化表单留到后续。
4. 旧 Sessions 页面保留，作为 Executor 调试入口。

## 下一步（P6 / 收尾）

- Source 配置 UI（GitHub repo/project/worktree）
- Policy 编辑与 accept mode 切换
- 真实 GitHub 端到端演练
- 最终验收文档与演示脚本
