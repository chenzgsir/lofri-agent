# Lofri

**Local-first, durable agent runtime.** 本地优先、可断点续跑、可审计的 Agent 运行时。

> 当前状态：**S0 + M1.5 + M2**。已可运行：SQLite 事件日志、线程状态机、租约与恢复、CLI、真实子进程 Worker（JSONL RPC + 心跳）、**LLM Agent 循环（OpenAI 兼容 + 工具调用 + 断点续跑）**。
> 设计文档：[design_proposal.md](./design_proposal.md) ｜ 开发计划：[development_plan.md](./development_plan.md) ｜ 复用地图：[docs/reuse-map.md](./docs/reuse-map.md) ｜ 进度：[docs/progress.md](./docs/progress.md)

## 快速开始

```bash
# 需要 Python 3.12+ 与 uv
uv sync

# 初始化数据目录（默认 ~/.lofri，可用 LOFRI_HOME 覆盖）
uv run lofri init

# 一键演示：提交任务 → 子进程 Worker 硬退出（kill -9）→ 恢复 → 新 Worker 续跑完成
uv run lofri demo

# 查看任务与事件
uv run lofri ls
uv run lofri show <thread-id>
```

`demo` 会创建一个临时工作区，用 scripted LLM 演示"Agent 调工具写文件 + 子进程被杀 + 恢复续跑"。

## 接入 LLM

只需 OpenAI 兼容端点，Key 只在父进程（Worker 子进程拿不到）：

```bash
# Ollama（本机）
export LOFRI_LLM_BASE_URL=http://127.0.0.1:11434/v1
export LOFRI_LLM_MODEL=qwen2.5:14b
uv run lofri llm test          # 验证连通性

# vLLM / DeepSeek / OpenAI 同理：
# export LOFRI_LLM_BASE_URL=https://api.deepseek.com/v1
# export LOFRI_LLM_MODEL=deepseek-chat
# export LOFRI_LLM_API_KEY=sk-...

uv run lofri project add demo --path .
uv run lofri submit "写一个 hello.txt" --project demo
uv run lofri run <thread-id>
```

## 常用命令

| 命令 | 说明 |
| --- | --- |
| `lofri init` | 初始化数据库与数据目录（自动迁移） |
| `lofri project add <name> --path <dir>` | 创建项目（工作目录） |
| `lofri project ls` | 项目列表 |
| `lofri submit <title> --project <name> [--input <text>]` | 提交任务（Thread） |
| `lofri run <thread-id> [--max-steps N] [--crash-after N]` | LLM Agent 循环；`--crash-after` 让 Worker 真实硬退出；`--fake` 回退 3 步假 Worker |
| `lofri llm test` | 验证 OpenAI 兼容端点（连通性、模型名、token 用量） |
| `lofri recover [--force]` | 恢复过期租约，把 RUNNING 线程归位 |
| `lofri show <thread-id> [--events N]` | 查看状态、步骤与事件 |
| `lofri ls [--status S]` | 任务列表 |
| `lofri doctor` | 自检：数据库、WAL、表、数据目录 |
| `lofri demo` | 端到端演示（含崩溃→恢复→续跑） |

## 开发

```bash
uv run ruff check .
uv run mypy lofri
uv run pytest
```

- 代码边界：业务层不直接写 SQL；SQL 只出现在 `lofri/store/`。
- 复用优先：新增依赖或自研模块前，先对照 [docs/reuse-map.md](./docs/reuse-map.md)（G6 复用审计）。
- 持久化/并发改动必须有故障注入测试（`tests/test_recovery.py` 是模板）。

## 目录

```
lofri/
  cli.py                # typer CLI（init/project/submit/run/recover/show/ls/doctor/demo）
  config.py             # pydantic-settings（LOFRI_*）
  ids.py timeutil.py    # 可排序 ID、UTC 毫秒时间
  rpc/                  # JSONL RPC 帧（父 ↔ 子）
  llm/                  # OpenAI 兼容客户端 + Scripted 离线回放
  tools/                # 工具 schema 与父进程执行（fs.read/write/list/finish）
  store/                # SQLite：连接、迁移、Repository
  events/               # 事件模型与类型
  service/              # 状态机、线程服务
  scheduler/            # 租约、恢复
  runner/               # supervisor（父）+ worker_main（子）+ fake（进程内测试）
tests/                  # 单元 + 恢复 + supervisor + CLI 测试
```

## 许可证

Apache-2.0（见 `LICENSE`，S0 阶段待补文件）。
