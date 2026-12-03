"""Lofri command line interface (typer)."""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import typer

from lofri import __version__
from lofri.config import Settings, get_settings
from lofri.errors import (
    ConfigError,
    LeaseLost,
    LofriError,
    SimulatedCrash,
    WorkerCrashed,
    WorkerTimeout,
)
from lofri.llm.client import ScriptedLLM, build_llm, default_demo_script
from lofri.llm.discovery import ModelCatalog, discover_catalog
from lofri.llm.registry import (
    PROVIDERS,
    find_model,
    get_provider,
    load_pricing,
    model_price,
    preference_path,
    pricing_path,
    provider_ids,
    resolve_config,
    save_preference,
    save_price,
)
from lofri.llm.routing import route_continuous_settings
from lofri.runner.fake import FakeRunner
from lofri.runner.supervisor import DEFAULT_MAX_STEPS, WorkerSupervisor
from lofri.service.capabilities import preflight_task, prepare_run
from lofri.service.command_risk import classify_command
from lofri.service.state_machine import is_terminal
from lofri.service.thread_service import ThreadService, service_for
from lofri.store.migrate import current_version

app = typer.Typer(
    help="Lofri — local-first, durable agent runtime.",
    no_args_is_help=True,
    add_completion=False,
)
project_app = typer.Typer(help="Manage projects.")
app.add_typer(project_app, name="project")
github_app = typer.Typer(help="GitHub integration.")
app.add_typer(github_app, name="github")
webhook_app = typer.Typer(help="Webhook operations.")
app.add_typer(webhook_app, name="webhook")
worktree_app = typer.Typer(help="Git worktree isolation.")
app.add_typer(worktree_app, name="worktree")
audit_app = typer.Typer(help="Audit / evidence export.")
app.add_typer(audit_app, name="audit")
llm_app = typer.Typer(help="LLM configuration and connectivity.")
app.add_typer(llm_app, name="llm")
iterate_app = typer.Typer(help="Bounded continuous iteration for a Thread.")
app.add_typer(iterate_app, name="iterate")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"lofri {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False, "--version", callback=_version_callback, is_eager=True, help="Show version."
    ),
) -> None:
    """Lofri CLI."""


