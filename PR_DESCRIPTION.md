# Add context-trim regression test

## Problem

The 120k context budget is a safety-critical behavior: after the dogfood incident
(349k tokens), trimming must keep the newest tool output and the original goal.

## Change

- Add `test_trim_keeps_recent_tool_message` to `tests/test_context.py`.
- Builds 20 large tool messages, trims at 20k chars, and asserts:
  - trimming happened;
  - the first user goal is preserved;
  - the most recent tool message is preserved.

## Verification

```bash
uv run pytest tests/test_context.py -q   # 4 passed
uv run ruff check tests/test_context.py  # clean
```

Dogfood: test written by Lofri in an isolated worktree; human verified and opened this PR.
