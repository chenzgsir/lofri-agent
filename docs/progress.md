# 开发进度

> 以 `development_plan.md` 的里程碑为口径。每完成一个里程碑更新本文件，并在提交信息中引用。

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

1. 存储层目前是同步 `sqlite3` + RLock（S0 简化）；M1.5 接入 asyncio 时用 `to_thread` 包装，后续再换单写者 actor。
2. Worker 仍是进程内 Fake Runner，**尚未**落地子进程 + stdio JSONL RPC + 心跳（M1.5 的关键交付）。
3. `heartbeat` 接口已存在但 Runner 未周期调用；真实 `kill -9` 测试待子进程化后覆盖。
4. 审批 Gate、工具注册表、真实模型调用、REST/SSE、Web UI 均未开始（M2–M5）。
5. `complete()` 的 `thread.completed` 事件在第二个事务写入；M1.5 合并为单事务（状态与事件原子）。

**下一步（M1.5）**

- Worker 子进程（`python -m lofri.runner`）+ stdin/stdout JSONL RPC + 超时 kill。
- 父子心跳（5s）+ 租约续期；真实 `kill -9` 后续跑集成测试。
- `lofri recover` 覆盖"进程被杀、租约未过期"的快速恢复路径（测试用短 TTL）。
- 迁移器补 `0002` 时验证幂等与降级拒绝。
