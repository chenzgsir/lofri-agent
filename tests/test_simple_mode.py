from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lofri.config import Settings
from lofri.errors import ConflictError, LofriError
from lofri.llm.client import LLMResponse, ScriptedLLM
from lofri.server.app import _looks_like_question, create_app
from lofri.service.thread_service import ThreadService
from lofri.store import Database, apply_migrations


def _client(tmp_path: Path, *, factory) -> tuple[TestClient, ThreadService]:
    settings = Settings(
        home=tmp_path / "home",
        db_name="simple.db",
        llm_provider="scripted",
        _env_file=None,
    )  # type: ignore[call-arg]
    settings.ensure_dirs()
    db = Database(settings.db_path)
    apply_migrations(db)
    threads = ThreadService(db, home=settings.home)
    app = create_app(settings=settings, service=threads, llm_factory=factory)
    return TestClient(app), threads


def test_question_heuristic() -> None:
    assert _looks_like_question("你好")
    assert _looks_like_question("什么是 Superagent？")
    assert _looks_like_question("你好，用一句话介绍你自己")
    assert _looks_like_question("这个错误怎么修复")
    assert not _looks_like_question("当前工作区里有哪些文件？")
    assert not _looks_like_question("看看这个项目里有哪些测试")
    assert not _looks_like_question("仓库里有多少个 TODO")
    assert not _looks_like_question("实现登录页并补测试")
    assert not _looks_like_question("修复登录 bug")
    assert not _looks_like_question("你好，帮我修复登录 bug")




