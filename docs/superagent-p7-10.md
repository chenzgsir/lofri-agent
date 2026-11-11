# P7.10 Worker Input Steer

**状态**：第一阶段完成（2026-11-11）

## 交付

### 父 → 子 steer RPC

- `WorkerSupervisor.steer(content)` 发送 `{"t":"steer","content":...}` 到 worker。
- `ChildSession.call` 在等待 RPC 响应时收集 steer 帧，不打断当前请求。
- worker 在每个 step 边界 `_drain_steers`：
  - 将 steer 通过 `message.append` RPC 持久化到 Thread；
  - 加入本地 messages，下一次 LLM 调用可见。
- `RunManager.steer(thread_id, content)` 仅在有 live supervisor 时成功。
- `_deliver_input` 优先 steer；没有 live run 时回退追加 message。

### 安全

- steer 只注入 user message，不直接执行工具。
- 仍受 Approval / sandbox / tool policy 约束。

## 验证

- `tests/test_steer.py`：
  - ChildSession 在响应前收集 steer 帧
  - 无 live run 时 `RunManager.steer` 返回 False
- `tests/test_steer_e2e.py`：
  - 12-step fake worker、每步 sleep
  - 运行中调用 `supervisor.steer`
  - Thread 中出现 `role=user` 的 steer message
- 全量 **173 passed**；ruff/mypy 全绿。

## 仍未完成

1. Main Session 完整工具集（eval/read/reply）。
2. Router tab SSE。
3. Approval 结构化表单。
4. 队列优先级。
5. Steer 只支持文本 user message，不支持取消/中断工具调用。
