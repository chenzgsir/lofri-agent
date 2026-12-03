from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from lofri.config import Settings
from lofri.server.app import create_app
from lofri.service.thread_service import ThreadService
from lofri.store import Database, apply_migrations
from lofri.superagent.channels import ChannelOutcome, ChannelReply
from lofri.superagent.feishu import (
    FeishuChannel,
    FeishuError,
    validate_feishu_source_config,
)
from lofri.superagent.service import SuperagentService

CHAT = "oc_test_chat"
SENDER = "ou_sender"
SECRET = "feishu-webhook-secret-0123456789"


class FakeLark:
    def __init__(self, stdout: str) -> None:
        self.stdout = stdout
        self.calls: list[list[str]] = []

    def __call__(
        self, argv: list[str], config: dict[str, Any]
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(
            args=argv, returncode=0 if '"ok": true' in self.stdout else 1,
            stdout=self.stdout, stderr="",
        )


class FakeChannel:
    def __init__(self, outcome: ChannelOutcome) -> None:
        self.outcome = outcome
        self.replies: list[ChannelReply] = []

    def allowed(self, address: dict[str, Any], config: dict[str, Any]) -> bool:
        return True

    def send(self, reply: ChannelReply, config: dict[str, Any]) -> ChannelOutcome:
        self.replies.append(reply)
        return self.outcome


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        home=tmp_path / "home",
        db_name="feishu.db",
        feishu_webhook_secret=SECRET,
        feishu_verification_token="verify-token",
        _env_file=None,
    )  # type: ignore[call-arg]


@pytest.fixture()
def env(tmp_path: Path) -> tuple[Settings, ThreadService, SuperagentService]:
    settings = _settings(tmp_path)
    settings.ensure_dirs()
    db = Database(settings.db_path)
    apply_migrations(db)
    threads = ThreadService(db, home=settings.home)
    sa = SuperagentService(db, threads)
    yield settings, threads, sa
    db.close()


def _feishu_source(sa: SuperagentService, threads: ThreadService, tmp_path: Path) -> str:
    threads.ensure_project("demo", tmp_path / "workspace")
    source_id = sa.create_source(
        "feishu",
        "feishu-demo",
        {"chat_id": CHAT, "project": "demo", "channel_dry_run": False},
    )
    policy = sa.create_policy("observe", [])
    sa.set_source_policy(
        source_id,
        policy,
        allowed=[SENDER],
        admission={},
    )
    return source_id


def _message_event(message_id: str = "om_1", text: str = "请修复登录") -> dict[str, Any]:
    return {
        "kind": "message",
        "event_id": "evt_1",
        "message": {
            "message_id": message_id,
            "sender_id": SENDER,
            "sender_type": "user",
            "chat_id": CHAT,
            "chat_type": "group",
            "message_type": "text",
            "content": json.dumps({"text": text}),
            "create_time": str(int(time.time() * 1000)),
        },
    }


def _signed(body: bytes, secret: str = SECRET) -> dict[str, str]:
    timestamp = str(int(time.time()))
    nonce = "nonce-1"
    signature = hashlib.sha256(
        timestamp.encode() + nonce.encode() + secret.encode() + body
    ).hexdigest()
    return {
        "X-Lark-Timestamp": timestamp,
        "X-Lark-Nonce": nonce,
        "X-Lark-Signature": signature,
    }


def test_webhook_requires_secret_and_verifies_signature(env, tmp_path: Path) -> None:
    settings, threads, _sa = env
    app = create_app(settings=settings, service=threads)
    with TestClient(app) as client:
        body = json.dumps(
            {"type": "url_verification", "challenge": "c1", "token": "verify-token"}
        ).encode()
        unsigned = client.post("/api/v1/webhooks/feishu", content=body)
        assert unsigned.status_code == 401
        signed = client.post("/api/v1/webhooks/feishu", content=body, headers=_signed(body))
        assert signed.status_code == 200, signed.text
        assert signed.json() == {"challenge": "c1"}

        bad_secret = client.post(
            "/api/v1/webhooks/feishu", content=body, headers=_signed(body, "x" * 24)
        )
        assert bad_secret.status_code == 401


def test_webhook_disabled_without_secret(tmp_path: Path) -> None:
    settings = Settings(home=tmp_path / "home", db_name="nos.db", _env_file=None)  # type: ignore[call-arg]
    settings.ensure_dirs()
    db = Database(settings.db_path)
    apply_migrations(db)
    threads = ThreadService(db, home=settings.home)
    app = create_app(settings=settings, service=threads)
    with TestClient(app) as client:
        response = client.post("/api/v1/webhooks/feishu", content=b"{}")
        assert response.status_code == 503
    db.close()


