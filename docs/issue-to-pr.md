# Issue→PR（v0.3 自举基础）

> 状态：场景模板 + worktree 隔离 + GitHub 开 PR 已实现；真实 3 个 Issue 的 Dogfood 验收尚未完成。

## 推荐流程（安全自举）

```bash
# 1. 为目标仓库建隔离 worktree，并注册成 Lofri 项目
uv run lofri worktree create --project lofri --branch issue/fix-123 --name lofri-issue-123
# 输出 worktree 路径和新项目名

# 2. 在 worktree 里准备独立依赖（不要污染主 checkout）
cd <worktree>
uv sync

# 3. 创建 Issue→PR 任务
uv run lofri implement --project lofri-issue-123 --issue-file issue.md
uv run lofri run <thread-id>      # 测试命令会触发审批

# 4. 检查 diff / PR_DESCRIPTION.md
git -C <worktree> diff --stat
git -C <worktree> diff

# 5. 人工确认后提交并推送分支（agent 默认不 commit/push）
git -C <worktree> add -A
git -C <worktree> commit -m "fix: ..."
git -C <worktree> push -u origin issue/fix-123

# 6. 开 PR（默认 dry-run，--post 才真正创建）
uv run lofri github create-pr --repo owner/repo --head issue/fix-123 --base main \
  --title "fix: ..." --body-file PR_DESCRIPTION.md --post
```

## 安全约束

1. **永远在 worktree/clone 里改**，不在正在运行的 checkout 上直接改。
2. 使用独立 `LOFRI_HOME`/端口跑测试实例，避免污染主数据库。
3. Agent 只到"改动 + 测试 + PR 描述"；**commit/push/开 PR 由人确认**。
4. 保护路径（migrations、CI、安全/审批、评测、`pyproject.toml`）需人工修改。
5. 单任务限制文件/行数/token；失败必须回滚 worktree。

## 当前实现

| 能力 | 命令 |
| --- | --- |
| 隔离 worktree | `lofri worktree create --project --branch [--name]` |
| Issue 任务 | `lofri implement --project --issue/--issue-file` |
| GitHub 开 PR | `lofri github create-pr ...`（默认 dry-run） |
| 自评审 | `lofri review` / Web 预评审 |

## 已知缺口

1. Agent 没有自动 `git commit/push` / 开 PR 工具，需人执行最后一步（设计上保留人工门）。
2. worktree 内需要自行 `uv sync`，否则测试可能用主 checkout 的环境。
3. 没有黄金任务集/评测回放（M10）、离线安装与审计导出（M11）。
4. 没有自动 CI 修复/定时巡检（L3）。
