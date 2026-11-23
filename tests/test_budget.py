from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lofri.cli import app
from lofri.config import Settings
from lofri.errors import ConfigError, ConflictError, WorkerCrashed
from lofri.llm.client import LLMResponse, LLMUsage, ScriptedLLM
from lofri.llm.registry import model_price, save_price, usage_usd
from lofri.runner.supervisor import DEFAULT_MAX_STEPS, WorkerSupervisor
from lofri.service.capabilities import prepare_run
from lofri.service.thread_service import ThreadService


def _finish_turn(tokens: int = 100) -> LLMResponse:
    return LLMResponse(
        message={
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_finish_budget",
                    "type": "function",
                    "function": {
                        "name": "finish",
                        "arguments": json.dumps({"summary": "budget test done"}),
                    },
                }
            ],
        },
        usage=LLMUsage(
            prompt_tokens=tokens,
            completion_tokens=tokens,
            total_tokens=tokens * 2,
        ),
        finish_reason="tool_calls",
        latency_ms=1,
    )


def _thread(
    service: ThreadService,
    settings: Settings,
    *,
    budget_tokens: int = 200_000,
    budget_usd: float = 0.0,
    max_wall_seconds: int = 1800,
) -> str:
    service.ensure_project("budget", settings.workspaces_dir / "budget")
    return service.create_thread(
        project_name="budget",
        title="budget",
        goal="spend then finish",
        budget_tokens=budget_tokens,
        budget_usd=budget_usd,
        max_wall_seconds=max_wall_seconds,
    )


def _agent(
    service: ThreadService, thread_id: str, script: list[LLMResponse]
) -> WorkerSupervisor:
    return WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=6,
        heartbeat_s=0.2,
        timeout_s=30.0,
        lease_ttl_s=30.0,
        llm=ScriptedLLM(script),
    )


def test_token_budget_suspends_and_releases_lease(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings, budget_tokens=50)
    assert _agent(service, thread_id, [_finish_turn()]).run() == "SUSPENDED"

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "SUSPENDED"
    assert int(row["used_tokens"]) <= 50
    assert service.recover_leases() == []
    assert not [
        step for step in service.list_steps(thread_id) if step["status"] == "running"
    ]
    types = [event.type for event in service.list_events(thread_id, limit=1000)]
    assert "budget.exhausted" in types
    assert "thread.suspended" in types
    assert "worker.exited" in types

    # A budget stop is not a crash: recovery must not silently requeue it.
    assert service.recover() == []
    assert service.recover(force=True) == []
    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "SUSPENDED"


def test_wall_clock_budget_suspends(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings, max_wall_seconds=1)
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="fake",
        steps=4,
        sleep_s=1.5,
        heartbeat_s=0.2,
        timeout_s=30.0,
        lease_ttl_s=30.0,
    )
    assert supervisor.run() == "SUSPENDED"
    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "SUSPENDED"
    assert service.recover_leases() == []
    events = [event.type for event in service.list_events(thread_id, limit=1000)]
    assert "budget.exhausted" in events


def test_cost_budget_suspends(
    service: ThreadService, settings: Settings
) -> None:
    save_price(
        settings.home, "scripted-demo", input_usd_per_mtok=1000.0, output_usd_per_mtok=1000.0
    )
    thread_id = _thread(service, settings, budget_usd=0.05)
    assert _agent(service, thread_id, [_finish_turn()]).run() == "SUSPENDED"
    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "SUSPENDED"
    assert float(row["used_usd"]) <= 0.05


def test_resume_requires_headroom_then_continues(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings, budget_tokens=50)
    assert _agent(service, thread_id, [_finish_turn()]).run() == "SUSPENDED"

    with pytest.raises(ConflictError, match="still exhausted"):
        service.resume(thread_id)
    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "SUSPENDED"

    assert service.resume(thread_id, budget_tokens=100_000) == "PENDING"
    assert _agent(service, thread_id, [_finish_turn(), _finish_turn()]).run() == "COMPLETED"
    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "COMPLETED"
    types = [event.type for event in service.list_events(thread_id, limit=1000)]
    assert "budget.updated" in types


def test_resume_rejects_non_suspended_thread(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings)
    with pytest.raises(ConflictError, match="expected SUSPENDED"):
        service.resume(thread_id, budget_tokens=999)