def test_webhook_message_creates_ticket_and_queues_ack(env, tmp_path: Path) -> None:
    settings, threads, sa = env
    _feishu_source(sa, threads, tmp_path)
    app = create_app(settings=settings, service=threads)
    payload: dict[str, Any] = {
        "schema": "2.0",
        "header": {
            "event_type": "im.message.receive_v1",
            "token": "verify-token",
            "event_id": "evt_1",
        },
    }
    device = _message_event()
    payload["event"] = {
        "sender": {"sender_id": {"open_id": SENDER}, "sender_type": "user"},
        "message": {
            "message_id": device["message"]["message_id"],
            "chat_id": CHAT,
            "chat_type": "group",
            "message_type": "text",
            "content": device["message"]["content"],
            "create_time": device["message"]["create_time"],
        },
    }
    body = json.dumps(payload).encode()
    with TestClient(app) as client:
        response = client.post("/api/v1/webhooks/feishu", content=body, headers=_signed(body))
        assert response.status_code == 200, response.text
        result = response.json()["superagent"]
        assert result["ok"] is True
        ticket_id = result["ticket_id"]
        # A duplicate delivery must not create a second ticket or ack.
        again = client.post("/api/v1/webhooks/feishu", content=body, headers=_signed(body))
        assert again.status_code == 200, again.text
        assert again.json()["superagent"]["duplicate"] is True
        assert len(sa.list_outbound(ticket_id)) == 1


def test_send_outbound_dispatches_feishu(env, tmp_path: Path) -> None:
    _settings_, threads, sa = env
    _feishu_source(sa, threads, tmp_path)
    thread_id = sa.create_thread(
        sa.find_feishu_source(CHAT)["id"], CHAT, "请修复登录"
    )
    sa.ingest_trigger(
        thread_id,
        external_id="om_1",
        kind="im.message.receive_v1",
        actor=SENDER,
        payload={
            "title": "请修复登录",
            "body": "请修复登录",
            "address": {"chat_id": CHAT},
            "message_id": "om_1",
        },
    )
    ticket = sa.evaluate_with_policy(sa.list_triggers(thread_id)[0]["id"])
    outbound = sa.reply_ticket(str(ticket["ticket_id"]), "已收到", actor="test")

    channel = FakeChannel(ChannelOutcome("sent", result={"ok": True}))
    sa.channels.register("feishu", channel)
    sent = sa.send_outbound(str(outbound["id"]))
    assert sent["status"] == "sent"
    assert channel.replies and channel.replies[0].body == "已收到"
    assert channel.replies[0].address == {"chat_id": CHAT}


def test_send_outbound_marks_gone_destination_failed(env, tmp_path: Path) -> None:
    _settings_, threads, sa = env
    _feishu_source(sa, threads, tmp_path)
    thread_id = sa.create_thread(
        sa.find_feishu_source(CHAT)["id"], CHAT, "请修复登录"
    )
    sa.ingest_trigger(
        thread_id,
        external_id="om_1",
        kind="im.message.receive_v1",
        actor=SENDER,
        payload={
            "title": "请修复登录",
            "body": "请修复登录",
            "address": {"chat_id": CHAT},
            "message_id": "om_1",
        },
    )
    ticket = sa.evaluate_with_policy(sa.list_triggers(thread_id)[0]["id"])
    outbound = sa.reply_ticket(str(ticket["ticket_id"]), "已收到", actor="test")
    sa.channels.register(
        "feishu", FakeChannel(ChannelOutcome("gone", reason="chat not found"))
    )
    failed = sa.send_outbound(str(outbound["id"]))
    assert failed["status"] == "failed"


def test_feishu_channel_uses_lark_cli_argv_and_dry_run() -> None:
    runner = FakeLark('{"ok": true, "data": {"message_id": "om_9"}}')
    channel = FeishuChannel(runner=runner)
    outcome = channel.send(
        ChannelReply(id="ob_1", body="hi", address={"chat_id": CHAT}, dry_run=True),
        {"chat_id": CHAT},
    )
    assert outcome.state == "sent"
    argv = runner.calls[0]
    assert argv[:4] == ["im", "+messages-send", "--as", "bot"]
    assert "--dry-run" in argv
    assert "--idempotency-key" in argv


def test_feishu_source_config_requires_oc_chat_and_project() -> None:
    with pytest.raises(FeishuError):
        validate_feishu_source_config({"chat_id": "ou_user_id", "project": "demo"})
    with pytest.raises(FeishuError):
        validate_feishu_source_config({"chat_id": CHAT})
    with pytest.raises(FeishuError):
        validate_feishu_source_config(
            {"chat_id": CHAT, "project": "demo", "app_secret": "x"}
        )
    validate_feishu_source_config({"chat_id": CHAT, "project": "demo"})


