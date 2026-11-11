# 产品验证报告（模拟用户）

**日期**：2026-11-11  
**代码**：`9e14506`（P7.19）  
**环境**：Windows / Python 3.12 / schema v6 / `LOFRI_HOME=.ui-home`  
**LLM**：opencode-go / deepseek-v4.1-flash  
**服务**：<http://127.0.0.1:8420>

## 1. 质量门

| 检查 | 结果 |
| --- | --- |
| `ruff check .` | PASS |
| `mypy lofri` | PASS |
| `pytest -q` | **180 passed** |
| `lofri selfcheck`（`.ui-home`） | 全部 PASS（database/journal/llm/sandbox/mcp/webhook/ui） |
| `cd web && pnpm build` | PASS |
| UI 路由 `/`、`/threads`、`/approvals`、`/superagent`、`/review`、`/projects`、`/models` | 200 |

## 2. CLI 持久执行 / 崩溃恢复

`lofri demo`（隔离 home）通过：

- Worker 第一步被硬退出（exit 9）
- `scheduler.recovered` → PENDING → 新 Worker 续跑
- 最终 `COMPLETED`
- 产物 `hello.txt` 23 bytes

## 3. Web Thread 路径

API 新建 Thread 并运行：

- Thread：`th_01M74SCXC63SYQSD2VQWSKM488`
- 6 steps / 4,866 tokens
- `COMPLETED`
- 产物 `validation/web-thread.txt` = `web ok`

## 4. Superagent 完整链路

### 输入

- Project：`product-validation`
- Source：`validation/self`（allowlist alice，candidate_priority=5）
- 签名 webhook delivery `validation-101`

### 结果

- HTTP 202 / 6.66s
- Candidate priority=5，effective=5
- Main Session route **accept**，reason 明确
- Ticket：`tkt_01M74RYSKKYNXE7T71JD56DJJN`
- Assignment → Executor Thread：
  - `asg_01M74RYSQX9ZKQYCQD6E2AJW6R`
  - `th_01M74RYSQZVZRF69TJM04E6REW`
- 后台 PassRunner 自动 launch
- 3 次安全审批（`od` / `python repr` / stat+git log），均人工确认
- 26 steps / 53,693 tokens → `COMPLETED`
- Report `ready` → Ticket 曾达到 `ended/ended/completed`
- **重复投递复现**：再次投递同一 delivery 会 reopen 该 Ticket 并新建 Assignment（第二个 running Assignment + WAITING_APPROVAL）
- **修复后 live 复验**：`duplicate=True`，Ticket 保持 ended，无新 Assignment
- 为清理验证现场，最终对该 Ticket 执行 stop（`ended/ended/stopped`）；原始 completed 证据仍保留在报告/事件中
- Main Session 收到 `Worker report ready: COMPLETED`（relay）

### 产物

- 期望：`docs/validation-smoke.md` = `validation ok` ✅
- **缺陷**：worktree 根目录也出现了 `validation-smoke.md`，内容相同 ❌

## 5. Router / SSE

- SSE `/api/v1/superagent/stream` 首帧 `event: router`，5 秒约 55KB
- Router messages 28 / candidates 5 / route decisions 5
- Route decisions 全部 accept
- Candidate 卡片带 `priority` 与 `effective_priority`

## 6. 幂等与安全

- 重复 webhook `validation-101`：202 / 0.0097s
  - 返回同一 Ticket
  - **首次发现缺陷**：重复 delivery 会把已结束 Ticket **resume** 并新建 Assignment（live 复现：同一 Ticket 出现第二个 running Assignment + WAITING_APPROVAL）
  - **已修复**：`ingest_trigger` 的 `created=False` 直接纯读返回，不 resume / 不 assign
  - **修复后 live 复验**：202 / 0.009s，`duplicate=True`，无新 Assignment
  - 回归测试：`test_duplicate_delivery_does_not_resume_ended_ticket`
- 错误签名 webhook：**401**
- Approval destructive 需 `ack_destructive`（自动化测试覆盖）
- `lofri audit export`：54 threads / 3.7MB
- `lofri backup`：4.9MB
- `lofri sandbox`：docker available / os unavailable / local warning

## 7. 验收发现

| 级别 | 发现 | 说明 |
| --- | --- | --- |
| **P1（已修复）** | 重复 webhook 会 reopen 已结束 Ticket 并新建 Assignment | 同一 delivery 第二次投递时，Ticket 从 `ended/completed` 变回 `open/working`，新增 running Assignment。已改为纯读幂等返回，并加回归测试。 |
| P2 | Worker 生成额外根目录 `validation-smoke.md` | 明确要求只写 `docs/`；Ticket 仍被判 completed。需要产物校验或更严格 prompt。 |
| P3 | 只读 shell 验证触发 3 次审批 | `od` / `python -c` / `stat+git log` 被标 `unknown`；可增加 read-only 分类或鼓励 fs_read。 |
| P3 | SSE 全量消息快照 | 当前 55KB；消息增长后应改增量/分页。 |
| P3 | 浏览器截图不可用 | headless Chrome `--headless=new` 参数限制；`--headless` 可正常截图，UI 已验证。 |
| P3 | 旧验收文档过期 | 已更新为 schema v6 / 180 tests / LLM Main Session。 |

## 8. 结论

核心产品闭环已验证通过：

```text
Source → Candidate → Main Session → Ticket → Assignment
  → Effect → Executor → Approval → Report → Ticket ended
  → Router/SSE 可观测
```

主链路可用，但产物完整性（P2）和审批体验（P3）仍需修复；不建议把当前版本标为“无保留生产可用”。

## 9. 证据路径

- UI 截图：`docs/screenshots/product-validation-dashboard.png`、`product-validation-threads.png`、`product-validation-approvals.png`
- Webhook 请求/响应：`.ui-home/product-validation/webhook*.json`
- Worktree：`.ui-home/product-validation/worktrees/tkt_01M74RYS.../`
- Audit：`.ui-home/product-validation/audit.jsonl`
- Backup：`.ui-home/product-validation/backup.db`
- SSE：`.ui-home/product-validation/router-sse.txt`
