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
    assert "schema   v1" in init.output
    doctor = runner.invoke(app, ["doctor"])
    assert doctor.exit_code == 0, doctor.output
    assert "journal  wal" in doctor.output
