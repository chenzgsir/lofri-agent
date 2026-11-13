from __future__ import annotations

from pathlib import Path

from lofri.config import Settings
from lofri.service.thread_service import ThreadService
from lofri.tools.runtime import execute_tool


def test_isolated_workspace_copies_seed_and_keeps_project_clean(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    project_workspace = tmp_path / "iso-project"
    project_workspace.mkdir()
    (project_workspace / "seed.txt").write_text("seed", encoding="utf-8")
    service.ensure_project("iso", project_workspace)
    thread_id = service.create_thread(
        project_name="iso",
        title="isolated",
        goal="write result.txt",
        isolate_workspace=True,
    )
    row = service.get_thread(thread_id)
    assert row is not None
    isolated = Path(str(row["workspace_dir"]))
    assert isolated != project_workspace
    assert (isolated / "seed.txt").read_text(encoding="utf-8") == "seed"
    execute_tool(
        service,
        thread_id,
        None,
        "fs_write",
        {"path": "result.txt", "content": "isolated"},
    )
    assert (isolated / "result.txt").read_text(encoding="utf-8") == "isolated"
    assert not (project_workspace / "result.txt").exists()
