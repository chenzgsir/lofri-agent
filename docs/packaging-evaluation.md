# 跨平台桌面打包评估（Windows / macOS / Linux）

> 评估时间：2026-12-03。结论：**短期不建议直接做三平台安装包**；先放一放，优先把运行链路与 UI 稳定下来。

## 1. 现状与运行假设

Lofri 目前是「本地服务 + 浏览器 UI」：

- 入口：`lofri web` 启动 FastAPI/uvicorn（默认 `127.0.0.1:8420`），同时托管 `web/dist` 静态前端。
- 执行：父进程（server）派发任务，Worker 以子进程运行 `python -m lofri.runner`（`lofri/runner/supervisor.py` 中 `_CHILD_CMD` + `sys.executable`）。
- 数据：SQLite（WAL）+ `LOFRI_HOME`（默认 `~/.lofri`）下的 artifacts / workspaces / models / envs。
- 沙箱：Linux 用 `bwrap`，macOS 用 `sandbox-exec`，Docker 可选；**Windows 没有 OS 级后端**，只能 `local`（仅 `trust_level=dev`）。
- 前端：Vue3 + Vite 构建产物，由后端按固定路径托管。

这些假设决定了打包不是「套个壳」就结束，尤其 Worker 子进程与沙箱平台差异需要专门适配。

## 2. 可选技术路线

| 路线 | 形态 | 优点 | 主要成本/风险 |
| --- | --- | --- | --- |
| PyInstaller/Nuitka + 系统浏览器 | 单文件/目录 + `lofri web --open` | 改动最小，最快验证 | 每个平台单独构建；无应用窗口/托盘；需处理 Worker 子进程分发与静态资源路径 |
| Tauri/Electron + Python sidecar | 原生窗口 + 内置 sidecar | 体验接近桌面应用，前端可复用 | 需要 sidecar 打包、端口/生命周期管理、自动更新、签名；体积与复杂度上升 |
| Briefcase（BeeWare） | `.app`/MSI/deb/AppImage | 官方安装包形态齐全 | 需要重构打包配置；仍要解决 frozen Worker、沙箱与签名 |
| 只发 PyPI / uv tool | `uv tool install lofri` + `lofri web` | 成本最低，开发者友好 | 普通用户仍需 Python/uv；不解决「降低门槛」的核心诉求 |

三条硬性阻塞：

1. **无法交叉编译**：Windows 包要在 Windows 构建，macOS 包需要 macOS runner（GitHub Actions 可以，但要维护三套矩阵与各自的冒烟测试）。
2. **Worker 子进程**：现在用 `sys.executable -m lofri.runner`。打包后 `sys.executable` 是应用本体，需要增加「同一可执行文件的 worker 子命令」分发，并确保 PyInstaller 收集 runner/工具/模板等隐含依赖。
3. **签名与公证**：Windows 需要代码签名证书（采购与时效），macOS 需要 Developer ID + notarization；否则用户会看到「未知开发者」拦截。Linux 无强制签名，但 AppImage/Flatpak 仍有打包与桌面集成工作。

另外，Windows 上 `trusted`/`untrusted` 项目会因没有 OS 沙箱而 fail-closed（符合安全设计，但会直接影响桌面用户的可用功能范围），需要产品层面明确说明。

## 3. 工作量判断

| 阶段 | 内容 | 估算 |
| --- | --- | --- |
| 技术验证（单平台） | PyInstaller 目录包 + Worker 分发 + 静态资源路径 + 启动浏览器 | 3–5 天 |
| 三平台可运行（未签名） | CI 三系统构建、冒烟、启动/数据目录/端口处理 | 1–2 周 |
| 可分发安装包 | 安装器/图标/托盘/单实例/自动更新 | +1–2 周 |
| 正式发布 | Windows 签名、macOS 公证、发布流水线、崩溃上报 | +1–3 周（依赖证书/账号） |

结论：**短期（1–2 周内）无法交付可信的三平台安装包**。按你的要求，先放一放。

## 4. 建议的替代路径（低成本、马上可做）

1. 保持 `lofri web --open` 作为主入口；补齐 Windows/macOS 的「一键脚本」（下载仓库后双击启动），先服务愿意装 Python 的用户。
2. 发布 PyPI（Trusted Publishing），提供 `uv tool install lofri && lofri web --open`；这是当前最低成本的「安装」体验。
3. 若必须做桌面预览，优先只做 **Windows 未签名便携版**（技术验证 3–5 天），不承诺 macOS/Linux。
4. 等简单模式与渠道配置稳定后，再决定是否投入 Tauri/Electron + sidecar 的正式桌面形态。

## 5. 重新评估的触发条件

- 简单模式的核心流程不再频繁改动（近 2–4 周无结构性 UI 变更）；
- 有明确的非技术用户试用需求；
- 能拿到 Windows 签名证书与 Apple Developer 账号；
- 决定桌面端是否需要托盘/开机自启/自动更新（这会显著影响技术选型）。
