## Summary

<!-- What changes, and why? -->

## Related issue

<!-- Closes #... (optional) -->

## Test plan

- [ ] `uv run ruff check .`
- [ ] `uv run mypy lofri`
- [ ] `uv run pytest`
- [ ] `cd web && pnpm build`
- [ ] Manual verification described below (commands / UI steps)

## Checklist

- [ ] No secrets, tokens, credentials or local absolute paths are included.
- [ ] Persistence/recovery/concurrency changes include fault-injection tests.
- [ ] State transitions still go through the state machine; events stay append-only.
- [ ] New dependencies passed the reuse and license audit.