def test_priced_usage_is_recorded_and_unpriced_is_flagged(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings)
    service.record_usage(
        thread_id,
        None,
        model="scripted-demo",
        prompt_tokens=1_000_000,
        completion_tokens=1_000_000,
        total_tokens=2_000_000,
    )
    summary = service.usage_summary(thread_id)
    assert summary["priced"] is False
    assert summary["usd"] == 0.0

    save_price(
        settings.home, "scripted-demo", input_usd_per_mtok=2.0, output_usd_per_mtok=6.0
    )
    assert model_price("scripted-demo", settings.home) == (2.0, 6.0)
    assert usage_usd(
        "scripted-demo", settings.home, prompt_tokens=1_000_000, completion_tokens=500_000
    ) == pytest.approx(5.0)

    service.record_usage(
        thread_id,
        None,
        model="scripted-demo",
        prompt_tokens=1_000_000,
        completion_tokens=500_000,
        total_tokens=1_500_000,
    )
    summary = service.usage_summary(thread_id)
    assert summary["priced"] is True
    assert summary["usd"] == pytest.approx(5.0)
    row = service.get_thread(thread_id)
    assert row is not None and float(row["used_usd"]) == pytest.approx(5.0)


def test_unknown_model_stays_unpriced(settings: Settings) -> None:
    assert model_price("some-gateway-alias", settings.home) is None
    assert (
        usage_usd(
            "some-gateway-alias", settings.home, prompt_tokens=1000, completion_tokens=1000
        )
        is None
    )


def _cli_env(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setenv("LOFRI_HOME", str(settings.home))
    monkeypatch.setenv("LOFRI_DB_NAME", settings.db_name)


def test_cli_pricing_set_and_list(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cli_env(monkeypatch, settings)
    runner = CliRunner()
    listed = runner.invoke(app, ["llm", "pricing"])
    assert listed.exit_code == 0, listed.output
    assert "no LLM selected" in listed.output
    assert "no user prices set" in listed.output

    saved = runner.invoke(
        app,
        ["llm", "pricing", "deepseek-v4.1-flash", "--input", "0.5", "--output", "1.5"],
    )
    assert saved.exit_code == 0, saved.output
    assert "saved deepseek-v4.1-flash" in saved.output
    assert (settings.home / "pricing.json").exists()

    shown = runner.invoke(app, ["llm", "pricing", "deepseek-v4.1-flash"])
    assert shown.exit_code == 0, shown.output
    assert "input=0.5 output=1.5" in shown.output

    bad = runner.invoke(
        app, ["llm", "pricing", "x", "--input", "-1", "--output", "2"]
    )
    assert bad.exit_code == 2
    assert "prices must be >= 0" in bad.output


def test_cli_submit_budget_and_show(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cli_env(monkeypatch, settings)
    service.ensure_project("budget", settings.workspaces_dir / "budget")
    runner = CliRunner()
    submitted = runner.invoke(
        app,
        [
            "submit",
            "capped task",
            "-p",
            "budget",
            "--no-isolate",
            "--budget-tokens",
            "1234",
            "--budget-usd",
            "2.5",
            "--max-wall-seconds",
            "60",
        ],
    )
    assert submitted.exit_code == 0, submitted.output
    thread_id = submitted.output.strip()
    row = service.get_thread(thread_id)
    assert row is not None
    assert int(row["budget_tokens"]) == 1234
    assert float(row["budget_usd"]) == 2.5
    assert int(row["max_wall_seconds"]) == 60

    shown = runner.invoke(app, ["show", thread_id, "--events", "1"])
    assert shown.exit_code == 0, shown.output
    assert "0 / 1234" in shown.output
    assert "unpriced" in shown.output
    assert "wall 60s" in shown.output


def test_cli_resume_without_headroom_is_clean_error(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cli_env(monkeypatch, settings)
    thread_id = _thread(service, settings, budget_tokens=50)
    assert _agent(service, thread_id, [_finish_turn()]).run() == "SUSPENDED"

    result = CliRunner().invoke(app, ["resume", thread_id, "--no-run"])
    assert result.exit_code == 2, result.output
    assert "still exhausted" in result.output
    assert "Traceback" not in result.output


def _work_turn(index: int, *, prompt: int = 1, completion: int = 1) -> LLMResponse:
    """Real work that never finishes, so the step cap is what stops the run."""
    return LLMResponse(
        message={
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": f"call_work_{index}",
                    "type": "function",
                    "function": {"name": "fs_list", "arguments": json.dumps({"path": "."})},
                }
            ],
        },
        usage=LLMUsage(
            prompt_tokens=prompt, completion_tokens=completion, total_tokens=prompt + completion
        ),
        finish_reason="tool_calls",
        latency_ms=1,
    )


def _burn_to_step_cap(service: ThreadService, settings: Settings, cap: int) -> str:
    thread_id = _thread(service, settings)
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=cap,
        heartbeat_s=0.2,
        timeout_s=30.0,
        lease_ttl_s=30.0,
        llm=ScriptedLLM([_work_turn(i) for i in range(cap)]),
    )
    assert supervisor.run() == "SUSPENDED"
    return thread_id


def _resume_agent(
    service: ThreadService, thread_id: str, script: list[LLMResponse]
) -> WorkerSupervisor:
    return WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=None,
        heartbeat_s=0.2,
        timeout_s=30.0,
        lease_ttl_s=30.0,
        llm=ScriptedLLM(script),
    )


