"""Issue→PR scenario: prompt template for isolated implementation work."""

from __future__ import annotations

from lofri.service.thread_service import ThreadService

ISSUE_GOAL_TEMPLATE = """你在一个隔离的 worktree 中实现一个 GitHub Issue。

Issue 内容：
{issue}

要求：
1. 先读相关文件，定位最小必要改动；不要改与 issue 无关的代码或格式。
2. 用 shell_exec 运行项目测试/lint（会触发审批）；测试失败要修复后再继续；
   不要为了让测试通过而删除/弱化测试。
3. 如果需求不明确，在 PR_DESCRIPTION.md 里写清假设，不要静默猜测。
4. 写 `PR_DESCRIPTION.md`：问题、方案、改动文件、测试结果、风险与回滚。
5. 最后调用 finish，summary 用一句话说明改动与测试状态。

约束：不 commit、不 push；不修改 migration/CI/安全策略等保护路径；只做当前 issue 范围内的事。
额外说明：{note}"""


def build_issue_goal(issue: str, *, note: str = "") -> str:
    return ISSUE_GOAL_TEMPLATE.format(issue=issue.strip() or "(empty issue)", note=note.strip())


def create_issue_thread(
    service: ThreadService,
    *,
    project: str,
    issue: str,
    title: str | None = None,
    note: str = "",
    priority: int = 2,
) -> str:
    first_line = (issue.strip().splitlines() or ["issue"])[0][:80]
    return service.create_thread(
        project_name=project,
        title=title or f"Issue: {first_line}",
        goal=build_issue_goal(issue, note=note),
        priority=priority,
    )
