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
- 全量 **172 passed**；ruff/mypy 全绿。

## 仍未完成

1. 端到端运行中 steer 的实际模型可见性测试（需要慢脚本/长任务）。
2. Main Session 完整工具集（eval/read/reply）。
3. Router tab SSE。
4. Approval 结构化表单。
5. 队列优先级。