def test_explicit_step_cap_is_persisted_on_the_thread(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings)
    assert _agent(service, thread_id, [_finish_turn()]).run() == "COMPLETED"
    row = service.get_thread(thread_id)
    assert row is not None and int(row["max_steps"]) == 6


def test_default_step_cap_is_persisted_for_a_fresh_thread(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings)
    assert _resume_agent(service, thread_id, [_finish_turn()]).run() == "COMPLETED"
    row = service.get_thread(thread_id)
    assert row is not None and int(row["max_steps"]) == DEFAULT_MAX_STEPS


def test_resume_without_step_headroom_is_an_actionable_error(
    service: ThreadService, settings: Settings
) -> None:
    """A step-capped stop used to re-suspend silently 0.3s after resume."""
    thread_id = _burn_to_step_cap(service, settings, 14)
    row = service.get_thread(thread_id)
    assert row is not None
    assert int(row["max_steps"]) == 14
    assert int(row["last_step_no"]) >= 14

    with pytest.raises(ConflictError, match="step budget still exhausted"):
        service.resume(thread_id)
    assert service.resume(thread_id, max_steps=40) == "PENDING"
    row = service.get_thread(thread_id)
    assert row is not None and int(row["max_steps"]) == 40


def test_resume_inherits_the_saved_step_cap_and_keeps_working(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _burn_to_step_cap(service, settings, 14)
    service.resume(thread_id, max_steps=40)
    turns = sum(
        1 for m in service.list_messages(thread_id) if m.get("role") == "assistant"
    )
    script = [_work_turn(i) for i in range(turns)] + [_finish_turn()]

    assert _resume_agent(service, thread_id, script).run() == "COMPLETED"
    reasons = [
        str(event.payload.get("reason", ""))
        for event in service.list_events(thread_id, limit=1000)
        if event.type == "thread.suspended"
    ]
    assert not any("max steps reached (12)" in reason for reason in reasons)


def test_saved_step_cap_survives_a_real_worker_crash(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings)
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="fake",
        steps=6,
        crash_after=2,
        max_steps=40,
        heartbeat_s=0.2,
        timeout_s=30.0,
        lease_ttl_s=30.0,
    )
    with pytest.raises(WorkerCrashed):
        supervisor.run()
    row = service.get_thread(thread_id)
    assert row is not None and int(row["max_steps"]) == 40

    assert service.recover(force=True) == [thread_id]
    resumed = WorkerSupervisor(
        service,
        thread_id,
        mode="fake",
        steps=6,
        max_steps=None,
        heartbeat_s=0.2,
        timeout_s=30.0,
        lease_ttl_s=30.0,
    )
    assert resumed.run() == "COMPLETED"


def test_suspended_guard_points_at_resume_not_recover(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _burn_to_step_cap(service, settings, 14)
    with pytest.raises(ConflictError) as exc:
        _resume_agent(service, thread_id, [_finish_turn()]).run()
    assert "lofri resume" in str(exc.value)
    assert "recover --force" not in str(exc.value)

def _costly_turns(count: int) -> list[LLMResponse]:
    return [_work_turn(i, prompt=2000, completion=200) for i in range(count)]


def _braked_thread(service: ThreadService, settings: Settings, budget: int) -> str:
    thread_id = _thread(service, settings, budget_tokens=budget)
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=20,
        heartbeat_s=0.2,
        timeout_s=30.0,
        lease_ttl_s=30.0,
        llm=ScriptedLLM(_costly_turns(10)),
    )
    assert supervisor.run() == "SUSPENDED"
    return thread_id


def test_brake_stops_before_the_cap_instead_of_past_it(
    service: ThreadService, settings: Settings
) -> None:
    """A 5000-token cap used to stop at 7736 because the brake ran after payment."""
    thread_id = _braked_thread(service, settings, 5000)
    row = service.get_thread(thread_id)
    assert row is not None
    used = int(row["used_tokens"])
    assert 0 < used <= 5000, "the brake must make progress but never cross the cap"

    exhausted = [
        event
        for event in service.list_events(thread_id, limit=1000)
        if event.type == "budget.exhausted"
    ]
    assert exhausted
    projected = exhausted[-1].payload.get("projected_tokens")
    assert isinstance(projected, int) and projected > 0
    assert "cannot fit the next call" in str(exhausted[-1].payload.get("error"))


