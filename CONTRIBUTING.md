# Contributing to Lofri

Thanks for improving Lofri. This project is a local-first, durable agent
runtime; correctness of persistence, approvals and sandboxing matters more than
feature velocity.

## Development setup

```bash
uv sync
cd web && pnpm install && pnpm build && cd ..
uv run lofri web          # http://127.0.0.1:8420
```

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node.js 20+ and
pnpm 10+.

## Before opening a pull request

All of these must pass locally (CI runs the same checks):

```bash
uv run ruff check .
uv run mypy lofri
uv run pytest
cd web && pnpm build
```

Additional expectations:

- New behavior needs tests. Persistence, recovery, lease or concurrency changes
  need fault-injection tests (see `tests/test_recovery.py`).
- Do not bypass the state machine or the append-only event log.
- SQL belongs in `lofri/store/` only; business layers use repositories.
- Tool execution and path validation stay in the parent process. Workers only
  propose `tool.exec`.
- LLM keys stay in the parent process / environment. Never log, print, commit or
  copy credentials.
- Sandbox backends are fail-closed: an explicitly configured backend must not
  silently fall back to `local`.
- New dependencies require a reuse audit against `docs/reuse-map.md` and must be
  license-compatible with Apache-2.0.

Read `AGENTS.md` for the full set of hard constraints.

## Commit style

Use a short imperative subject, optionally scoped:

```
feat(web): add todo rail for pending approvals
fix(runner): make budget stops land before the paid call
docs: refresh README
```

Explain the "why" in the body when it is not obvious. Keep unrelated changes in
separate commits.

## Licensing of contributions

Lofri is licensed under Apache-2.0 (see `LICENSE`). By submitting a pull
request you agree that your contribution is licensed under the same terms
(inbound = outbound). Do not submit code you cannot license this way.

## Security reports

Do not open a public issue for vulnerabilities; follow `SECURITY.md`.