def test_simple_ask_is_one_shot_and_creates_no_thread(tmp_path: Path) -> None:
    scripted = ScriptedLLM(
        [LLMResponse(message={"role": "assistant", "content": "这是回答。"})]
    )
    client, threads = _client(tmp_path, factory=lambda _settings: scripted)
    with client:
        response = client.post(
            "/api/v1/simple/command", json={"text": "解释一下 ticket", "mode": "ask"}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["kind"] == "answer"
        assert body["answer"] == "这是回答。"
        assert threads.list_threads() == []


def test_simple_task_creates_default_project_and_thread(tmp_path: Path) -> None:
    def no_llm(_settings):
        raise LofriError("LLM is not configured")

    client, threads = _client(tmp_path, factory=no_llm)
    with client:
        response = client.post(
            "/api/v1/simple/command",
            json={"text": "写一个 hello.txt", "mode": "task"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["kind"] == "task"
        assert body["project"] == "默认"
        assert body["thread_id"]
        assert threads.get_project_by_name("默认") is not None
        thread = threads.get_thread(body["thread_id"])
        assert thread is not None
        assert thread["status"] == "PENDING"


def test_append_records_message_and_reports_state(tmp_path: Path) -> None:
    def no_llm(_settings):
        raise LofriError("LLM is not configured")

    client, threads = _client(tmp_path, factory=no_llm)
    with client:
        created = client.post(
            "/api/v1/simple/command",
            json={"text": "写一个 hello.txt", "mode": "task"},
        )
        assert created.status_code == 200, created.text
        thread_id = created.json()["thread_id"]
        response = client.post(
            f"/api/v1/threads/{thread_id}/append", json={"text": "再加一个说明文件"}
        )
        assert response.status_code == 200, response.text
        assert response.json()["state"].startswith("queued")
        contents = [item.get("content") for item in threads.list_messages(thread_id)]
        assert "再加一个说明文件" in contents


@pytest.mark.parametrize("mode", ["auto", "task"])
def test_auto_mode_task_without_question(tmp_path: Path, mode: str) -> None:
    def no_llm(_settings):
        raise LofriError("LLM is not configured")

    client, _threads = _client(tmp_path, factory=no_llm)
    with client:
        response = client.post(
            "/api/v1/simple/command",
            json={"text": "实现登录页", "mode": mode},
        )
        assert response.status_code == 200, response.text
        assert response.json()["kind"] == "task"


def test_simple_task_always_uses_default_project(tmp_path: Path) -> None:
    def no_llm(_settings):
        raise LofriError("LLM is not configured")

    client, threads = _client(tmp_path, factory=no_llm)
    threads.ensure_project("其他", tmp_path / "other")
    with client:
        response = client.post(
            "/api/v1/simple/command",
            json={"text": "写一个 hello.txt", "mode": "task"},
        )
    assert response.status_code == 200, response.text
    assert response.json()["project"] == "默认"


def test_simple_task_treats_scheduler_claim_as_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_llm(_settings):
        raise LofriError("LLM is not configured")

    settings = Settings(
        home=tmp_path / "home",
        db_name="race.db",
        llm_provider="scripted",
        _env_file=None,
    )  # type: ignore[call-arg]
    settings.ensure_dirs()
    db = Database(settings.db_path)
    apply_migrations(db)
    threads = ThreadService(db, home=settings.home)
    app = create_app(
        settings=settings, service=threads, llm_factory=no_llm, enable_scheduler=False
    )
    client = TestClient(app)

    def race_start(thread_id: str, _request) -> None:
        threads.transition(thread_id, "claim", actor="scheduler")
        raise ConflictError("thread is already running in the web server")

    monkeypatch.setattr(app.state.run_manager, "start", race_start)
    with client:
        response = client.post(
            "/api/v1/simple/command",
            json={"text": "写一个 hello.txt", "mode": "task"},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["run_state"] == "running"
    assert body["run_error"] is None


def test_project_detail_lists_files_and_stats(tmp_path: Path) -> None:
    def no_llm(_settings):
        raise LofriError("LLM is not configured")

    client, threads = _client(tmp_path, factory=no_llm)
    workspace = tmp_path / "demo-ws"
    workspace.mkdir()
    (workspace / "a.txt").write_text("hello", encoding="utf-8")
    (workspace / "sub").mkdir()
    (workspace / "sub" / "b.py").write_text("print(1)", encoding="utf-8")
    threads.ensure_project("demo", workspace)
    with client:
        threads.create_thread(project_name="demo", title="t", goal="g")
        response = client.get("/api/v1/projects/demo/detail")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stats"]["threads"] == 1
    assert body["file_source"] == "project"
    names = {node["name"]: node for node in body["files"]}
    assert names["a.txt"]["dir"] is False
    assert names["a.txt"]["size"] == 5
    assert names["sub"]["dir"] is True
    assert names["sub"]["children"][0]["name"] == "b.py"


def test_simple_task_saves_attachments_inside_workspace(tmp_path: Path) -> None:
    import base64

    def no_llm(_settings):
        raise LofriError("LLM is not configured")

    client, threads = _client(tmp_path, factory=no_llm)
    content = base64.b64encode("你好".encode()).decode("ascii")
    with client:
        response = client.post(
            "/api/v1/simple/command",
            json={
                "text": "看一下附件",
                "mode": "task",
                "attachments": [
                    {"name": "note.txt", "path": "sub/note.txt", "content_base64": content}
                ],
            },
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["attachments"] == ["attachments/sub/note.txt"]
    thread = threads.get_thread(body["thread_id"])
    workspace = Path(str(thread["workspace_dir"]))
    assert (workspace / "attachments" / "sub" / "note.txt").read_text(
        encoding="utf-8"
    ) == "你好"
    contents = [item.get("content") for item in threads.list_messages(body["thread_id"])]
    assert any("attachments/sub/note.txt" in (item or "") for item in contents)


def test_simple_task_rejects_invalid_attachment_before_creating_thread(
    tmp_path: Path,
) -> None:
    def no_llm(_settings):
        raise LofriError("LLM is not configured")

    client, threads = _client(tmp_path, factory=no_llm)
    with client:
        response = client.post(
            "/api/v1/simple/command",
            json={
                "text": "看一下附件",
                "mode": "task",
                "attachments": [
                    {"name": "bad.bin", "path": "bad.bin", "content_base64": "***"}
                ],
            },
        )
    assert response.status_code == 400, response.text
    assert threads.list_threads() == []


def test_project_detail_falls_back_to_thread_workspace(tmp_path: Path) -> None:
    def no_llm(_settings):
        raise LofriError("LLM is not configured")

    client, threads = _client(tmp_path, factory=no_llm)
    base = tmp_path / "empty-ws"
    base.mkdir()
    threads.ensure_project("demo", base)
    with client:
        worker_id = threads.create_thread(
            project_name="demo", title="副本任务", goal="g", isolate_workspace=True
        )
        workspace = Path(str(threads.get_thread(worker_id)["workspace_dir"]))
        (workspace / "out.txt").write_text("x", encoding="utf-8")
        response = client.get("/api/v1/projects/demo/detail")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["file_source"] == "thread"
    assert body["file_thread"]["id"] == worker_id
    assert "out.txt" in [node["name"] for node in body["files"]]