def _short(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


_FOLLOW_HINTS = {
    "WAITING_APPROVAL": "  ->  lofri approvals",
    "SUSPENDED": "  ->  lofri resume {thread_id} --budget-tokens N",
}


@contextmanager
def _service() -> Iterator[ThreadService]:
    settings = get_settings()
    settings.ensure_dirs()
    service = service_for(settings)
    try:
        yield service
    finally:
        service.db.close()


def _iteration_service(service: ThreadService) -> Any:
    from lofri.service.iteration import IterationService

    return IterationService(service.db, service)


@iterate_app.command("enable")
def iterate_enable(
    thread_id: str,
    max_iterations: int = typer.Option(
        5, "--max-iterations", min=0, help="Maximum continuations; 0 means unlimited."
    ),
    statuses: str = typer.Option(
        "SUSPENDED,COMPLETED,WAITING_APPROVAL", "--statuses", help="Comma-separated stop states."
    ),
    budget_increment_tokens: int = typer.Option(50_000, "--budget-increment-tokens", min=0),
    budget_increment_usd: float = typer.Option(0.0, "--budget-increment-usd", min=0.0),
    max_steps_increment: int = typer.Option(50, "--max-steps-increment", min=0),
    max_cumulative_tokens: int = typer.Option(0, "--max-cumulative-tokens", min=0),
    max_cumulative_usd: float = typer.Option(0.0, "--max-cumulative-usd", min=0.0),
    convergence_markers: str = typer.Option(
        "", "--convergence-markers", help="Comma-separated markers found in summary/messages."
    ),
    max_consecutive_failures: int = typer.Option(2, "--max-consecutive-failures", min=1),
    reset: bool = typer.Option(False, "--reset", help="Reset counters on re-enable."),
) -> None:
    """Enable continuous iteration on an existing Thread."""
    with _service() as service:
        rule = _iteration_service(service).enable(
            thread_id,
            max_iterations=max_iterations,
            statuses=statuses,
            budget_increment_tokens=budget_increment_tokens,
            budget_increment_usd=budget_increment_usd,
            max_steps_increment=max_steps_increment,
            max_cumulative_tokens=max_cumulative_tokens,
            max_cumulative_usd=max_cumulative_usd,
            convergence_markers=convergence_markers,
            max_consecutive_failures=max_consecutive_failures,
            reset=reset,
        )
        typer.echo(json.dumps(rule, ensure_ascii=False, sort_keys=True))


@iterate_app.command("status")
def iterate_status(thread_id: str) -> None:
    with _service() as service:
        rule = _iteration_service(service).status(thread_id)
        typer.echo(json.dumps(rule, ensure_ascii=False, sort_keys=True))


@iterate_app.command("list")
def iterate_list(limit: int = typer.Option(100, "--limit", min=1)) -> None:
    with _service() as service:
        rules = _iteration_service(service).list_rules(limit=limit)
        typer.echo(json.dumps(rules, ensure_ascii=False, sort_keys=True))


@iterate_app.command("pause")
def iterate_pause(thread_id: str) -> None:
    with _service() as service:
        typer.echo(json.dumps(_iteration_service(service).set_state(thread_id, state="paused")))


@iterate_app.command("resume")
def iterate_resume(thread_id: str) -> None:
    with _service() as service:
        typer.echo(json.dumps(_iteration_service(service).set_state(thread_id, state="active")))


@iterate_app.command("stop")
def iterate_stop(
    thread_id: str, reason: str = typer.Option("user stop", "--reason")
) -> None:
    with _service() as service:
        typer.echo(
            json.dumps(
                _iteration_service(service).set_state(
                    thread_id, state="stopped", reason=reason
                )
            )
        )


@iterate_app.command("converge")
def iterate_converge(
    thread_id: str, reason: str = typer.Option("converged", "--reason")
) -> None:
    with _service() as service:
        typer.echo(json.dumps(_iteration_service(service).converge(thread_id, reason=reason)))


@iterate_app.command("tick")
def iterate_tick() -> None:
    """Run one iteration pass (the scheduler also calls this automatically)."""
    with _service() as service:
        results = _iteration_service(service).tick()
        output = json.dumps(results, ensure_ascii=False, sort_keys=True)
        typer.echo(output if results else "no iteration")


def _print_thread(service: ThreadService, thread_id: str, *, events: int = 20) -> None:
    thread = service.get_thread(thread_id)
    if thread is None:
        typer.echo(f"thread not found: {thread_id}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"thread   {thread['id']}")
    typer.echo(f"title    {thread['title']}")
    typer.echo(f"project  {thread['project_name']}")
    typer.echo(f"status   {thread['status']}  (attempt {thread['attempt']})")
    usage = service.usage_summary(thread_id)
    cost = f"${usage['usd']:.4f}" if usage["priced"] else "unpriced"
    typer.echo(f"tokens   {thread['used_tokens']} / {thread['budget_tokens']}  ({cost})")
    typer.echo(
        f"budget   usd {float(thread['used_usd']):.4f} / {float(thread['budget_usd']):.4f}"
        f"   wall {thread['max_wall_seconds']}s"
    )
    typer.echo(f"created  {thread['created_at']}")
    if thread["error"]:
        typer.echo(f"error    {thread['error']}")
    steps = service.list_steps(thread_id)
    typer.echo(f"steps    {len(steps)}")
    for step in steps:
        typer.echo(
            f"  #{step['step_no']} attempt={step['attempt']} {step['phase']} "
            f"{step['status']} ({step['started_at']} -> {step['ended_at'] or '-'})"
        )
    artifacts = service.list_artifacts(thread_id)
    if artifacts:
        typer.echo("artifacts")
        for artifact in artifacts:
            typer.echo(
                f"  {artifact['name']} ({artifact['size_bytes']} bytes, "
                f"{artifact['rel_path']})"
            )
    event_list = service.list_events(thread_id, limit=events)
    typer.echo(f"events   last {len(event_list)}")
    for event in event_list:
        payload = json.dumps(event.payload, ensure_ascii=False)
        if len(payload) > 160:
            payload = payload[:157] + "..."
        typer.echo(f"  [{event.seq:>3}] {event.type:<28} {payload}")


@app.command()
def init() -> None:
    """Initialize data directory, database and schema."""
    settings = get_settings()
    settings.ensure_dirs()
    with _service() as service:
        version = current_version(service.db.conn)
    typer.echo(f"home     {settings.home}")
    typer.echo(f"database {settings.db_path}")
    typer.echo(f"schema   v{version}")


@project_app.command("add")
def project_add(
    name: str = typer.Argument(..., help="Project name."),
    path: Path = typer.Option(Path("."), "--path", help="Workspace directory."),
) -> None:
    """Create a project."""
    with _service() as service:
        workspace = path.expanduser().resolve()
        project_id = service.create_project(name, workspace)
        typer.echo(f"{project_id}  {name}  {workspace}")


@project_app.command("ls")
def project_ls() -> None:
    """List projects."""
    with _service() as service:
        for project in service.list_projects():
            try:
                policy = json.loads(project["policy_json"] or "{}")
            except json.JSONDecodeError:
                policy = {}
            sandbox_name = policy.get("sandbox", "auto") if isinstance(policy, dict) else "auto"
            trust = policy.get("trust_level", "dev") if isinstance(policy, dict) else "dev"
            typer.echo(
                f"{project['id']}  {project['name']:<16} {project['workspace_dir']}  "
                f"sandbox={sandbox_name} trust={trust}"
            )


@project_app.command("set")
def project_set(
    name: str = typer.Argument(..., help="Project name."),
    sandbox: str | None = typer.Option(
        None, "--sandbox", help="auto|local|os|docker (default: policy/env/auto)."
    ),
    trust: str | None = typer.Option(
        None, "--trust", help="dev|trusted|untrusted (default: dev)."
    ),
    image: str | None = typer.Option(None, "--image", help="Docker image for the docker backend."),
    github_repo: str | None = typer.Option(
        None, "--github-repo", help="GitHub repo owner/name for webhook review mapping."
    ),
    github_auto_fetch: bool | None = typer.Option(
        None,
        "--github-auto-fetch/--no-github-auto-fetch",
        help="Fetch PR base/head refs before webhook-triggered reviews.",
    ),
    allow_command: list[str] = typer.Option(
        [],
        "--allow-command",
        help="Project shell command prefix allowed without approval (repeatable).",
    ),
    allow_provision: list[str] = typer.Option(
        [],
        "--allow-provision",
        help="Package allowed for hash-verified auto-provisioning (repeatable).",
    ),
) -> None:
    """Set project sandbox/trust policy."""
    updates: dict[str, object] = {}
    if sandbox is not None:
        if sandbox not in {"auto", "local", "os", "docker"}:
            typer.echo("sandbox must be auto|local|os|docker", err=True)
            raise typer.Exit(code=2)
        updates["sandbox"] = sandbox
    if trust is not None:
        if trust not in {"dev", "trusted", "untrusted"}:
            typer.echo("trust must be dev|trusted|untrusted", err=True)
            raise typer.Exit(code=2)
        updates["trust_level"] = trust
    if image is not None:
        updates["sandbox_image"] = image
    if github_repo is not None:
        updates["github_repo"] = github_repo
    if github_auto_fetch is not None:
        updates["github_auto_fetch"] = github_auto_fetch
    if allow_command:
        updates["allowed_commands"] = allow_command
    if allow_provision:
        updates["allowed_provisioning"] = allow_provision
    if not updates:
        typer.echo("nothing to update")
        return
    with _service() as service:
        try:
            policy = service.update_project_policy(name, updates)
        except LofriError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=2) from exc
    typer.echo(json.dumps(policy, ensure_ascii=False))


@app.command()
def sandbox() -> None:
    """Show sandbox backend availability on this machine."""
    from lofri.sandbox import sandbox_status

    status = sandbox_status()
    typer.echo(f"platform {status['platform']}")
    typer.echo("local    available (NOT a security boundary)")
    typer.echo(f"os       {'available' if status['os'] else 'unavailable'}")
    typer.echo(f"docker   {'available' if status['docker'] else 'unavailable'}")
    typer.echo(f"image    {status['docker_image']}")
    typer.echo("usage    lofri project set <name> --sandbox os --trust trusted")


@app.command()
def submit(
    title: str = typer.Argument(..., help="Thread title."),
    project: str = typer.Option(..., "--project", "-p", help="Project name."),
    input_text: str = typer.Option("", "--input", help="Goal text (defaults to title)."),
    priority: int = typer.Option(1, "--priority", help="Higher runs first."),
    isolate_workspace: bool = typer.Option(
        True,
        "--isolate/--no-isolate",
        help="Create an isolated workspace for this thread.",
    ),
    budget_tokens: int = typer.Option(
        200_000, "--budget-tokens", help="Suspend the thread once this many tokens are spent."
    ),
    budget_usd: float = typer.Option(
        0.0, "--budget-usd", help="Suspend once this cost is reached (0 = no cost cap)."
    ),
    max_wall_seconds: int = typer.Option(
        1800, "--max-wall-seconds", help="Suspend after this many seconds of running (0 = no cap)."
    ),
    max_steps: int | None = typer.Option(
        None,
        "--max-steps",
        min=1,
        help="Step cap for the whole task, honoured by the scheduler (default: run's own).",
    ),
) -> None:
    """Submit a thread (task)."""
    with _service() as service:
        thread_id = service.create_thread(
            project_name=project,
            title=title,
            goal=input_text or title,
            priority=priority,
            isolate_workspace=isolate_workspace,
            budget_tokens=budget_tokens,
            budget_usd=budget_usd,
            max_wall_seconds=max_wall_seconds,
            max_steps=max_steps or 0,
        )
        typer.echo(thread_id)


@app.command()
def resume(
    thread_id: str = typer.Argument(..., help="Thread id."),
    budget_tokens: int | None = typer.Option(
        None, "--budget-tokens", help="New token cap (must exceed what was spent)."
    ),
    budget_usd: float | None = typer.Option(
        None, "--budget-usd", help="New cost cap (must exceed what was spent)."
    ),
    max_wall_seconds: int | None = typer.Option(
        None, "--max-wall-seconds", help="New wall-clock cap for the next run."
    ),
    max_steps: int | None = typer.Option(
        None, "--max-steps", help="New step cap (must exceed the steps already taken)."
    ),
    run_now: bool = typer.Option(
        True, "--run/--no-run", help="Start the thread immediately after requeueing."
    ),
) -> None:
    """Top up the budget of a SUSPENDED thread and requeue it."""
    with _service() as service:
        try:
            status = service.resume(
                thread_id,
                budget_tokens=budget_tokens,
                budget_usd=budget_usd,
                max_wall_seconds=max_wall_seconds,
                max_steps=max_steps,
            )
        except LofriError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=2) from exc
    typer.echo(f"{thread_id}  {status}")
    if run_now:
        _run_thread(thread_id)
    else:
        typer.echo(f"next: lofri run {thread_id}")


