# P7.1 Router / Main Session 内核

**状态**：第一阶段完成（2026-11-10）

## 目标

按 DSH Superagent 的 Main Session / Router 分层，先建立：

- 持久 Main Session
- Candidate 队列
- RouteDecision
- Effect 队列
- Ticket Input

这一步先建内核，不切换 webhook 主链路。

## 已交付

### Schema v5（`0005_router_core.sql`）

| 表 | 用途 |
| --- | --- |
| `sa_main_sessions` | 持久 Main Session |
| `sa_main_messages` | 主会话消息 / candidate 卡 / route 记录 |
| `sa_candidates` | 待 Router 决策的候选队列，唯一 trigger |
| `sa_route_decisions` | accept / attach / stop / ignore 决策 |
| `sa_effects` | pending/running/done/failed 的持久副作用队列 |
| `sa_inputs` | Ticket → Assignment 的输入投递 |

### RouterEngine

文件：[lofri/superagent/router.py](lofri/superagent/router.py)

- `ensure_main_session()` / `main_session()`
- `enqueue_candidate(trigger_id)`（按 trigger 幂等）
- `candidate_card()`
- `deliver_candidate()`（queued → delivered，设置 deadline）
- `route(candidate_id, kind, ...)`
  - 当前支持 `accept` / `ignore` / `stop`
  - `accept` 复用现有 SuperagentService 创建 Ticket
- `route_batch()`：每项独立，失败不阻塞其他项
- `enqueue_effect()` / `due_effects()`
- `create_input()`

### API

```http
GET  /api/v1/superagent/router
GET  /api/v1/superagent/candidates?state=
POST /api/v1/superagent/candidates
POST /api/v1/superagent/candidates/{id}/deliver
GET  /api/v1/superagent/route-decisions
POST /api/v1/superagent/router/route
```

## 验证

- `tests/test_router.py`：4 passed
  - Main Session 幂等
  - candidate 入队 / 重复 / 投递 / accept
  - ignore / batch
  - effect queue / input
- `tests/test_api.py::test_router_api`：API 全链路
- 全量 **156 passed**；ruff/mypy 全绿

## 明确未完成（下一阶段）

1. **Webhook 仍然走旧的 `SuperagentService` 同步路径**；Router 尚未接管 intake。
2. 没有真正的 **LLM Main Session**；RouterEngine 目前由 API/测试驱动，不是持久 Router Session 自主决策。
3. `attach` 尚未实现。
4. Effect 只有存储，没有 **Passes + handler** 执行。
5. `sa_inputs` 尚未投递给 Executor。
6. Panel 没有 Router tab。

## 下一阶段 P7.2

### 已完成（P7.2a）

1. Webhook 改为 `enqueue_candidate` → `auto_route`，不再直接 evaluate/create ticket。
2. `auto_route` 记录 `sa_route_decisions`；候选状态由 Router 管理。
3. `attach`：Router 将 Trigger 作为 `sa_inputs` 投递到已有 Ticket；ended Ticket 会 resume。
4. Router API 已可用；webhook 测试断言 route decision 与 Main Session。

### 仍未完成

1. 真正的 LLM Main Session 自主决策；当前 `auto_route` 仍复用 Eval gate/LLM assessor。
2. Effect handler：launch/delivery/relay 尚未执行。
3. Input 尚未投递给 Executor。
4. Panel Router tab。
5. Main Session 独立 Thread role / Router prompt / 工具集。

### 下一阶段 P7.3

1. Main Session 独立 role（复用 Thread + Router preset/tools）。
2. Effects 执行循环（Passes）。
3. Input delivery + worker wake。
4. Panel Router tab。
