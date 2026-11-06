# 离线安装与交付（v0.3/M11）

目标：在无网络的 Linux/Windows 机器上安装 Lofri、启动 Web UI 并跑通最小任务。

## 构建离线包（联网机器）

```powershell
# 1. Python 环境与项目
uv sync --locked
uv build

# 2. 前端
cd web
pnpm install --frozen-lockfile
pnpm build
cd ..

# 3. 收集产物
New-Item -ItemType Directory -Force dist\offline
Copy-Item dist\*.whl,dist\*.tar.gz dist\offline
Copy-Item -Recurse web\dist dist\offline\web-dist
uv export --format requirements.txt --no-hashes -o dist\offline\requirements.txt
uv run python -m pip download -r dist\offline\requirements.txt -d dist\offline\wheels
```

Linux/macOS 对应命令：

```bash
uv sync --locked && uv build
(cd web && pnpm install --frozen-lockfile && pnpm build)
mkdir -p dist/offline && cp dist/*.whl dist/*.tar.gz dist/offline/
cp -r web/dist dist/offline/web-dist
uv export --format requirements.txt --no-hashes -o dist/offline/requirements.txt
uv run python -m pip download -r dist/offline/requirements.txt -d dist/offline/wheels
```

## 断网安装

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install --no-index --find-links dist/offline/wheels dist/offline/lofri-*.whl

# UI 产物不在 wheel 里，通过环境变量指向离线目录
export LOFRI_WEB_DIST=$PWD/dist/offline/web-dist
lofri init
lofri web --host 0.0.0.0 --port 8420
```

- 模型：可用本地 Ollama/vLLM（`LOFRI_LLM_PROVIDER=ollama`），或内网 OpenAI 兼容端点。
- 前端也可由部署目录的 `web/dist` 提供；`LOFRI_WEB_DIST` 优先。
- 无 Docker 时用 `local`（不是安全边界）或 Linux `bwrap`。

## 升级 / 回滚

- 升级：替换 wheel 与 web-dist，保留 `LOFRI_HOME` 数据目录（SQLite 自动迁移）。
- 回滚：保留旧 wheel；数据库回滚需使用升级前备份：
  ```bash
  lofri backup -o lofri-before-upgrade.db
  # 回滚时停止服务，替换 LOFRI_HOME/lofri.db
  ```
- 迁移只前进；跨版本回退数据库需恢复备份，不支持降级 SQL。

## 已验证（2026-11-06）

- 本地构建 wheelhouse（52+ wheels）+ sdist/wheel，创建全新 Python 3.13 venv；
- `pip install --no-index --find-links wheels lofri` 成功；
- 安装后的 `lofri --help` / `lofri selfcheck` 可运行（schema v3，UI WARN 因指向的 dist 未存在）。
- 验证中发现并修复：运行时 `lofri/llm/discovery.py` 依赖 `httpx`，原先只在 dev 依赖中；已加入 `pyproject.toml` 运行时依赖。

## 已知缺口

- wheel 尚未内嵌前端产物；当前用 `LOFRI_WEB_DIST` 指向离线目录。
- 尚未提供 Docker 镜像导出脚本；可在离线包中单独携带镜像 tar。
- 未做签名/校验和；生产交付建议附加 SHA256。