def _apply_llm_overrides(
    settings: Settings,
    provider: str | None,
    model: str | None,
) -> Settings:
    updates: dict[str, str] = {}
    if provider:
        updates["llm_provider"] = provider
    if model:
        updates["llm_model"] = model
    if not updates:
        return settings
    return settings.model_copy(update=updates)


@app.command()
def preflight(goal: str = typer.Argument(..., help="Task goal to assess.")) -> None:
    """Show the adaptive capability plan for a task goal."""
    typer.echo(json.dumps(preflight_task(goal).as_dict(), ensure_ascii=False, indent=2))


@app.command()
def run(
    thread_id: str = typer.Argument(..., help="Thread id."),
    steps: int = typer.Option(3, "--steps", help="Total steps (fake mode only)."),
    crash_after: int | None = typer.Option(
        None, "--crash-after", help="Worker hard-exits at this step (real process crash)."
    ),
    fake: bool = typer.Option(
        False, "--fake", help="Use the 3-step fake worker instead of the LLM agent loop."
    ),
    in_process: bool = typer.Option(
        False, "--in-process", help="Use the in-process fake runner (implies --fake)."
    ),
    max_steps: int | None = typer.Option(
        None, "--max-steps", help="Agent step budget (default: the thread's saved cap)."
    ),
    provider: str | None = typer.Option(None, "--provider", help="Override LLM provider."),
    model: str | None = typer.Option(None, "--model", help="Override model id."),
    heartbeat: float = typer.Option(5.0, "--heartbeat", help="Worker ping interval (seconds)."),
    timeout: float = typer.Option(
        120.0, "--timeout", help="Kill worker after inactivity (seconds)."
    ),
) -> None:
    """Run a thread with the LLM agent loop (default) or the fake worker."""
    _run_thread(
        thread_id,
        steps=steps,
        crash_after=crash_after,
        fake=fake,
        in_process=in_process,
        max_steps=max_steps,
        provider=provider,
        model=model,
        heartbeat=heartbeat,
        timeout=timeout,
    )


def _run_thread(
    thread_id: str,
    *,
    steps: int = 3,
    crash_after: int | None = None,
    fake: bool = False,
    in_process: bool = False,
    max_steps: int | None = None,
    provider: str | None = None,
    model: str | None = None,
    heartbeat: float = 5.0,
    timeout: float = 120.0,
) -> None:
    settings = get_settings()
    settings = _apply_llm_overrides(settings, provider, model)
    with _service() as service:
        if in_process:
            runner = FakeRunner(service, thread_id)
            try:
                status = runner.run(steps=steps, crash_after=crash_after)
            except SimulatedCrash as exc:
                typer.echo(f"CRASHED: {exc}", err=True)
                typer.echo(
                    "state is RUNNING with a live lease; run `lofri recover --force`.",
                    err=True,
                )
                raise typer.Exit(code=3) from exc
            except LofriError as exc:
                typer.echo(f"error: {exc}", err=True)
                raise typer.Exit(code=2) from exc
            typer.echo(f"{thread_id}  {status}")
            return

        mode = "fake" if fake else "agent"
        try:
            plan = prepare_run(service, thread_id, settings=settings)
        except LofriError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=2) from exc
        if max_steps is None:
            saved = service.get_thread(thread_id)
            max_steps = int(saved["max_steps"]) if saved is not None else 0
        # An explicit cap is the user's ceiling; the plan only lifts the default.
        if max_steps <= 0:
            max_steps = max(DEFAULT_MAX_STEPS, plan.recommended_max_steps)
        llm = None
        if mode == "agent":
            settings = route_continuous_settings(
                settings,
                continuous=_iteration_service(service).is_continuous(thread_id),
                explicit_model=bool(model),
            )
            try:
                llm = build_llm(settings)
            except LofriError as exc:
                typer.echo(f"LLM not configured: {exc}", err=True)
                typer.echo(
                    "  export LOFRI_LLM_BASE_URL=http://127.0.0.1:11434/v1 "
                    "LOFRI_LLM_MODEL=qwen2.5:14b",
                    err=True,
                )
                raise typer.Exit(code=2) from exc
        supervisor = WorkerSupervisor(
            service,
            thread_id,
            steps=steps,
            crash_after=crash_after,
            heartbeat_s=heartbeat,
            timeout_s=timeout,
            lease_ttl_s=settings.lease_ttl_s,
            mode=mode,
            max_steps=max_steps,
            llm=llm,
            settings=settings,
        )
        try:
            status = supervisor.run()
        except WorkerCrashed as exc:
            typer.echo(f"CRASHED: {exc}", err=True)
            raise typer.Exit(code=3) from exc
        except WorkerTimeout as exc:
            typer.echo(f"TIMEOUT: {exc}", err=True)
            typer.echo("worker killed; state is RUNNING; run `lofri recover --force`.", err=True)
            raise typer.Exit(code=4) from exc
        except LeaseLost as exc:
            typer.echo(f"LEASE LOST: {exc}", err=True)
            raise typer.Exit(code=5) from exc
        except LofriError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=2) from exc
        typer.echo(f"{thread_id}  {status}")
        if status == "WAITING_APPROVAL":
            typer.echo("waiting for approval: use `lofri approvals` then `lofri approve <id>`")


