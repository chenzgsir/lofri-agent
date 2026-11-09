# P6 — Source/Policy 配置与最终验收

**状态**：完成（2026-11-09）

## 交付

### Source 配置 API + UI

- `POST /api/v1/superagent/sources`
  - kind / name / config
  - allowlist、bots、admission
- Source tab 新增“新建 Source”弹窗：
  - repo、executor project、worktree root
  - allowlist（逗号分隔）
  - 未列出用户是否按 inferred 候选处理
- Source 列表展示 config 与 allowlist。

### Policy 配置 API + UI

- `PUT /api/v1/superagent/policy`
  - 发布新 Policy 版本（mode + rules）
  - 自动把各 Source 的 allowlist/bots/admission 复制到新版本
- Settings tab 新增：
  - mode: off / observe / auto
  - rules JSON 编辑
  - 发布新 Policy

### 本机真实签名 webhook 验收

实际执行：

1. `POST /superagent/sources` 创建 `acceptance/github`。
2. 发送 HMAC 签名的 `issues` webhook 到 `/webhooks/github`。
3. 返回 202，并产生：
   - Thread `sat_01M6Z529Z640FJ31H60NEPBKPN`
   - Ticket `tkt_01M6Z529Z7PXJNSS1520MNSTNT`（stage `working`）
   - Assignment `asg_01M6Z529Z7E1HXEGA20MQ2N3P5`（running）
   - Executor Thread `th_01M6Z529Z7NK9J9C0QD4X5YTVQ`
4. Channel 回执为 dry-run。

## 验收截图

![Superagent acceptance](./screenshots/superagent-acceptance.png)

## 验证

- `pnpm build` 成功
- 全量 **147 passed**
- ruff / mypy 全绿
- 服务：schema v4

## 已知限制

1. GitHub 真实公网 webhook 需要公网可达地址；本轮使用**本机签名 webhook** 做端到端验收。
2. PR/CI 生命周期尚未完整建模；`ready` 仍直接完成 Ticket。
3. Recover 不自动重跑，需人工 retry。
4. Assessment 是关键词规则，不是 LLM 研判。
5. Source/Policy 编辑仅基础字段；没有 membership sync / admission table 编辑器。
