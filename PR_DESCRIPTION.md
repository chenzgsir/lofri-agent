# Add CSV format to `lofri audit export`

## Problem

Audit export only produced JSONL, which is inconvenient for spreadsheet/quick review.

## Change

- Add `--format {jsonl,csv}` to `audit export` (default `jsonl`).
- CSV: one row per thread with columns: thread_id, project_id, project_name, title, status, attempt, created_at, ended_at, used_tokens, used_usd, event_count, tool_call_count, artifact_count, approval_count.
- Reuse `ThreadService.export_thread_snapshot`; no new dependency.
- Add `test_audit_export_csv` using `CliRunner` and stdlib `csv.DictReader`.

## Verification

```bash
uv run pytest tests/test_audit.py -q   # 3 passed
uv run pytest -q                       # full suite passed
uv run ruff check lofri/cli.py tests/test_audit.py  # clean
```

## Dogfood note

Implemented by Lofri in an isolated worktree through a two-stage task
(implementation, then test), with human review/verification before opening this PR.
