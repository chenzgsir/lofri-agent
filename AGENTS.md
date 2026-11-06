# AGENTS.md — Lofri 开发约定

本文件是给编码 Agent（以及人类贡献者）的工作约定。实现前先读：

- 设计文档：`design_proposal.md`（产品/架构）
- 开发计划：`development_plan.md`（里程碑/估时）
- 复用地图：`docs/reuse-map.md`（**先搜后写**，避免重复造轮子）
- 工程细化：`docs/research/mvp-engineering.md`（DDL/状态机/API/ADR）

## 硬约束

1. **复用优先**：新增依赖/自研模块前，先看 `docs/reuse-map.md`；能用 `openai` / `mcp` / `typer` / `tenacity` / `structlog` / Naive UI / promptfoo / OTel 的，一律不自研。自研只允许在：持久执行内核、授权与审计、Ticket/Step 语义、上下文裁剪。
2. **SQL 只在 `lofri/store/`**：业务层（service/scheduler/runner/cli）不得直接执行 SQL。
3. **持久化/并发改动必须带故障注入测试**：崩溃点（`kill -9` 等价）、租约并发、重放、半写。
4. **状态迁移只能走 `service/state_machine.py` + `ThreadService.transition`**：禁止直接 `UPDATE threads.status`。
5. **事件不可变**：`events` 表只追加；任何状态变化必须在同一事务内写事件。
6. **幂等**：步骤键 `sha256(thread|step_no|attempt)`、工具键用规范化参数；`at_most_once` 工具恢复后置 `unknown`，绝不自动重试。
7. **不引入新的重依赖**（ORM/消息队列/Web 框架替换）除非更新 `docs/reuse-map.md` 并在 PR 说明对照基线。
8. **LLM Key 只在父进程**：Worker 子进程不得直连模型端点，必须走 `llm.chat` RPC；新增模型协议也在父进程适配层做。
9. **工具只在父进程执行**：Worker 只发起 `tool.exec` 提案；所有路径校验/写入/策略在 `lofri/tools/` 与 `service/` 完成，禁止在子进程直接操作工作区。
10. **厂商/模型只从注册表来**：新增厂商改 `lofri/llm/registry.py`；只有新协议才在 `lofri/llm/client.py` 加 adapter。CLI/业务层不得硬编码厂商名、base_url 或 Key；Key 只从环境变量/父进程读取。
11. **DSH 凭据桥只读**：`lofri/llm/credentials.py` 只能读取 `~/.dsh/.credentials.yaml` 的 refs，禁止写回、打印或复制 Key；新增读取来源必须显式、可关闭（`LOFRI_DSH_CREDENTIALS=0`）。
12. **沙箱 fail-closed**：工具执行必须经 `lofri/sandbox/` 解析后端；显式配置的后端不可用时**抛错，禁止静默降级到 local**。`local` 只能用于 `trust_level=dev`，结果必须带"不是安全边界"提示；`trusted` 禁止 local，`untrusted` 仅允许 docker。新增会启动子进程的工具必须走 sandbox。

## 命令

```bash
uv sync
uv run ruff check .
uv run mypy lofri
uv run pytest
uv run lofri demo
uv run lofri web          # http://127.0.0.1:8420（UI + API）
cd web && pnpm install && pnpm build   # 构建 UI 到 web/dist
uv run lofri llm test   # 需配置 LOFRI_LLM_BASE_URL / LOFRI_LLM_MODEL
uv run lofri llm providers
uv run lofri llm models --provider deepseek
uv run lofri sandbox
uv run lofri project set demo --sandbox os --trust trusted
uv run lofri review --project demo --base main --head feature
uv run lofri github review <thread-id> --repo owner/name --pr 1   # dry-run
uv run lofri mcp --discover
uv run lofri project set demo --github-repo owner/name
uv run lofri project set demo --github-repo owner/name --github-auto-fetch
uv run lofri worktree create --project lofri --branch issue/xxx --name lofri-issue-xxx
uv run lofri implement --project lofri-issue-xxx --issue-file issue.md
uv run lofri audit export -o audit.jsonl
uv run lofri backup -o lofri-backup.db --force
uv run lofri eval
```

## 目录约定

- `lofri/store/`：连接、迁移、Repository（SQL 唯一出口）
- `lofri/service/`：状态机、线程/项目服务
- `lofri/scheduler/`：租约、恢复、后续调度循环
- `lofri/rpc/`：父 ↔ 子 JSONL RPC 帧
- `lofri/runner/`：`supervisor.py`（父进程：租约/心跳/超时/RPC 分发）、`worker_main.py`（子进程：ReAct/Fake 执行）、`fake.py`（进程内测试用）
- `lofri/sandbox/`：Sandbox 接口 + local / OS(bwrap, Seatbelt) / Docker 后端；`resolve_sandbox` 负责信任等级与 fail-closed
- `lofri/mcp_client.py`：MCP stdio Client（官方 SDK 2.x）；配置 `<LOFRI_HOME>/mcp.json`，工具前缀 `mcp_<server>_<tool>`
- `lofri/server/`：FastAPI REST + SSE + 静态 UI 托管；`runs.py` 管理后台 Runner 线程
- `web/`：Vue3 + Naive UI 前端（pnpm；只调用 `/api/v1`，不直连 DB/子进程）
- `lofri/events/`：事件类型与信封

## 提交前检查

- [ ] `ruff` / `mypy` / `pytest` 全绿
- [ ] 新增行为有测试；持久化/恢复路径有故障注入用例
- [ ] 未绕过状态机与事件日志
- [ ] 新依赖已过复用审计（许可证/维护状态/离线可用）
