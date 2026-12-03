from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from lofri.cli import app


def test_demo_end_to_end(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("LOFRI_HOME", str(tmp_path / "home"))
    result = CliRunner().invoke(app, ["demo"])
    assert result.exit_code == 0, result.output
    assert "final status: COMPLETED" in result.output
    assert "CRASHED" in result.output
    assert "recovered:" in result.output


def test_init_and_doctor(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("LOFRI_HOME", str(tmp_path / "home"))
    runner = CliRunner()
    init = runner.invoke(app, ["init"])
    assert init.exit_code == 0, init.output
    assert "schema   v14" in init.output
    doctor = runner.invoke(app, ["doctor"])
    assert doctor.exit_code == 0, doctor.output
    assert "journal  wal" in doctor.output


def test_llm_provider_commands(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("LOFRI_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    runner = CliRunner()

    providers = runner.invoke(app, ["llm", "providers"])
    assert providers.exit_code == 0, providers.output
    assert "deepseek" in providers.output
    assert "anthropic" in providers.output

    models = runner.invoke(app, ["llm", "models", "--provider", "deepseek"])
    assert models.exit_code == 0, models.output
    assert "deepseek-chat" in models.output

    use = runner.invoke(app, ["llm", "use", "deepseek", "--model", "deepseek-reasoner"])
    assert use.exit_code == 0, use.output
    assert "saved" in use.output

    info = runner.invoke(app, ["llm", "info"])
    assert info.exit_code == 0, info.output
    assert "provider deepseek (DeepSeek)" in info.output
    assert "model    deepseek-reasoner" in info.output
    assert "api_key  set" in info.output

    scripted = runner.invoke(app, ["llm", "test", "--provider", "scripted"])
    assert scripted.exit_code == 0, scripted.output
    assert "scripted provider" in scripted.output


def test_project_set_missing_project_reports_clean_error(
    tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("LOFRI_HOME", str(tmp_path / "home"))
    runner = CliRunner()
    assert runner.invoke(app, ["init"]).exit_code == 0

    missing = runner.invoke(app, ["project", "set", "ghost", "--sandbox", "os"])
    assert missing.exit_code == 2, missing.output
    assert "error: project not found: ghost" in missing.output
    assert "Traceback" not in missing.output
    assert missing.exception is None or isinstance(missing.exception, SystemExit)

    added = runner.invoke(app, ["project", "add", "demo", "--path", str(tmp_path / "ws")])
    assert added.exit_code == 0, added.output
    ok = runner.invoke(app, ["project", "set", "demo", "--sandbox", "local"])
    assert ok.exit_code == 0, ok.output
    assert '"sandbox": "local"' in ok.output