def test_resume_needs_room_for_the_next_call_not_just_headroom(
    service: ThreadService, settings: Settings
) -> None:
    """Stopping under the cap must not turn resume into a silent no-progress loop."""
    thread_id = _braked_thread(service, settings, 5000)
    row = service.get_thread(thread_id)
    assert row is not None and int(row["used_tokens"]) < 5000

    with pytest.raises(ConflictError, match="still exhausted"):
        service.resume(thread_id)
    assert service.resume(thread_id, budget_tokens=40_000) == "PENDING"

    turns = sum(
        1 for m in service.list_messages(thread_id) if m.get("role") == "assistant"
    )
    script = _costly_turns(turns) + [_finish_turn()]
    assert _resume_agent(service, thread_id, script).run() == "COMPLETED"


def test_generous_budget_does_not_brake_early(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings, budget_tokens=200_000)
    script = _costly_turns(3) + [_finish_turn()]
    assert _resume_agent(service, thread_id, script).run() == "COMPLETED"
    row = service.get_thread(thread_id)
    assert row is not None and int(row["used_tokens"]) == 3 * 2200 + 200


def test_usd_cap_on_an_unpriced_model_refuses_to_run(
    service: ThreadService, settings: Settings
) -> None:
    """Unpriced usage records 0, so a USD cap would silently protect nothing."""
    thread_id = _thread(service, settings, budget_usd=0.05)
    scripted = settings.model_copy(update={"llm_provider": "scripted"})
    with pytest.raises(ConfigError, match="cost budget cannot be enforced") as exc:
        prepare_run(service, thread_id, settings=scripted)
    assert "lofri llm pricing scripted-demo" in str(exc.value)
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "PENDING"
    assert int(row["used_tokens"]) == 0


def test_registering_a_price_makes_the_usd_cap_runnable(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings, budget_usd=0.05)
    scripted = settings.model_copy(update={"llm_provider": "scripted"})
    save_price(settings.home, "scripted-demo", input_usd_per_mtok=1.0, output_usd_per_mtok=2.0)
    assert prepare_run(service, thread_id, settings=scripted) is not None


def test_no_usd_cap_needs_no_price(service: ThreadService, settings: Settings) -> None:
    thread_id = _thread(service, settings)
    assert prepare_run(service, thread_id, settings=settings) is not None


def _usd_braked_thread(service: ThreadService, settings: Settings, budget: float) -> str:
    save_price(settings.home, "scripted-demo", input_usd_per_mtok=1.0, output_usd_per_mtok=2.0)
    thread_id = _thread(service, settings, budget_usd=budget)
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=20,
        heartbeat_s=0.2,
        timeout_s=30.0,
        lease_ttl_s=30.0,
        llm=ScriptedLLM(_costly_turns(10)),
    )
    assert supervisor.run() == "SUSPENDED"
    return thread_id


def test_usd_brake_stops_before_the_cap_instead_of_past_it(
    service: ThreadService, settings: Settings
) -> None:
    """The cost brake used to fire only after the crossing call was paid (+80%)."""
    thread_id = _usd_braked_thread(service, settings, 0.006)
    row = service.get_thread(thread_id)
    assert row is not None
    used = float(row["used_usd"])
    assert 0 < used <= 0.006, "the brake must make progress but never cross the cap"

    exhausted = [
        event
        for event in service.list_events(thread_id, limit=1000)
        if event.type == "budget.exhausted"
    ]
    assert exhausted
    projected = exhausted[-1].payload.get("projected_usd")
    assert isinstance(projected, float) and projected > 0
    assert "cost budget cannot fit the next call" in str(exhausted[-1].payload.get("error"))


def test_usd_resume_needs_room_for_the_next_call(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _usd_braked_thread(service, settings, 0.006)
    row = service.get_thread(thread_id)
    assert row is not None and float(row["used_usd"]) < 0.006

    with pytest.raises(ConflictError, match="cost budget still exhausted"):
        service.resume(thread_id)
    assert service.resume(thread_id, budget_usd=1.0) == "PENDING"

    turns = sum(
        1 for m in service.list_messages(thread_id) if m.get("role") == "assistant"
    )
    script = _costly_turns(turns) + [_finish_turn()]
    assert _resume_agent(service, thread_id, script).run() == "COMPLETED"


def test_generous_usd_budget_does_not_brake_early(
    service: ThreadService, settings: Settings
) -> None:
    save_price(settings.home, "scripted-demo", input_usd_per_mtok=1.0, output_usd_per_mtok=2.0)
    thread_id = _thread(service, settings, budget_usd=1.0)
    script = _costly_turns(3) + [_finish_turn()]
    assert _resume_agent(service, thread_id, script).run() == "COMPLETED"
    row = service.get_thread(thread_id)
    assert row is not None
    expected = ((3 * 2000 + 100) * 1.0 + (3 * 200 + 100) * 2.0) / 1_000_000
    assert float(row["used_usd"]) == pytest.approx(expected)
