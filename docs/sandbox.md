# 沙箱分层与信任等级（ADR-11）

> 状态：已实现（M3.1）。目标不是"做一个万能沙箱"，而是让**安全边界可配置、可审计、默认不吹牛**。

## 1. 威胁模型

| 威胁 | 主要防线 |
| --- | --- |
| 模型手滑：删错目录、改错仓库、跑错命令 | 审批 + 路径 jail + 命令策略 |
| 提示注入：仓库/网页/工具输出诱导越权 | 审批 + 沙箱限制爆炸半径 + 最小权限 |
| 恶意仓库主动攻击 | 容器/OS 沙箱；不可信项目必须 Docker |
| 外部用户代码/多租户 | Docker（后续 gVisor）或 microVM；OS 沙箱不够 |
| 密钥泄漏 | Key 只在父进程；沙箱环境变量白名单 |

**明确不承诺**：`local` 不是安全边界；OS 沙箱不是独立内核，不能抵御内核级逃逸；只有 microVM 级别才面向敌对多租户。

## 2. 后端

| 后端 | 实现 | 平台 | 隔离 | 适用 |
| --- | --- | --- | --- | --- |
| `local` | 普通子进程 | 全平台 | **无** | 本机开发、可信仓库 |
| `os` | Linux `bubblewrap`（只读系统目录、workspace 可写、默认禁网）；macOS `sandbox-exec` Seatbelt | Linux / macOS | 中 | 内网单租户、可信代码 |
| `docker` | 一次性容器：`--network none`、`--read-only`、`--tmpfs /tmp`、`--cap-drop ALL`、`no-new-privileges`、非 root、pids/mem/cpu 限额 | 有 Docker 的机器 | 中高（共享内核） | 不可信代码、CI、服务器 |

Docker 镜像必须自带工具链（默认 `python:3.12-slim` 没有 git）；用 `LOFRI_SANDBOX_IMAGE` 或项目 `sandbox_image` 覆盖。

## 3. 信任等级

项目 `policy_json` 支持：

```json
{
  "trust_level": "dev | trusted | untrusted",
  "sandbox": "auto | local | os | docker",
  "sandbox_image": "custom-image:tag"
}
```

解析规则（`lofri/sandbox/backends.py::resolve_sandbox`）：

| trust_level | auto 解析 | 显式 local | 说明 |
| --- | --- | --- | --- |
| `dev`（默认） | `local` | 允许 | 本机开发；UI/结果带 warning |
| `trusted` | `os`（不可用则 `docker`） | **拒绝** | 内网可信代码也要边界 |
| `untrusted` | `docker` | **拒绝** | 外部代码；Docker 不可用则 fail-closed |

- 显式配置的后端不可用 → 抛 `SandboxUnavailable`，**绝不静默降级**；
- 每次工具结果包含 `sandbox` 字段，事件 `tool_call.result.sandbox` 同步落审计；
- Windows 上 `os` 不可用，`trusted` 会解析到 Docker；`local` 只允许 `dev`。

## 4. 使用

```bash
# 看本机可用后端
uv run lofri sandbox

# 内网可信项目：OS 沙箱（Linux 需 bwrap；macOS 自带 sandbox-exec）
uv run lofri project set myproj --sandbox os --trust trusted

# 外部/不可信代码：Docker
uv run lofri project set myproj --sandbox docker --trust untrusted --image python:3.12-slim

# 查看项目策略
uv run lofri project ls
```

## 5. 已知限制

1. **Windows**：没有 bwrap 等价物；`os` 不可用。本地开发用 `local` + 审批，但要接受"不是安全边界"；需要真实隔离时用 Docker Desktop（WSL2 后端）或 WSL2 内的 bwrap。
2. `bwrap` 需要内核允许非特权 user namespace；部分发行版默认关闭。
3. OS 沙箱显式绑定 `/usr /bin /sbin /lib /lib64 /etc` 只读 + workspace 可写；不绑定 `/home`、`/root`、`/run`（避免暴露 SSH Key、Docker Socket）。
4. macOS Seatbelt 的 `sandbox-exec` 已被标记 deprecated，但仍是当前可用的 OS 级方案。
5. Docker 后端在 Windows 上通过 Docker Desktop 挂载 workspace；路径含空格时使用参数数组避免 shell 解析。
6. 没有实现 microVM（Firecracker/Kata）与 gVisor；出现多租户/敌对代码需求时再评估（见 `design_proposal.md` §6.4）。

## 6. 验收证据

- 单元测试：`tests/test_sandbox.py` 覆盖 local 执行、trust 规则、fail-closed、Docker 后端（检测到 `docker` + `busybox` 镜像时运行）；
- 本机（Windows）验证：`lofri sandbox` 显示 `os unavailable / docker available`；Docker 后端用 `busybox:latest` 执行 `echo` 成功；
- **完整审批 + Docker 链路**：`docker-demo`（`trust=untrusted`）真实模型任务 `WAITING_APPROVAL → 批准 → COMPLETED`，事件 `tool_call.result.sandbox=docker`，输出 `docker-from-ui`；
- 真实审批链路（M3）在 `local` 下通过；批准后的 `tool_call.result` 带 `sandbox=local` 与 warning。
