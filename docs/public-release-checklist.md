# 公开仓库前检查清单

> 审计时间：2026-12-03。范围：当前 `main` 工作树、已跟踪文件与 git 历史。
> 结论：**自动化可完成的部分已补齐**；正式公开前仍需完成下面的「人工 / 仓库设置」项。

## 一、本轮已完成

- [x] `LICENSE`：Apache License 2.0 官方全文（与 apache.org 原文一致，md5 `3b83ef96387f14655fc854ddc3c6bd57`）。
- [x] `NOTICE`：版权与第三方依赖说明。
- [x] `SECURITY.md`：私下报告渠道、支持版本、范围（含 Web UI 无鉴权、local 沙箱不是安全边界）。
- [x] `CONTRIBUTING.md`：开发命令、硬约束、提交规范、inbound=outbound 授权。
- [x] `CODE_OF_CONDUCT.md`：Contributor Covenant 2.1。
- [x] `.github/`：Bug / Feature Issue 模板、PR 模板、Dependabot（uv / npm / GitHub Actions）。
- [x] CI：矩阵保留 ubuntu + windows；新增 frontend job（pnpm install --frozen-lockfile + build）。
- [x] 包元数据：`pyproject.toml` 改为 SPDX `license = "Apache-2.0"` + `license-files`；wheel 已验证包含 `LICENSE` / `NOTICE` 且带 `License-Expression`。`web/package.json` 增加 `license`。
- [x] README「许可证」章节改为指向真实文件，并列出社区/安全文档。
- [x] `.gitignore` 覆盖本地运行目录（`.*-home/`、`ws-*/`、`.lofri-threads/`、`.qoder/`）。
- [x] 清理文档中的本机绝对路径（`docs/superagent-acceptance.md`、`docs/research/2026-landscape.md`）。

### 已做的自动化扫描（结果）

| 项 | 方法 | 结果 |
| --- | --- | --- |
| 密钥字面量 | 对 `git ls-files` 扫描 `sk-` / `ghp_` / `github_pat_` / `AKIA` / 私钥头 | 未发现 |
| 敏感文件 | 已跟踪与历史路径匹配 `.env` / `credentials` / `secrets` / `*.pem` / `*.key` / `*.db` | 仅 `lofri/llm/credentials.py` 源码，无真实凭据 |
| 本机绝对路径 | `C:\Users` / `E:\project` / `/Users` / `/home` | 发现 2 处并已脱敏 |
| Python 依赖许可证 | 枚举已安装 dist 的 License / Classifier | 无 GPL/AGPL；`pathspec` 为 MPL-2.0（弱 copyleft，可接受，保留其许可证声明） |
| 前端依赖许可证 | 扫描 `node_modules/.pnpm` 共 157 个包 | MIT 142 / Apache-2.0 4 / BSD 2+6 / ISC 2 / `(MPL-2.0 OR Apache-2.0)` 1；无 GPL |
| 仓库体积 | `git count-objects -vH` | 约 8.4 MiB（pack 前），最大文件 `uv.lock` 343 KiB |

## 二、公开前必须人工完成

1. **GitHub 仓库设置**
   - [x] 仓库已转 Public（2026-12-03）；Description 与 Topics 已补，Social preview 未设置。
   - [x] Code security：Secret scanning、Push protection、Dependabot alerts、Private vulnerability reporting 均已开启。
   - [x] Branch protection（`main`）：要求 PR、线性历史与三项 CI 检查（test ubuntu/windows、web）；禁止 force push/分支删除，管理员同样受限；approving review 设为 0，单人可自助合并。
   - [x] Actions 默认 workflow 权限设为 read，`ci.yml` 顶层声明 `permissions: contents: read`。
2. **历史与凭据复核**
   - [x] 全历史扫描：环境未安装 gitleaks，改用等价正则在 `git log -p --all` 与当前树中扫描 Key/私钥头，未发现命中。
   - [x] remote 已改为普通 HTTPS（`https://github.com/chenzgsir/lofri-agent.git`），凭据只在本机 credential/askpass 中使用。
   - [x] 历史中未发现真实 Key，无需轮换或 rewrite。
3. **截图与文档人工复核**
   - [x] README 与关键截图已逐张检查；仪表盘改为 `~/.lofri/lofri.db` 相对显示，不再暴露本机用户名。
   - [x] 内部验收文档（acceptance / product-validation / ui-e2e / design）决定保留在仓库中，作为实现证据。
4. **版本与发布物**
   - [x] 版本统一为 `0.1.0`（`pyproject.toml`、`web/package.json`），README 不写死版本号。
   - [ ] 增加 `CHANGELOG.md`，打 tag（如 `v0.1.0`）并创建 GitHub Release。
   - [ ] 确认 PyPI 包名 `lofri` 可用；若要发布，补 publish workflow（Trusted Publishing）。
   - [ ] 若分发构建后的前端：生成并附带 `THIRD_PARTY_NOTICES`（Vite 产物会打包依赖代码）。
5. **法律与品牌**
   - [x] 版权署名统一为 `Copyright 2026 Lofri contributors`（`LICENSE` 附录 + `NOTICE`）。
   - [ ] 名称/Logo 商标冲突检查未做（非阻塞）。
   - [x] 采用 inbound=outbound（已在 `CONTRIBUTING.md` 说明），不需要 CLA。
6. **安全默认值**
   - [x] README / SECURITY 已注明：Web UI 无鉴权，默认只监听 `127.0.0.1`，禁止直接暴露公网；如确需远程访问，必须加反向代理与访问控制。
   - [x] 公开前已跑 `uv run lofri sandbox`，默认 fail-closed 行为与文档一致。

## 三、建议但非阻塞

- [ ] 增加 `.gitattributes`（`* text=auto eol=lf`，图片标记 binary），减少 Windows/Linux 换行噪音。
- [ ] CI 增加 macOS job（Seatbelt 沙箱路径目前只在本机验证）。
- [ ] 将 GitHub Actions 固定到 commit SHA（供应链加固）。
- [ ] 增加 `CODEOWNERS` 与 release workflow。
- [ ] 为 `docs/` 建静态站点（VitePress/MkDocs），公开文档入口更清晰。
- [ ] 用 `pip-licenses --format=markdown --with-urls` 生成完整 Python 依赖许可证清单存档。

## 四、当前判断

仓库已于 2026-12-03 转为 Public，代码、许可证、社区规范与安全设置均已就位。剩余为非阻塞项：CHANGELOG/tag/Release、PyPI 发布、构建产物第三方声明与商标检查；桌面安装包按 `docs/packaging-evaluation.md` 的结论暂缓。