@app.command()
def recover(
    force: bool = typer.Option(False, "--force", help="Recover even if the lease has not expired."),
) -> None:
    """Reclaim orphaned leases and requeue interrupted threads."""
    with _service() as service:
        recovered = service.recover(force=force)
    if recovered:
        for thread_id in recovered:
            typer.echo(f"recovered {thread_id}")
    else:
        typer.echo("nothing to recover")


@app.command()
def scheduler(
    interval: float = typer.Option(2.0, "--interval", help="Seconds between dispatch ticks."),
    max_concurrent: int = typer.Option(2, "--max-concurrent", help="Threads running at once."),
    once: bool = typer.Option(False, "--once", help="Dispatch one batch, wait for it, exit."),
) -> None:
    """Start PENDING threads by priority (resident; `lofri web` already does this)."""
    from lofri.scheduler.dispatch import Scheduler
    from lofri.server.runs import RunManager
    from lofri.superagent.passes import PassRunner

    settings = get_settings()
    with _service() as service:
        manager = RunManager(service, settings)
        dispatch = Scheduler(
            service, manager, max_concurrent=max_concurrent, iteration=_iteration_service(service)
        )
        if once:
            started = dispatch.tick()
            for thread_id in started:
                typer.echo(f"dispatched {thread_id}")
            for thread_id, reason in dispatch.blocked.items():
                typer.echo(f"blocked {thread_id}: {reason}", err=True)
            for thread_id in started:
                record = manager.wait(thread_id, timeout_s=settings.worker_timeout_s + 60)
                state = record.state if record is not None else "unknown"
                typer.echo(f"{thread_id}  {state}")
            if not started:
                typer.echo("nothing to dispatch")
            return

        announced: set[str] = set()

        def _tick() -> list[str]:
            started = dispatch.tick()
            for thread_id in started:
                typer.echo(f"dispatched {thread_id}")
            for thread_id, reason in dispatch.blocked.items():
                if thread_id not in announced:
                    announced.add(thread_id)
                    typer.echo(f"blocked {thread_id}: {reason}", err=True)
            return started

        runner = PassRunner(_tick, interval_s=interval)
        recovery = PassRunner(service.recover, interval_s=15.0)
        runner.start()
        recovery.start()
        typer.echo(
            f"scheduler: max_concurrent={max_concurrent} interval={interval}s"
            f" home={settings.home}"
        )
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            typer.echo(f"stopping; dispatched {dispatch.dispatched} thread(s)")
        finally:
            runner.stop()
            recovery.stop()


@app.command()
def show(
    thread_id: str = typer.Argument(..., help="Thread id."),
    events: int = typer.Option(20, "--events", help="How many events to print."),
) -> None:
    """Show thread detail, steps, artifacts and recent events."""
    with _service() as service:
        _print_thread(service, thread_id, events=events)


@app.command()
def follow(
    thread_id: str = typer.Argument(..., help="Thread id."),
    after_seq: int = typer.Option(0, "--after-seq", help="Resume from this event seq."),
    interval: float = typer.Option(0.4, "--interval", help="Seconds between polls."),
    width: int = typer.Option(160, "--width", help="Truncate each payload to this width."),
) -> None:
    """Stream a thread's events live until it reaches a terminal state."""
    with _service() as service:
        thread = service.get_thread(thread_id)
        if thread is None:
            typer.echo(f"error: thread not found: {thread_id}", err=True)
            raise typer.Exit(code=2)
        last = after_seq
        seen = str(thread["status"])
        typer.echo(f"following {thread_id} from seq {last} (status {seen})")
        parked = _FOLLOW_HINTS.get(seen, "").format(thread_id=thread_id)
        if parked:
            typer.echo(f"-- {seen}{parked}")
        try:
            while True:
                events = service.list_events(thread_id, after_seq=last, limit=200)
                for event in events:
                    last = event.seq
                    payload = json.dumps(event.payload, ensure_ascii=False)
                    typer.echo(
                        f"  [{event.seq:>4}] {event.type:<28} {_short(payload, width)}"
                    )
                thread = service.get_thread(thread_id)
                if thread is None:
                    return
                status = str(thread["status"])
                if is_terminal(status) and not events:
                    typer.echo(f"{thread_id}  {status}")
                    return
                if status != seen:
                    seen = status
                    hint = _FOLLOW_HINTS.get(status, "").format(thread_id=thread_id)
                    typer.echo(f"-- {status}{hint}")
                time.sleep(max(0.05, interval))
        except KeyboardInterrupt:
            typer.echo(
                f"stopped at seq {last}; resume: lofri follow {thread_id} --after-seq {last}"
            )


@app.command("ls")
def list_threads(
    status: str | None = typer.Option(None, "--status", help="Filter by status."),
    limit: int = typer.Option(20, "--limit", help="Max rows."),
) -> None:
    """List threads."""
    with _service() as service:
        rows = service.list_threads(status=status, limit=limit)
        if not rows:
            typer.echo("no threads")
            return
        typer.echo(f"{'id':<30} {'status':<18} {'attempt':<7} {'title'}")
        for row in rows:
            typer.echo(
                f"{row['id']:<30} {row['status']:<18} {row['attempt']:<7} {row['title']}"
            )


