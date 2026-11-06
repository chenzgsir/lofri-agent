# Audit / 证据导出

一条命令导出线程现场（JSONL，每行一个 thread）：

```bash
uv run lofri audit export -o audit.jsonl
uv run lofri audit export --thread th_xxx -o thread.jsonl
```

导出内容：

| 字段 | 内容 |
| --- | --- |
| `thread` | 状态、目标、tokens、时间、错误 |
| `events` | 完整事件流（seq/type/actor/step/payload） |
| `steps` | 步骤与 attempt/status |
| `tool_calls` | 工具名/参数/结果/风险/审批关联 |
| `approvals` | 审批请求、决定人、原因 |
| `artifacts` | 产物路径/大小 |
| `messages` | 模型消息（含 tool_calls） |

数据来自 SQLite 快照读取，不修改运行中的线程。

## 备份 / 恢复

```bash
# 一致性备份（VACUUM INTO）
uv run lofri backup -o lofri-backup.db --force

# 恢复（必须在服务停止时）
# 1. 停 lofri web / 所有 worker
# 2. 备份当前库
# 3. 用备份文件替换 LOFRI_HOME/lofri.db，删除 -wal/-shm
```

恢复后事件/步骤/产物引用保持一致；迁移版本不回退。

## 注意

- audit 文件可能包含命令、路径、工具参数，按敏感数据处理。
- 不含 LLM API Key（Key 只在父进程环境/凭据桥，不落库）。
