# Add `lofri selfcheck --json`

## Problem

`lofri selfcheck` only prints human-readable text, which is awkward for CI/scripts.

## Change

- Add `--json` to the `selfcheck` command.
- JSON mode prints exactly one array of `{name, status, detail}` objects.
- Human output and exit-code-1-on-FAIL semantics are unchanged.
- Add `test_selfcheck_json_output` using `typer.testing.CliRunner`.

## Verification

```bash
uv run pytest tests/test_selfcheck.py -q   # 3 passed
uv run ruff check lofri/cli.py tests/test_selfcheck.py  # clean
```

## Dogfood note

The CLI change was produced by Lofri in an isolated worktree; the missing test was completed under the human review gate before opening this PR.