@app.command()
def doctor() -> None:
    """Check database, WAL mode, tables and data directory."""
    settings = get_settings()
    settings.ensure_dirs()
    with _service() as service:
        db = service.db
        mode = db.read_one("PRAGMA journal_mode")
        tables = db.table_names()
        threads = db.read_one("SELECT COUNT(*) AS n FROM threads")
        leases = db.read_one("SELECT COUNT(*) AS n FROM leases")
        version = current_version(db.conn)
    typer.echo(f"python   {sys.version.split()[0]}")
    typer.echo(f"home     {settings.home}")
    db_size = settings.db_path.stat().st_size if settings.db_path.exists() else 0
    typer.echo(f"database {settings.db_path} ({db_size} bytes)")
    typer.echo(f"schema   v{version}")
    typer.echo(f"journal  {mode[0] if mode else '?'}")
    typer.echo(f"tables   {len(tables)}: {', '.join(tables)}")
    typer.echo(f"threads  {threads['n'] if threads else 0}")
    typer.echo(f"leases   {leases['n'] if leases else 0}")
    from lofri.sandbox import sandbox_status

    sandbox_state = sandbox_status()
    typer.echo(
        f"sandbox  local=yes os={'yes' if sandbox_state['os'] else 'no'} "
        f"docker={'yes' if sandbox_state['docker'] else 'no'} "
        f"(local is NOT a security boundary)"
    )
    typer.echo(
        f"worker   heartbeat {settings.worker_heartbeat_s}s, "
        f"timeout {settings.worker_timeout_s}s"
    )
    try:
        resolved = resolve_config(settings, require_key=False)
        llm_line = (
            f"{resolved.provider}/{resolved.model} protocol={resolved.protocol} "
            f"base={resolved.base_url or '-'} key={resolved.masked_key} "
            f"key_src={resolved.key_source} source={resolved.source}"
        )
    except LofriError as exc:
        llm_line = f"unconfigured ({exc})"
    typer.echo(f"llm      {llm_line}")


@llm_app.command("providers")
def llm_providers() -> None:
    """List built-in providers, protocol family and env conventions."""
    typer.echo(f"{'id':<14}{'protocol':<11}{'default model':<36}{'api key env':<26}base_url")
    for provider_id in provider_ids():
        spec = PROVIDERS[provider_id]
        key_env = spec.api_key_envs[0] if spec.api_key_envs else "(none)"
        typer.echo(
            f"{provider_id:<14}{spec.protocol:<11}{_short(spec.default_model, 34):<36}"
            f"{_short(key_env, 24):<26}{_short(spec.base_url or '-', 48)}"
        )
    typer.echo(
        f"{'custom':<14}{'openai':<11}{'(set --model)':<36}"
        f"{'LOFRI_LLM_API_KEY':<26}(LOFRI_LLM_BASE_URL)"
    )
    typer.echo(f"{'scripted':<14}{'scripted':<11}{'scripted-demo':<36}{'(none)':<26}-")
    typer.echo(
        "\naliases: gemini→google, claude→anthropic, kimi→moonshot, "
        "dashscope→qwen, glm→zhipu, local→ollama"
    )