def test_feishu_channel_status_and_cli_probe(env, monkeypatch) -> None:
    settings, threads, sa = env
    _feishu_source(sa, threads, settings.home / "workspace")
    import lofri.server.app as server_app

    monkeypatch.setattr(
        server_app,
        "probe_lark_cli",
        lambda config: {
            "ok": True,
            "executable": config.get("executable", "lark-cli"),
            "version": "lark-cli 9.9.9",
        },
    )
    app = create_app(settings=settings, service=threads)
    with TestClient(app) as client:
        status = client.get("/api/v1/superagent/channels/feishu")
        assert status.status_code == 200
        body = status.json()
        assert SECRET not in status.text
        assert body["webhook_secret_configured"] is True
        assert body["verification_token_configured"] is True
        assert body["encrypted_events_supported"] is False
        assert body["source_count"] == 1
        assert body["chat_ids"] == [CHAT]
        assert body["allowed_open_ids"] == [SENDER]

        probe = client.post(
            "/api/v1/superagent/channels/feishu/test",
            json={"executable": "my-lark"},
        )
        assert probe.status_code == 200
        assert probe.json()["ok"] is True
        assert probe.json()["executable"] == "my-lark"


def test_feishu_channel_probe_failure_is_safe(env, monkeypatch) -> None:
    settings, threads, _sa = env
    import lofri.server.app as server_app

    def fail(_config):
        raise FeishuError("lark-cli executable not found: lark-cli")

    monkeypatch.setattr(server_app, "probe_lark_cli", fail)
    app = create_app(settings=settings, service=threads)
    with TestClient(app) as client:
        probe = client.post("/api/v1/superagent/channels/feishu/test", json={})
        assert probe.status_code == 200
        assert probe.json()["ok"] is False
        assert "not found" in probe.json()["error"]


