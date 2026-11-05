# 开发进度

> 以 `development_plan.md` 的里程碑为口径。每完成一个里程碑更新本文件，并在提交信息中引用。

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

**仍未完成（M2+）**

1. 真实模型调用：目前 Worker 仍是 3 步脚本，没有 LLM/工具循环；下一步接 `openai` SDK（父进程代理，Key 不进子进程）+ 工具注册表 + 审批 Gate。
2. REST/SSE API 与 Web UI 未开始。
3. 迁移器仍是同步执行；`thread.completed` 事件与状态变更尚未合并为单事务。
4. Windows 进程树只杀直接子进程；引入真实工具子进程（shell）后需要 Job Object。

**下一步（M2）**

- 父进程新增 `llm.chat` RPC 代理（`openai` SDK + `OPENAI_BASE_URL`/`LOFRI_MODEL`，Key 仅父进程可见）+ usage 记账。
- Worker 内实现 ReAct 循环：上下文构建 → 模型 → 工具提案 → 父进程 `tool.exec`（fs.read/write 起步）→ 循环/`finish`。
- 工具注册表 + 能力位/路径白名单；GUI/SSE 之后接。
- 用 cassette/假模型服务做确定性测试，真实模型只做夜间冒烟。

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
