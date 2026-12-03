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
from lofri.superagent.feishu import FeishuChannel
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
