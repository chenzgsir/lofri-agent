# P7.3 LLM Main Session

**状态**：第一阶段完成（2026-11-10）

## 交付

### MainSession

文件：[lofri/superagent/main_session.py](lofri/superagent/main_session.py)

- 持久 Main Session 消息：`sa_main_sessions` + `sa_main_messages`
- 输入：候选卡（candidate、trigger、thread、existing_tickets）
- 输出：`route` 工具调用
- 工具语义：`accept / attach / stop / ignore`
- 循环：
  1. 读取 queued candidates
  2. 显式 candidate：投递 + LLM route
  3. 推断 candidate：不走 LLM 直接 `auto_route`（安全 Eval）
  4. LLM 失败/无有效 route：回退 `auto_route`
- 每次决策持久化 assistant/tool 消息 + route decision

### 接线

- Webhook 新请求：`RouterEngine.enqueue_candidate` → `MainSession.decide_candidate`
- 显式 candidate 由 Main Session 的 `route` 工具决定
- 推断 candidate 仍走 Eval gate / LLM assessor
- API `POST /superagent/router/run` 可手动跑一次 Main Session

## 验证

- `tests/test_main_session.py`：2 passed
  - fake LLM 返回 route accept → Ticket + route decision + assistant/tool 消息
  - 无 LLM 回退 auto_route
- 全量 **159 passed**；ruff/mypy 全绿

## 仍未完成

1. Main Session 还没有完整 DSH 工具集（`orchestrator_eval*`、`orchestrator_read`、`orchestrator_reply` 等）。
2. Effect 执行循环（launch/delivery/relay）尚未实现。
3. `sa_inputs` 尚未投递给 Executor。
4. Main Session 不是独立 Thread role，仍是 service 内 Agent 循环。
5. Panel 无 Router tab。
