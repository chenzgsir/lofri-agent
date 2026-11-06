"""PR pre-review scenario: prompt template + thread creation."""

from __future__ import annotations

from lofri.service.thread_service import ThreadService

REVIEW_GOAL_TEMPLATE = """你是一名严格的代码评审员。请对项目 `{project}` 做 PR 预评审。

变更范围：`{base}...{head}`

要求（保持高效，最多 12 步完成）：
1. 调用 git 工具（action=diff, base="{base}", head="{head}"）获取变更；
   如需要，再用 git log 查看提交；如果 diff 结果被截断，用 git 的 path 参数按文件读取。
2. 最多读取 2 个相关文件（fs_read）理解上下文；不要修改业务代码。
3. 只有在 diff 涉及可执行逻辑时才跑一次测试（shell_exec，会触发审批）；
   命令限制在仓库内，不要联网；不要反复重试失败命令；
   shell 命令保持单行，Windows 下不要用 `$()` 子命令。
4. 调用 review_submit 提交结构化结果（verdict / comments / test_suggestions），
   它会自动生成 `review.json` 和 `review.md`；不要手动写这两个文件。
   comments 必须按 `blocker` / `major` / `minor` 分级，引用文件与行号，给出具体建议。
5. finish 的 summary 用一句话写结论；不要只回复"已完成"。

约束：只评审 `{base}...{head}` 的变更；不 commit、不 push；不确定的推断要明确标注。
{focus}"""


def build_review_goal(base: str, head: str, *, project: str = "", focus: str = "") -> str:
    focus_line = f"\n额外关注：{focus.strip()}" if focus.strip() else ""
    return REVIEW_GOAL_TEMPLATE.format(
        project=project,
        base=base,
        head=head,
        focus=focus_line,
    )


def create_review_thread(
    service: ThreadService,
    *,
    project: str,
    base: str = "main",
    head: str = "HEAD",
    focus: str = "",
    priority: int = 1,
    title: str | None = None,
) -> str:
    return service.create_thread(
        project_name=project,
        title=title or f"PR review: {base}...{head}",
        goal=build_review_goal(base, head, project=project, focus=focus),
        priority=priority,
    )