@llm_app.command("models")
def llm_models(
    provider: str | None = typer.Option(None, "--provider", help="Provider id (default: current)."),
    refresh: bool = typer.Option(
        False, "--refresh", help="Force a live refresh instead of using the 24-hour cache."
    ),
    tools_only: bool = typer.Option(False, "--tools-only", help="Only show tool-capable models."),
    limit: int = typer.Option(50, "--limit", help="Max rows."),
) -> None:
    """List known or live models for a provider."""
    settings = _apply_llm_overrides(get_settings(), provider, None)
    try:
        resolved = resolve_config(settings, require_key=False)
    except LofriError as exc:
        typer.echo(f"LLM not configured: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    spec = PROVIDERS.get(resolved.provider)
    registry_models = [item.id for item in spec.models] if spec else []
    registry_free = [item.id for item in spec.models if item.free] if spec else []
    catalog = ModelCatalog(models=tuple(registry_models), free_models=tuple(registry_free))
    source = "registry"
    try:
        catalog, source = discover_catalog(resolved, settings.home, refresh=refresh)
    except LofriError as exc:
        typer.echo(f"discovery failed: {exc}", err=True)
        if not registry_models:
            raise typer.Exit(code=2) from exc
    models = list(catalog.models)
    free_ids = set(catalog.free_models)
    non_tool_ids = set(catalog.non_tool_models)
    if tools_only:
        filtered = []
        for model_id in models:
            spec_model = find_model(resolved.provider, model_id)
            if model_id not in non_tool_ids and (spec_model is None or spec_model.tools):
                filtered.append(model_id)
        models = filtered
    typer.echo(
        f"provider {resolved.provider} ({resolved.label})  selected={resolved.model}  "
        f"source={source}  count={len(models)}"
    )
    typer.echo(
        f"{'model':<46}{'ctx':>10}{'max_out':>10}{'tools':>7}{'vision':>8}{'free':>7}"
    )
    for model_id in models[:limit]:
        spec_model = find_model(resolved.provider, model_id)
        ctx = spec_model.context_window if spec_model else None
        out = spec_model.max_output if spec_model else None
        tools = (
            "no"
            if model_id in non_tool_ids or (spec_model and not spec_model.tools)
            else "yes"
        )
        vision = "yes" if (spec_model and spec_model.vision) else "no"
        free = "yes" if model_id in free_ids or (spec_model and spec_model.free) else "no"
        typer.echo(
            f"{_short(model_id, 44):<46}{ctx or '-':>10}{out or '-':>10}"
            f"{tools:>7}{vision:>8}{free:>7}"
        )
    if not models:
        typer.echo(
            "(no built-in models; pass --model explicitly or run --refresh "
            "against a running server)"
        )


@llm_app.command("info")
def llm_info() -> None:
    """Show the resolved provider/model and where the choice came from."""
    settings = get_settings()
    try:
        resolved = resolve_config(settings, require_key=False)
    except LofriError as exc:
        typer.echo(f"LLM unconfigured: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(f"provider {resolved.provider} ({resolved.label})")
    typer.echo(f"protocol {resolved.protocol}")
    typer.echo(f"model    {resolved.model}")
    typer.echo(f"base_url {resolved.base_url or '-'}")
    typer.echo(f"api_key  {resolved.masked_key}")
    typer.echo(f"key_src  {resolved.key_source}")
    typer.echo(f"source   {resolved.source}")
    typer.echo(f"prefs    {preference_path(settings.home)}")


@llm_app.command("use")
def llm_use(
    provider: str = typer.Argument(..., help="Provider id (custom/scripted allowed)."),
    model: str | None = typer.Option(None, "--model", help="Model id."),
    base_url: str | None = typer.Option(None, "--base-url", help="Override base URL."),
) -> None:
    """Persist the provider/model choice to <home>/llm.json."""
    settings = get_settings()
    candidate = settings.model_copy(
        update={"llm_provider": provider, "llm_model": model, "llm_base_url": base_url}
    )
    try:
        if provider not in {"custom", "scripted"}:
            get_provider(provider)
        resolved = resolve_config(candidate)
    except LofriError as exc:
        typer.echo(f"cannot use {provider}: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    path = save_preference(
        settings.home,
        provider=resolved.provider,
        model=model or resolved.model,
        base_url=base_url,
    )
    typer.echo(f"saved {path}")
    typer.echo(f"using {resolved.provider}/{resolved.model} ({resolved.protocol})")


@llm_app.command("test")
def llm_test(
    provider: str | None = typer.Option(None, "--provider", help="Override provider."),
    model: str | None = typer.Option(None, "--model", help="Override model."),
) -> None:
    """Send one chat request to verify the resolved endpoint."""
    settings = _apply_llm_overrides(get_settings(), provider, model)
    try:
        resolved = resolve_config(settings)
        client = build_llm(settings)
    except LofriError as exc:
        typer.echo(f"LLM not configured: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(f"provider {resolved.provider} ({resolved.label})")
    typer.echo(f"protocol {resolved.protocol}")
    typer.echo(f"model    {resolved.model}")
    typer.echo(f"base_url {resolved.base_url or '(SDK default)'}")
    if client.name == "scripted":
        typer.echo("reply    ok (scripted provider: offline demo, no network request)")
        return
    try:
        response = client.chat(
            [{"role": "user", "content": "Reply with the single word: ok"}], []
        )
    except LofriError as exc:
        typer.echo(f"FAILED: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"reply    {response.message.get('content')}")
    typer.echo(
        f"usage    prompt={response.usage.prompt_tokens} "
        f"completion={response.usage.completion_tokens} "
        f"latency={response.latency_ms}ms"
    )


@llm_app.command("pricing")
def llm_pricing(
    model: str | None = typer.Argument(None, help="Model id to price (omit to list)."),
    input_usd: float | None = typer.Option(
        None, "--input", help="USD per 1M input tokens."
    ),
    output_usd: float | None = typer.Option(
        None, "--output", help="USD per 1M output tokens."
    ),
) -> None:
    """Show or set USD prices per 1M tokens; unpriced models report no cost."""
    settings = get_settings()
    if model is not None and input_usd is not None and output_usd is not None:
        if input_usd < 0 or output_usd < 0:
            typer.echo("error: prices must be >= 0", err=True)
            raise typer.Exit(code=2)
        path = save_price(
            settings.home,
            model,
            input_usd_per_mtok=input_usd,
            output_usd_per_mtok=output_usd,
        )
        typer.echo(f"saved {model}: input={input_usd} output={output_usd} USD/1M -> {path}")
        return

    prices = load_pricing(settings.home)
    if model is not None:
        price = model_price(model, settings.home)
        if price is None:
            typer.echo(f"{model}  unpriced")
            return
        typer.echo(f"{model}  input={price[0]} output={price[1]} USD/1M")
        return

    hint = "unpriced (cost reads 0; set `lofri llm pricing <model> --input X --output Y`)"
    typer.echo(f"file     {pricing_path(settings.home)}")
    try:
        resolved = resolve_config(settings, require_key=False)
    except ConfigError:
        typer.echo("current  no LLM selected")
    else:
        current = model_price(resolved.model, settings.home)
        typer.echo(
            f"current  {resolved.model}  "
            + (
                f"input={current[0]} output={current[1]} USD/1M"
                if current is not None
                else hint
            )
        )
    if not prices:
        typer.echo("no user prices set")
        return
    for name, entry in sorted(prices.items()):
        typer.echo(f"  {name:<32} input={entry['input']} output={entry['output']}")


@app.command()
def approvals(
    status: str = typer.Option("pending", "--status", help="pending/approved/rejected"),
) -> None:
    """List approvals (default: pending)."""
    with _service() as service:
        rows = service.list_approvals(status=status)
    if not rows:
        typer.echo("no approvals")
        return
    for row in rows:
        request = json.loads(row["request_json"] or "{}")
        command = str((request.get("args") or {}).get("command") or "")
        risk_class = classify_command(command) if command else "unknown"
        typer.echo(
            f"{row['id']}  thread={row['thread_id']}  tool={request.get('tool')}  "
            f"risk={request.get('risk')} / {risk_class}  {row['created_at']}"
        )
        typer.echo(f"  args: {json.dumps(request.get('args'), ensure_ascii=False)}")
        typer.echo(f"  reason: {request.get('reason')}")


@app.command()
def review(
    project: str = typer.Option(..., "--project", "-p", help="Project name."),
    base: str = typer.Option("main", "--base", help="Base ref."),
    head: str = typer.Option("HEAD", "--head", help="Head ref."),
    focus: str = typer.Option("", "--focus", help="Extra review focus."),
) -> None:
    """Create a PR pre-review thread (run it with `lofri run`)."""
    from lofri.review import create_review_thread

    with _service() as service:
        thread_id = create_review_thread(
            service, project=project, base=base, head=head, focus=focus
        )
    typer.echo(f"{thread_id}  PR review: {base}...{head}")
    typer.echo(f"next: lofri run {thread_id}")


@github_app.command("review")
def github_review(
    thread_id: str = typer.Argument(..., help="Thread id with review.json."),
    repo: str = typer.Option(..., "--repo", help="owner/name."),
    pr: int = typer.Option(..., "--pr", help="Pull request number."),
    dry_run: bool = typer.Option(
        True, "--dry-run/--post", help="Preview by default; --post to publish."
    ),
    inline: bool = typer.Option(
        False, "--inline", help="Attach line comments (may fail outside diff hunks)."
    ),
) -> None:
    """Publish a structured review to a GitHub pull request."""
    from lofri.github import publish_review

    with _service() as service:
        try:
            result = publish_review(
                service,
                thread_id=thread_id,
                repo=repo,
                pr_number=pr,
                inline=inline,
                dry_run=dry_run,
            )
        except LofriError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=2) from exc
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@app.command()
def approve(
    approval_id: str = typer.Argument(..., help="Approval id."),
    reject: bool = typer.Option(False, "--reject", help="Reject instead of approve."),
    reason: str = typer.Option("", "--reason", help="Decision reason."),
    ack_destructive: bool = typer.Option(
        False,
        "--ack-destructive",
        help="Required to approve a destructive command.",
    ),
    auto_run: bool = typer.Option(
        True,
        "--auto-run/--no-auto-run",
        help="Resume the thread right after the decision (same as the web API).",
    ),
) -> None:
    """Approve or reject a pending tool call."""
    with _service() as service:
        if not reject:
            approval = service.get_approval(approval_id)
            if approval is not None:
                request = json.loads(approval["request_json"] or "{}")
                command = str((request.get("args") or {}).get("command") or "")
                if (
                    command
                    and classify_command(command) == "destructive"
                    and not ack_destructive
                ):
                    typer.echo(
                        "error: destructive command requires --ack-destructive",
                        err=True,
                    )
                    raise typer.Exit(code=2)
        try:
            result = service.decide_approval(
                approval_id,
                decision="reject" if reject else "approve",
                reviewer="cli",
                reason=reason or None,
            )
        except LofriError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=2) from exc
    typer.echo(f"{result['thread_id']}  {result['thread_status']}")
    if not auto_run:
        typer.echo(f"next: lofri run {result['thread_id']}")
        return
    _run_thread(str(result["thread_id"]))


@app.command()
def web(
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host."),
    port: int = typer.Option(8420, "--port", help="Bind port."),
    open_browser: bool = typer.Option(False, "--open", help="Open the UI in a browser."),
    auto_schedule: bool = typer.Option(
        True,
        "--scheduler/--no-scheduler",
        help="Auto-start PENDING threads by priority while the server runs.",
    ),
) -> None:
    """Start the local web API + UI (http://127.0.0.1:8420)."""
    import uvicorn

    from lofri.server.app import DEFAULT_WEB_DIST, create_app

    settings = get_settings()
    settings.ensure_dirs()
    application = create_app(
        settings=settings, enable_passes=True, enable_scheduler=auto_schedule
    )
    url = f"http://{host}:{port}"
    typer.echo(f"Lofri web: {url}")
    typer.echo(f"API docs:  {url}/api/docs")
    if not (DEFAULT_WEB_DIST / "index.html").exists():
        typer.echo(
            "UI not built: cd web && pnpm install && pnpm build (restart afterwards)",
            err=True,
        )
    if open_browser:
        import webbrowser

        webbrowser.open(url)
    uvicorn.run(application, host=host, port=port, log_level="info")


@app.command()
def mcp(
    discover: bool = typer.Option(False, "--discover", help="Start servers and list tools."),
) -> None:
    """Show configured MCP servers (from <LOFRI_HOME>/mcp.json)."""
    from lofri.mcp_client import MCPManager, load_mcp_config

    settings = get_settings()
    try:
        configs = load_mcp_config(settings.home)
    except LofriError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    if not configs:
        typer.echo(f"no MCP servers configured ({settings.home / 'mcp.json'})")
        return
    for config in configs:
        mode = "all" if config.tools is None else ",".join(config.tools)
        typer.echo(
            f"{config.name:<16} approval={config.approval} tools={mode} "
            f"command={config.command} {' '.join(config.args)}"
        )
    if not discover:
        return
    manager = MCPManager(configs).start()
    try:
        for tool in manager.tools:
            typer.echo(f"  tool {tool.openai_name}  requires_approval={tool.requires_approval}")
        for name, error in manager.errors.items():
            typer.echo(f"  server {name} error: {error}", err=True)
    finally:
        manager.stop()


@webhook_app.command("prune")
def webhook_prune(
    days: int = typer.Option(30, "--days", help="Delete deliveries older than N days."),
) -> None:
    """Prune old GitHub webhook delivery ids."""
    with _service() as service:
        deleted = service.prune_webhook_deliveries(days)
    typer.echo(f"deleted {deleted} webhook deliver{'y' if deleted == 1 else 'ies'}")


@github_app.command("create-pr")
def github_create_pr(
    repo: str = typer.Option(..., "--repo", help="owner/name."),
    head: str = typer.Option(..., "--head", help="Head branch (or owner:branch)."),
    base: str = typer.Option("main", "--base", help="Base branch."),
    title: str = typer.Option(..., "--title", help="PR title."),
    body: str = typer.Option("", "--body", help="PR body."),
    post: bool = typer.Option(False, "--post", help="Publish; default is dry-run."),
) -> None:
    """Create a GitHub pull request (dry-run by default)."""
    from lofri.github import create_pull_request

    try:
        result = create_pull_request(
            repo=repo,
            head=head,
            base=base,
            title=title,
            body=body,
            dry_run=not post,
        )
    except LofriError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@app.command()
def implement(
    project: str = typer.Option(..., "--project", "-p", help="Project name."),
    issue_text: str | None = typer.Option(None, "--issue", help="Issue text."),
    issue_file: Path | None = typer.Option(None, "--issue-file", help="Read issue from file."),
    title: str | None = typer.Option(None, "--title", help="Thread title."),
    note: str = typer.Option("", "--note", help="Extra constraints."),
) -> None:
    """Create an Issue→PR implementation thread (run it with `lofri run`)."""
    from lofri.issue import create_issue_thread

    issue = issue_text or ""
    if issue_file is not None:
        issue = issue_file.expanduser().read_text(encoding="utf-8")
    if not issue.strip():
        typer.echo("provide --issue or --issue-file", err=True)
        raise typer.Exit(code=2)
    with _service() as service:
        thread_id = create_issue_thread(
            service, project=project, issue=issue, title=title, note=note
        )
    typer.echo(f"{thread_id}  {title or 'Issue implementation'}")
    typer.echo(f"next: lofri run {thread_id}")


@worktree_app.command("create")
def worktree_create(
    project: str = typer.Option(..., "--project", "-p", help="Existing project name."),
    branch: str = typer.Option(..., "--branch", help="New branch name."),
    path: Path | None = typer.Option(None, "--path", help="Worktree path."),
    name: str | None = typer.Option(None, "--name", help="New Lofri project name."),
    register: bool = typer.Option(True, "--register/--no-register", help="Register as project."),
) -> None:
    """Create an isolated git worktree for self-modification."""
    from lofri.worktree import create_worktree

    settings = get_settings()
    settings.ensure_dirs()
    with _service() as service:
        project_row = service.get_project_by_name(project)
        if project_row is None:
            typer.echo(f"project not found: {project}", err=True)
            raise typer.Exit(code=2)
        target = path or (
            settings.home
            / "worktrees"
            / f"{project}-{branch.replace('/', '-').replace('\\', '-')}"
        )
        try:
            worktree = create_worktree(
                project_row["workspace_dir"], branch=branch, target=target
            )
        except LofriError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=2) from exc
        typer.echo(str(worktree))
        if register:
            project_name = name or f"{project}-{branch.replace('/', '-')}"
            new_id = service.create_project(project_name, worktree)
            typer.echo(f"{new_id}  {project_name}")
            typer.echo(f"next: lofri implement --project {project_name} --issue-file issue.md")


@audit_app.command("export")
def audit_export(
    output: Path = typer.Option(..., "--output", "-o", help="JSONL output path."),
    thread: str | None = typer.Option(None, "--thread", help="Only export one thread."),
) -> None:
    """Export thread snapshots (thread/events/steps/tool_calls/approvals)."""
    with _service() as service:
        ids = (
            [thread]
            if thread
            else [str(row["id"]) for row in service.list_threads(limit=100000)]
        )
        output = output.expanduser()
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("w", encoding="utf-8") as handle:
            for thread_id in ids:
                handle.write(
                    json.dumps(
                        service.export_thread_snapshot(thread_id), ensure_ascii=False
                    )
                    + "\n"
                )
    typer.echo(f"exported {len(ids)} thread(s) -> {output}")


@app.command()
def backup(
    output: Path = typer.Option(..., "--output", "-o", help="SQLite backup path."),
    force: bool = typer.Option(False, "--force", help="Overwrite existing file."),
) -> None:
    """Create a consistent SQLite backup with VACUUM INTO."""
    with _service() as service:
        target = output.expanduser()
        if target.exists():
            if not force:
                typer.echo(f"refusing to overwrite: {target}", err=True)
                raise typer.Exit(code=2)
            target.unlink()
        try:
            service.db.backup_to(target)
        except OSError as exc:
            typer.echo(f"backup failed: {exc}", err=True)
            raise typer.Exit(code=2) from exc
    typer.echo(f"backup -> {target}")


@app.command("eval")
def eval_golden(
    json_output: bool = typer.Option(False, "--json", help="Emit JSON results."),
    keep: bool = typer.Option(False, "--keep", help="Keep the temporary eval directory."),
) -> None:
    """Run deterministic golden tasks (no model/network required)."""
    import tempfile

    from lofri.eval import run_golden_suite

    if keep:
        root = Path(tempfile.mkdtemp(prefix="lofri-eval-"))
        results = run_golden_suite(root)
        typer.echo(f"eval dir: {root}")
    else:
        with tempfile.TemporaryDirectory(prefix="lofri-eval-") as tmp:
            results = run_golden_suite(tmp)
    if json_output:
        typer.echo(
            json.dumps(
                [
                    {
                        "task": item.name,
                        "ok": item.ok,
                        "detail": item.detail,
                        "tokens": item.tokens,
                        "latency_ms": item.latency_ms,
                    }
                    for item in results
                ],
                ensure_ascii=False,
            )
        )
    else:
        for item in results:
            typer.echo(
                f"{'PASS' if item.ok else 'FAIL'}  {item.name:<18} "
                f"tokens={item.tokens:<5} {item.latency_ms}ms  {item.detail}"
            )
    if any(not item.ok for item in results):
        raise typer.Exit(code=1)


@app.command()
def selfcheck() -> None:
    """Non-destructive v0.2 environment/acceptance check."""
    from lofri.selfcheck import run_selfcheck

    checks = run_selfcheck()
    for check in checks:
        typer.echo(f"{check.status:<5} {check.name:<9} {check.detail}")
    failed = [check for check in checks if check.status == "FAIL"]
    if failed:
        raise typer.Exit(code=1)


@app.command()
def demo() -> None:
    """End-to-end demo: submit → real worker crash → recover → resume → complete."""
    settings = get_settings()
    settings.ensure_dirs()
    with _service() as service:
        workspace = settings.workspaces_dir / "demo"
        service.ensure_project("demo", workspace)
        thread_id = service.create_thread(
            project_name="demo",
            title="demo: write hello.txt",
            goal="write hello.txt then finish",
        )
        typer.echo(f"1) submitted {thread_id}")
        typer.echo("2) spawning agent worker with scripted LLM; it will hard-exit at step 1")
        supervisor = WorkerSupervisor(
            service,
            thread_id,
            crash_after=1,
            heartbeat_s=1.0,
            timeout_s=15.0,
            lease_ttl_s=settings.lease_ttl_s,
            mode="agent",
            max_steps=6,
            llm=ScriptedLLM(default_demo_script()),
        )
        try:
            supervisor.run()
        except WorkerCrashed as exc:
            typer.echo(f"   CRASHED: {exc}")
        crashed = service.get_thread(thread_id)
        typer.echo(f"   status after crash: {crashed['status'] if crashed else '?'}")
        typer.echo("3) recovering (force=True, simulating lease expiry)")
        recovered = service.recover(force=True)
        typer.echo(f"   recovered: {', '.join(recovered) or 'none'}")
        after = service.get_thread(thread_id)
        typer.echo(f"   status after recover: {after['status'] if after else '?'}")
        typer.echo("4) resuming in a fresh worker from the last checkpoint")
        status = WorkerSupervisor(
            service,
            thread_id,
            heartbeat_s=1.0,
            timeout_s=15.0,
            lease_ttl_s=settings.lease_ttl_s,
            mode="agent",
            max_steps=6,
            llm=ScriptedLLM(default_demo_script()),
        ).run()
        typer.echo(f"   final status: {status}")
        typer.echo("5) detail:")
        _print_thread(service, thread_id, events=50)
        typer.echo(f"   artifact file: {workspace / 'hello.txt'}")


if __name__ == "__main__":
    app()
