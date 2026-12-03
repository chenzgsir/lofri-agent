# Security Policy

## Supported versions

Lofri is pre-1.0. Security fixes are provided for the latest commit on `main`
only. Older tags may not receive fixes.

## Reporting a vulnerability

Please do **not** open a public issue for security problems.

Use GitHub's private vulnerability reporting on this repository:
**Security → Report a vulnerability** (GitHub Security Advisories). If that is
unavailable, contact the repository maintainer through the contact method
published on their GitHub profile.

Please include:

- affected version / commit,
- reproduction steps or a minimal proof of concept,
- impact assessment (what an attacker gains),
- whether the issue requires a specific sandbox backend, trust level, or
  configuration.

We aim to acknowledge reports within a few business days and will coordinate a
fix and disclosure date with you. No bug bounty is offered.

## Scope

In scope:

- sandbox escape or silent fallback (for example `trusted`/`untrusted` projects
  reaching `local` execution),
- approval-gate bypass (tool executing before approval or after rejection),
- credential exposure (LLM keys, DSH credential bridge, GitHub/Feishu secrets),
- webhook signature bypass or unauthenticated state changes,
- path traversal or workspace escape in tools/attachments,
- privilege escalation or arbitrary code execution outside the documented
  sandbox contract.

Out of scope / by design:

- the `local` sandbox backend is **not** a security boundary; it is only
  allowed for `trust_level=dev`,
- prompt injection that stays within the model's normal tool permissions,
- vulnerabilities in third-party dependencies (report them upstream, but feel
  free to tell us so we can bump the pin),
- the Web UI has **no authentication**. It binds to `127.0.0.1` by default and
  must not be exposed to untrusted networks without a reverse proxy and access
  control.

## Safe harbor

We will not pursue legal action for good-faith research that follows this
policy, avoids privacy violations and service disruption, and gives us
reasonable time to fix the issue before public disclosure.
