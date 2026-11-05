"""Lofri command line interface (typer)."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import typer

from lofri import __version__
from lofri.config import get_settings
from lofri.errors import (
    LeaseLost,
    LofriError,
    SimulatedCrash,
    WorkerCrashed,
    WorkerTimeout,
)
from lofri.runner.fake import FakeRunner
from lofri.runner.supervisor import WorkerSupervisor
from lofri.service.thread_service import ThreadService, service_for
from lofri.store.migrate import current_version

app = typer.Typer(
    help="Lofri — local-first, durable agent runtime.",
    no_args_is_help=True,
    add_completion=False,
)
project_app = typer.Typer(help="Manage projects.")
app.add_typer(project_app, name="project")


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


@contextmanager
def _service() -> Iterator[ThreadService]:
    settings = get_settings()
    settings.ensure_dirs()
    service = service_for(settings)
    try:
        yield service
    finally:
        service.db.close()


def _print_thread(service: ThreadService, thread_id: str, *, events: int = 20) -> None:
    thread = service.get_thread(thread_id)
    if thread is None:
        typer.echo(f"thread not found: {thread_id}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"thread   {thread['id']}")
    typer.echo(f"title    {thread['title']}")
    typer.echo(f"project  {thread['project_name']}")
    typer.echo(f"status   {thread['status']}  (attempt {thread['attempt']})")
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
            typer.echo(f"{project['id']}  {project['name']:<16} {project['workspace_dir']}")


@app.command()
def submit(
    title: str = typer.Argument(..., help="Thread title."),
    project: str = typer.Option(..., "--project", "-p", help="Project name."),
    input_text: str = typer.Option("", "--input", help="Goal text (defaults to title)."),
    priority: int = typer.Option(1, "--priority", help="Higher runs first."),
) -> None:
    """Submit a thread (task)."""
    with _service() as service:
        thread_id = service.create_thread(
            project_name=project,
            title=title,
            goal=input_text or title,
            priority=priority,
        )
        typer.echo(thread_id)


@app.command()
def run(
    thread_id: str = typer.Argument(..., help="Thread id."),
    steps: int = typer.Option(3, "--steps", help="Total steps."),
    crash_after: int | None = typer.Option(
        None, "--crash-after", help="Worker hard-exits at this step (real process crash)."
    ),
    in_process: bool = typer.Option(
        False, "--in-process", help="Use the in-process fake runner (no subprocess)."
    ),
    heartbeat: float = typer.Option(5.0, "--heartbeat", help="Worker ping interval (seconds)."),
    timeout: float = typer.Option(
        30.0, "--timeout", help="Kill worker after inactivity (seconds)."
    ),
) -> None:
    """Run a thread in a worker subprocess (default) or in-process fake runner."""
    settings = get_settings()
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

        supervisor = WorkerSupervisor(
            service,
            thread_id,
            steps=steps,
            crash_after=crash_after,
            heartbeat_s=heartbeat,
            timeout_s=timeout,
            lease_ttl_s=settings.lease_ttl_s,
        )
        try:
            status = supervisor.run()
        except WorkerCrashed as exc:
            typer.echo(f"CRASHED: {exc} (exit code {exc.exit_code})", err=True)
            typer.echo("state is RUNNING; run `lofri recover --force`.", err=True)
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
def show(
    thread_id: str = typer.Argument(..., help="Thread id."),
    events: int = typer.Option(20, "--events", help="How many events to print."),
) -> None:
    """Show thread detail, steps, artifacts and recent events."""
    with _service() as service:
        _print_thread(service, thread_id, events=events)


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
    typer.echo(
        f"worker   heartbeat {settings.worker_heartbeat_s}s, "
        f"timeout {settings.worker_timeout_s}s"
    )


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
        typer.echo("2) spawning worker subprocess; it will hard-exit at step 1 (kill -9 semantics)")
        supervisor = WorkerSupervisor(
            service,
            thread_id,
            steps=3,
            crash_after=1,
            heartbeat_s=1.0,
            timeout_s=15.0,
            lease_ttl_s=settings.lease_ttl_s,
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
            steps=3,
            heartbeat_s=1.0,
            timeout_s=15.0,
            lease_ttl_s=settings.lease_ttl_s,
        ).run()
        typer.echo(f"   final status: {status}")
        typer.echo("5) detail:")
        _print_thread(service, thread_id, events=50)
        typer.echo(f"   artifact file: {workspace / 'hello.txt'}")


if __name__ == "__main__":
    app()