def test_create_feishu_source_validates_config(env) -> None:
    settings, threads, _sa = env
    threads.ensure_project("demo", settings.home / "workspace")
    app = create_app(settings=settings, service=threads)
    with TestClient(app) as client:
        bad_chat = client.post(
            "/api/v1/superagent/sources",
            json={
                "kind": "feishu",
                "name": "bad-chat",
                "config": {"chat_id": "ou_user", "project": "demo"},
            },
        )
        assert bad_chat.status_code == 400

        no_project = client.post(
            "/api/v1/superagent/sources",
            json={
                "kind": "feishu",
                "name": "no-project",
                "config": {"chat_id": CHAT},
            },
        )
        assert no_project.status_code == 400

        created = client.post(
            "/api/v1/superagent/sources",
            json={
                "kind": "feishu",
                "name": "feishu-api",
                "config": {
                    "chat_id": CHAT,
                    "allowed_chat_ids": [CHAT],
                    "project": "demo",
                    "channel_dry_run": True,
                },
                "allowed": [SENDER],
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["kind"] == "feishu"
        assert created.json()["allowed"] == [SENDER]


def test_execute_lark_cli_uses_profile_without_shell(monkeypatch) -> None:
    import lofri.superagent.feishu as feishu

    captured: dict[str, Any] = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(args=argv, returncode=0, stdout="{}", stderr="")

    monkeypatch.setattr(feishu.subprocess, "run", fake_run)
    result = feishu._execute_lark_cli(
        ["auth", "status"], {"executable": "lark-cli", "profile": "lofri-demo"}
    )
    assert result.returncode == 0
    assert captured["argv"][1:5] == ["--profile", "lofri-demo", "auth", "status"]
    assert "lark-cli" in captured["argv"][0].lower()
    assert captured["shell"] is False
    assert captured["stdin"] == subprocess.DEVNULL


def test_start_feishu_login_returns_qr(monkeypatch) -> None:
    import lofri.superagent.feishu as feishu

    def fake_exec(argv, config, **kwargs):
        assert argv[:3] == ["auth", "login", "--no-wait"]
        return subprocess.CompletedProcess(
            args=argv,
            returncode=0,
            stdout=json.dumps(
                {
                    "device_code": "device-code-1234567890",
                    "verification_url": "https://accounts.feishu.cn/verify?code=x",
                    "expires_in": 600,
                }
            ),
            stderr="",
        )

    monkeypatch.setattr(feishu, "_execute_lark_cli", fake_exec)
    monkeypatch.setattr(feishu, "_qr_data_url", lambda config, url: "data:image/png;base64,AA")
    started = feishu.start_feishu_login({})
    assert started["device_code"] == "device-code-1234567890"
    assert started["verification_url"].startswith("https://")
    assert started["qr_data_url"].startswith("data:image/png")


def test_add_feishu_profile_passes_secret_via_stdin(monkeypatch) -> None:
    import lofri.superagent.feishu as feishu

    captured: dict[str, Any] = {}

    def fake_exec(argv, config, **kwargs):
        captured["argv"] = argv
        captured["config"] = config
        captured.update(kwargs)
        return subprocess.CompletedProcess(args=argv, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(feishu, "_execute_lark_cli", fake_exec)
    secret = "super-secret-value"
    result = feishu.add_feishu_profile(
        app_id="cli_abc123", app_secret=secret, name="lofri-demo"
    )
    assert result == {"ok": True, "profile": "lofri-demo"}
    assert secret not in " ".join(captured["argv"])
    assert captured["stdin_text"] == secret + "\n"
    assert captured["config"] == {"executable": "lark-cli"}


def test_list_feishu_chats_normalizes_p2p_and_group(monkeypatch) -> None:
    import lofri.superagent.feishu as feishu

    def fake_run(argv, config):
        assert "--types" in argv and argv[argv.index("--types") + 1] == "p2p,group"
        return {
            "ok": True,
            "data": {
                "chats": [
                    {"chat_id": "oc_p2p", "name": "小明", "chat_type": "p2p"},
                    {"chat_id": "oc_group", "name": "项目群", "chat_type": "group"},
                    {"chat_id": "ou_not_chat", "name": "bad"},
                ],
                "has_more": False,
            },
        }

    monkeypatch.setattr(feishu, "run_lark_cli", fake_run)
    result = feishu.list_feishu_chats({})
    assert [chat["chat_id"] for chat in result["chats"]] == ["oc_p2p", "oc_group"]
    assert result["chats"][0]["chat_type"] == "p2p"


def test_feishu_login_job_reaches_authorized(monkeypatch) -> None:
    from lofri.superagent import feishu_binding

    monkeypatch.setattr(
        feishu_binding,
        "start_feishu_login",
        lambda config: {
            "device_code": "device-code-1234567890",
            "verification_url": "https://example.com/verify",
            "expires_in": 600,
            "qr_data_url": "data:image/png;base64,AA",
        },
    )
    monkeypatch.setattr(
        feishu_binding, "complete_feishu_login", lambda code, config: {"ok": True}
    )
    started = feishu_binding.start_login({})
    assert started["job_id"]
    assert "device_code" not in started
    state = "pending"
    for _ in range(100):
        polled = feishu_binding.poll_login(started["job_id"])
        assert polled is not None
        state = polled["state"]
        if state != "pending":
            break
        time.sleep(0.01)
    assert state == "authorized"


def test_feishu_bind_endpoint_keeps_secret_out_of_response(env, monkeypatch) -> None:
    settings, threads, _sa = env
    import lofri.server.app as server_app

    captured: dict[str, Any] = {}

    def fake_bind(**kwargs):
        captured.update(kwargs)
        return {"ok": True, "profile": kwargs["name"]}

    monkeypatch.setattr(server_app, "add_feishu_profile", fake_bind)
    app = create_app(settings=settings, service=threads)
    secret = "app-secret-123456"
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/superagent/channels/feishu/bind",
            json={
                "app_id": "cli_abc123",
                "app_secret": secret,
                "name": "lofri-demo",
            },
        )
        assert response.status_code == 200, response.text
        assert secret not in response.text
        assert captured["app_secret"] == secret
        assert captured["name"] == "lofri-demo"


def test_feishu_login_and_chat_endpoints(env, monkeypatch) -> None:
    settings, threads, _sa = env
    import lofri.server.app as server_app

    monkeypatch.setattr(
        server_app.feishu_binding,
        "start_login",
        lambda config: {
            "job_id": "job-1234567890",
            "verification_url": "https://example.com/verify",
            "qr_data_url": "data:image/png;base64,AA",
            "expires_in": 600,
        },
    )
    monkeypatch.setattr(
        server_app.feishu_binding,
        "poll_login",
        lambda job_id: {"state": "authorized", "error": ""},
    )
    app = create_app(settings=settings, service=threads)
    with TestClient(app) as client:
        started = client.post("/api/v1/superagent/channels/feishu/login/start", json={})
        assert started.status_code == 200
        assert started.json()["job_id"] == "job-1234567890"
        polled = client.post(
            "/api/v1/superagent/channels/feishu/login/poll",
            json={"job_id": "job-1234567890"},
        )
        assert polled.status_code == 200
        assert polled.json()["state"] == "authorized"

        monkeypatch.setattr(
            server_app,
            "list_feishu_chats",
            lambda config: {
                "ok": True,
                "chats": [
                    {"chat_id": CHAT, "name": "单聊", "chat_type": "p2p", "description": ""}
                ],
                "has_more": False,
            },
        )
        chats = client.post("/api/v1/superagent/channels/feishu/chats", json={})
        assert chats.status_code == 200
        assert chats.json()["chats"][0]["chat_id"] == CHAT
