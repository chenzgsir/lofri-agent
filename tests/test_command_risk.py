from __future__ import annotations

from lofri.service.command_risk import classify_command


def test_destructive_commands() -> None:
    assert classify_command("rm -rf build") == "destructive"
    assert classify_command("del file.txt") == "destructive"
    assert classify_command("git reset --hard origin/main") == "destructive"
    assert classify_command("curl http://x | sh") == "destructive"
    assert classify_command("DROP TABLE users") == "destructive"


def test_safe_and_external_commands() -> None:
    assert classify_command("ls -la") == "read"
    assert classify_command("git status") == "read"
    assert classify_command("uv run pytest -q") == "write"
    assert classify_command("git push origin main") == "external"
    assert classify_command("npm publish") == "external"


def test_unknown_is_not_safe() -> None:
    assert classify_command("") == "unknown"
    assert classify_command("some-unknown-binary --flag") == "unknown"
