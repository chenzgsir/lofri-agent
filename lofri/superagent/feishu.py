"""Feishu Source/Channel adapters backed by the optional ``lark-cli`` binary.

Lofri deliberately does not implement Feishu HTTP, OAuth, or credential storage.
The parent process invokes an explicitly configured CLI with an argv array and a
small environment allowlist; ``lark-cli`` owns authentication.  A missing CLI,
invalid envelope, timeout, or unknown API error is never treated as success.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lofri.errors import LofriError

if TYPE_CHECKING:
    from lofri.service.thread_service import ThreadService
    from lofri.superagent.channels import ChannelOutcome, ChannelReply
    from lofri.superagent.main_session import MainSession
    from lofri.superagent.service import SuperagentService

LarkRunner = Callable[[list[str], dict[str, Any]], subprocess.CompletedProcess[str]]
FeishuFetcher = Callable[..., dict[str, Any]]

_DEFAULT_TIMEOUT_SECONDS = 30.0
_MAX_TIMEOUT_SECONDS = 300.0
_MIN_ENV_KEYS = (
    "PATH",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "SystemRoot",
    "COMSPEC",
    "TEMP",
    "TMP",
)
_SECRET_CONFIG_KEYS = {
    "appsecret",
    "app_secret",
    "authorization",
    "credentials",
    "token",
    "access_token",
    "tenant_access_token",
    "user_access_token",
    "encrypt_key",
    "verification_token",
    "webhook_secret",
}
_REDACTED = "[REDACTED]"
_WEBHOOK_CLOCK_SKEW_SECONDS = 300


class FeishuError(RuntimeError):
    """A CLI/API failure that is safe to persist in the Outbox error field."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: Any = None,
        error_type: str = "",
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.error_type = error_type

    @property
    def gone(self) -> bool:
        if self.status in {404, 410} or self.code in {404, 410, "404", "410"}:
            return True
        if self.error_type.lower() in {"target_not_found", "destination_not_found"}:
            return True
        text = str(self).lower()
        missing = r"(not found|does not exist|not exist|nonexistent|不存在|找不到)"
        target = r"(chat|target|recipient|conversation|destination|聊天|会话|目标)"
        return bool(
            re.search(rf"{target}.{{0,40}}{missing}", text)
            or re.search(rf"{missing}.{{0,40}}{target}", text)
        )


def _safe_error_text(value: Any) -> str:
    text = str(value or "lark-cli request failed").strip()
    text = re.sub(r"(?i)Bearer\s+\S+", f"Bearer {_REDACTED}", text)
    text = re.sub(
        r"(?i)(app[_-]?secret|access[_-]?token|tenant[_-]?access[_-]?token|"
        r"user[_-]?access[_-]?token|authorization|token|secret|api[_-]?key)"
        r"(\s*[:=]\s*)"
        r"[\"']?[^\s,\"'}]+",
        rf"\1\2{_REDACTED}",
        text,
    )
    return text[:1000]


def _validate_cli_config(config: dict[str, Any]) -> None:
    for raw_key in config:
        key = str(raw_key).strip().lower().replace("-", "_")
        if key in _SECRET_CONFIG_KEYS or key.endswith(("_token", "_secret")):
            raise FeishuError(
                f"Feishu credentials must be managed by lark-cli, not Source config: {key}"
            )


_WINDOWS_NATIVE_CANDIDATES = (
    (None, r".qoder\bin\lark-cli.exe"),
    (None, r".qoder-cn\bin\lark-cli.exe"),
    ("LARK_CLI_INSTALL_ROOT", r"node_modules\@larksuite\cli\bin\lark-cli.exe"),
    (
        None,
        r".local\share\qoder\lark-cli\node_modules\@larksuite\cli\bin\lark-cli.exe",
    ),
)


def _windows_native_program(resolved: str) -> str:
    """Prefer the real lark-cli.exe behind a .cmd shim.

    cmd.exe re-parses the command line for .cmd launchers, so message text or
    URLs containing ``&`` or ``%`` would be split or expanded. Running the
    native binary keeps every argument literal.
    """
    if os.name != "nt" or not resolved.lower().endswith((".cmd", ".bat")):
        return resolved
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or ""
    candidates: list[Path] = []
    runtime = os.environ.get("LARK_CLI_RUNTIME_EXECUTABLE")
    if runtime:
        candidates.append(Path(runtime))
    for env_key, relative in _WINDOWS_NATIVE_CANDIDATES:
        root = os.environ.get(env_key, "") if env_key else home
        if root:
            candidates.append(Path(root) / relative)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return resolved


def _executable(config: dict[str, Any]) -> str:
    value = config.get("executable", "lark-cli")
    if not isinstance(value, str) or not value.strip():
        raise FeishuError("Feishu executable must be a non-empty command name or path")
    command = value.strip()
    # Windows exposes npm shims as .cmd; resolve PATHEXT while still executing
    # the resulting program directly with shell=False.
    resolved = shutil.which(command) or command
    return _windows_native_program(resolved)


def _timeout(config: dict[str, Any]) -> float:
    value = config.get("cli_timeout_seconds", _DEFAULT_TIMEOUT_SECONDS)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FeishuError("Feishu cli_timeout_seconds must be a positive number")
    timeout = float(value)
    if not 0 < timeout <= _MAX_TIMEOUT_SECONDS:
        raise FeishuError(
            f"Feishu cli_timeout_seconds must be between 0 and {_MAX_TIMEOUT_SECONDS:g}"
        )
    return timeout


def _json_object(raw: str | None) -> dict[str, Any] | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _as_status(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _error_from_payload(
    payload: dict[str, Any] | None, *, returncode: int
) -> FeishuError:
    payload = payload or {}
    raw_error = payload.get("error")
    error: dict[str, Any] = raw_error if isinstance(raw_error, dict) else {}
    message = error.get("message") or payload.get("message")
    status = _as_status(
        error.get("status") or error.get("http_status") or payload.get("status")
    )
    code = error.get("code", payload.get("code"))
    error_type = str(error.get("type") or error.get("subtype") or "")
    detail = _safe_error_text(message or f"lark-cli exited with status {returncode}")
    return FeishuError(detail, status=status, code=code, error_type=error_type)


def _parse_lark_result(result: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    stdout = _json_object(result.stdout)
    stderr = _json_object(result.stderr)
    if stderr and stderr.get("ok") is False:
        raise _error_from_payload(stderr, returncode=result.returncode)
    if result.returncode != 0:
        raise _error_from_payload(stdout, returncode=result.returncode)
    if stdout is None:
        raise FeishuError("lark-cli returned no valid JSON success envelope on stdout")
    if "ok" not in stdout:
        raise FeishuError("lark-cli success envelope must contain ok=true")
    if stdout.get("ok") is not True:
        raise _error_from_payload(stdout, returncode=result.returncode)
    return stdout


def _profile_args(config: dict[str, Any]) -> list[str]:
    value = config.get("profile")
    if value in (None, ""):
        return []
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", value):
        raise FeishuError("Feishu lark-cli profile name is invalid")
    return ["--profile", value]


def _execute_lark_cli(
    argv: list[str],
    config: dict[str, Any],
    *,
    stdin_text: str | None = None,
    cwd: str | os.PathLike[str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run lark-cli in the parent process without a shell or inherited secrets."""
    _validate_cli_config(config)
    executable = _executable(config)
    if not argv or any(not isinstance(item, str) for item in argv):
        raise FeishuError("lark-cli argv must contain non-empty string arguments")
    env = {key: os.environ[key] for key in _MIN_ENV_KEYS if key in os.environ}
    try:
        result = subprocess.run(
            [executable, *_profile_args(config), *argv],
            shell=False,
            input=stdin_text if stdin_text is not None else None,
            stdin=subprocess.DEVNULL if stdin_text is None else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_timeout(config) if timeout is None else timeout,
            env=env,
            cwd=cwd,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise FeishuError("lark-cli timed out") from exc
    except FileNotFoundError as exc:
        raise FeishuError(f"lark-cli executable not found: {executable}") from exc
    except OSError as exc:
        raise FeishuError(f"lark-cli could not start: {type(exc).__name__}") from exc
    return result


def run_lark_cli(argv: list[str], config: dict[str, Any]) -> dict[str, Any]:
    """Execute lark-cli and require its explicit ``ok=true`` stdout envelope."""
    return _parse_lark_result(_execute_lark_cli(argv, config))


def allowed_feishu_chat_ids(config: dict[str, Any]) -> set[str]:
    """Return only explicit ``oc_`` chat IDs; user IDs are never destinations."""
    values: list[Any] = []
    allowed = config.get("allowed_chat_ids")
    if isinstance(allowed, list):
        values.extend(allowed)
    elif allowed is not None:
        values.append(allowed)
    if "chat_id" in config:
        values.append(config.get("chat_id"))
    return {
        value
        for value in values
        if isinstance(value, str) and value.startswith("oc_") and len(value) > 3
    }


def validate_feishu_source_config(config: dict[str, Any]) -> None:
    """Fail early on Source config that can never receive or answer a message."""
    _validate_cli_config(config)
    if not allowed_feishu_chat_ids(config):
        raise FeishuError(
            "Feishu Source requires at least one explicit oc_ chat_id "
            "(chat_id or allowed_chat_ids)"
        )
    project = config.get("project")
    if not isinstance(project, str) or not project.strip():
        raise FeishuError("Feishu Source requires a project for task execution")


def probe_lark_cli(config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Check the configured CLI exists and answers ``--version`` (no credentials read)."""
    settings = config or {}
    _validate_cli_config(settings)
    executable = _executable(settings)
    if shutil.which(executable) is None:
        raise FeishuError(f"lark-cli executable not found: {executable}")
    result = _execute_lark_cli(["--version"], settings)
    text = (result.stdout or result.stderr or "").strip()
    if result.returncode != 0:
        raise FeishuError(_safe_error_text(text) or "lark-cli --version failed")
    version = text.splitlines()[0][:120] if text else ""
    return {"ok": True, "executable": executable, "version": version}



def _parse_cli_json(result: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    stdout = _json_object(result.stdout)
    stderr = _json_object(result.stderr)
    if stderr and stderr.get("ok") is False:
        raise _error_from_payload(stderr, returncode=result.returncode)
    if result.returncode != 0:
        raise _error_from_payload(stdout or stderr, returncode=result.returncode)
    if stdout is None:
        detail = _safe_error_text((result.stderr or "").strip())
        raise FeishuError(detail or "lark-cli returned no valid JSON")
    return stdout


def _qr_data_url(config: dict[str, Any], url: str) -> str:
    with tempfile.TemporaryDirectory(prefix="lofri-feishu-qr-") as tmp:
        try:
            # The URL contains "&", which cmd.exe would split when the Windows
            # npm shim (.CMD) re-parses the command line; pass it via stdin.
            _execute_lark_cli(
                ["auth", "qrcode", "-", "--output", "qr.png", "--size", "280"],
                config,
                cwd=tmp,
                stdin_text=url + "\n",
                timeout=15,
            )
        except FeishuError:
            return ""
        image = Path(tmp) / "qr.png"
        if not image.is_file():
            return ""
        encoded = base64.b64encode(image.read_bytes()).decode("ascii")
        return f"data:image/png;base64,{encoded}"


def start_feishu_login(config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Begin lark-cli device authorization and return a scannable QR payload."""
    settings = config or {}
    result = _execute_lark_cli(
        [
            "auth",
            "login",
            "--no-wait",
            "--json",
            "--domain",
            "im",
            # Listing p2p/group chats for the binding picker needs this scope.
            "--scope",
            "im:chat:read",
        ],
        settings,
    )
    payload = _parse_cli_json(result)
    device_code = payload.get("device_code")
    url = payload.get("verification_url")
    if not isinstance(device_code, str) or not device_code:
        raise FeishuError("lark-cli did not return a device code")
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        raise FeishuError("lark-cli did not return a verification URL")
    expires = payload.get("expires_in")
    return {
        "device_code": device_code,
        "verification_url": url,
        "expires_in": expires if isinstance(expires, int) else 600,
        "qr_data_url": _qr_data_url(settings, url),
    }


def complete_feishu_login(
    device_code: str, config: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Wait for the user to finish device authorization (called in a worker thread)."""
    if not isinstance(device_code, str) or not re.fullmatch(
        r"[A-Za-z0-9._\-]{10,500}", device_code
    ):
        raise FeishuError("invalid lark-cli device code")
    settings = config or {}
    try:
        result = _execute_lark_cli(
            ["auth", "login", "--device-code", device_code, "--json"],
            settings,
            timeout=600,
        )
    except FeishuError as exc:
        raise FeishuError(str(exc).replace(device_code, _REDACTED)) from exc
    payload = _parse_cli_json(result)
    return {"ok": True, "app_id": payload.get("app_id") or payload.get("appId") or ""}


def list_feishu_chats(
    config: dict[str, Any] | None = None, *, identity: str = "user"
) -> dict[str, Any]:
    """List joined chats so the Web UI can bind a single chat or group."""
    if identity not in {"user", "bot"}:
        raise FeishuError("Feishu chat identity must be user or bot")
    settings = config or {}
    argv = [
        "im",
        "+chat-list",
        "--as",
        identity,
        "--types",
        "p2p,group",
        "--page-size",
        "100",
        "--format",
        "json",
    ]
    envelope = run_lark_cli(argv, settings)
    data = envelope.get("data")
    if not isinstance(data, dict):
        raise FeishuError("lark-cli chat list has no data object")
    raw_chats = data.get("chats")
    if raw_chats is None:
        raw_chats = data.get("items")
    chats: list[dict[str, Any]] = []
    if isinstance(raw_chats, list):
        for item in raw_chats:
            if not isinstance(item, dict):
                continue
            chat_id = item.get("chat_id")
            if not isinstance(chat_id, str) or not chat_id.startswith("oc_"):
                continue
            chats.append(
                {
                    "chat_id": chat_id,
                    "name": str(item.get("name") or chat_id),
                    "chat_type": str(item.get("chat_type") or ""),
                    "description": str(item.get("description") or ""),
                }
            )
    return {"ok": True, "chats": chats, "has_more": bool(data.get("has_more"))}


def add_feishu_profile(
    *,
    app_id: str,
    app_secret: str,
    name: str,
    executable: str = "lark-cli",
) -> dict[str, Any]:
    """Store App ID/Secret in a lark-cli profile; Lofri keeps only the name."""
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", app_id or ""):
        raise FeishuError("Feishu App ID is invalid")
    if not isinstance(app_secret, str) or not 8 <= len(app_secret) <= 200:
        raise FeishuError("Feishu App Secret is invalid")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", name or ""):
        raise FeishuError("Profile name must use letters, digits, dot, dash or underscore")
    config = {"executable": executable} if executable else {}
    result = _execute_lark_cli(
        [
            "profile",
            "add",
            "--name",
            name,
            "--app-id",
            app_id,
            "--app-secret-stdin",
            "--brand",
            "feishu",
        ],
        config,
        stdin_text=app_secret + "\n",
        timeout=60,
    )
    if result.returncode != 0:
        detail = _safe_error_text((result.stderr or result.stdout or "").strip())
        raise FeishuError(detail or "lark-cli profile add failed")
    return {"ok": True, "profile": name}


def feishu_chat_allowed(address: dict[str, Any], config: dict[str, Any]) -> bool:
    chat_id = address.get("chat_id")
    return (
        isinstance(chat_id, str)
        and chat_id.startswith("oc_")
        and chat_id in allowed_feishu_chat_ids(config)
    )


def verify_feishu_webhook_signature(
    *,
    body: bytes,
    timestamp: str,
    nonce: str,
    secret: str,
    signature: str,
    now: float | None = None,
) -> int:
    """Verify the v2 signature over the untouched body and bound replay age."""
    if len(secret) < 16:
        raise FeishuError("Feishu webhook secret must be at least 16 characters", status=503)
    if not re.fullmatch(r"[0-9]{1,20}", timestamp):
        raise FeishuError("invalid Feishu webhook timestamp", status=401)
    if not nonce or len(nonce) > 256:
        raise FeishuError("invalid Feishu webhook nonce", status=401)
    if not re.fullmatch(r"[0-9a-fA-F]{64}", signature):
        raise FeishuError("invalid Feishu webhook signature", status=401)
    stamp = int(timestamp)
    current = time.time() if now is None else now
    if abs(current - stamp) > _WEBHOOK_CLOCK_SKEW_SECONDS:
        raise FeishuError("Feishu webhook timestamp is outside the replay window", status=401)
    expected = hashlib.sha256(
        timestamp.encode("ascii") + nonce.encode("utf-8") + secret.encode("utf-8") + body
    ).hexdigest()
    if not hmac.compare_digest(signature.lower(), expected):
        raise FeishuError("invalid Feishu webhook signature", status=401)
    return stamp


def _check_verification_token(actual: Any, expected: str) -> None:
    if expected and (
        not isinstance(actual, str)
        or not hmac.compare_digest(actual.encode("utf-8"), expected.encode("utf-8"))
    ):
        raise FeishuError("invalid Feishu verification token", status=401)


def parse_feishu_webhook(
    payload: dict[str, Any], *, verification_token: str = ""
) -> dict[str, Any]:
    """Parse a signed plaintext v2 event; encrypted payloads fail closed."""
    if not isinstance(payload, dict):
        raise FeishuError("Feishu webhook body must be a JSON object", status=400)
    if "encrypt" in payload:
        raise FeishuError(
            "encrypted Feishu webhooks are not enabled; use plaintext events or polling",
            status=501,
        )
    if payload.get("type") == "url_verification":
        _check_verification_token(payload.get("token"), verification_token)
        challenge = payload.get("challenge")
        if not isinstance(challenge, str) or not challenge:
            raise FeishuError("Feishu URL verification has no challenge", status=400)
        return {"kind": "challenge", "challenge": challenge}
    if payload.get("schema") != "2.0":
        raise FeishuError("Feishu webhook event must use schema 2.0", status=400)
    header = payload.get("header")
    if not isinstance(header, dict):
        raise FeishuError("Feishu webhook event has no header object", status=400)
    _check_verification_token(header.get("token"), verification_token)
    event_type = header.get("event_type")
    if not isinstance(event_type, str) or not event_type:
        raise FeishuError("Feishu webhook event has no event_type", status=400)
    envelope_type = payload.get("event_type")
    if envelope_type is not None and envelope_type != event_type:
        raise FeishuError("Feishu webhook event_type does not match its header", status=400)
    if event_type != "im.message.receive_v1":
        return {"kind": "ignored", "event_type": str(event_type or "")}
    event = payload.get("event")
    if not isinstance(event, dict):
        raise FeishuError("Feishu message event has no event object", status=400)
    sender = event.get("sender")
    message = event.get("message")
    if not isinstance(sender, dict) or not isinstance(message, dict):
        raise FeishuError("Feishu message event has incomplete sender/message objects", status=400)
    sender_ids = sender.get("sender_id")
    sender_ids = sender_ids if isinstance(sender_ids, dict) else {}
    chat_id = message.get("chat_id")
    if not isinstance(chat_id, str) or not chat_id:
        raise FeishuError("Feishu message event has no chat_id", status=400)
    return {
        "kind": "message",
        "event_id": str(header.get("event_id") or ""),
        "message": {
            "message_id": message.get("message_id"),
            "sender_id": sender_ids.get("open_id"),
            "sender_type": sender.get("sender_type"),
            "chat_id": chat_id,
            "chat_type": message.get("chat_type"),
            "message_type": message.get("message_type"),
            "content": message.get("content"),
            "create_time": message.get("create_time"),
            "root_id": message.get("root_id"),
            "thread_id": message.get("thread_id"),
        },
    }


def _idempotency_key(reply_id: str) -> str:
    return "lofri-" + hashlib.sha256(reply_id.encode("utf-8")).hexdigest()[:43]


class FeishuChannel:
    def __init__(self, runner: LarkRunner | None = None) -> None:
        self.runner = runner or _execute_lark_cli

    def allowed(self, address: dict[str, Any], config: dict[str, Any]) -> bool:
        return feishu_chat_allowed(address, config)

    def send(self, reply: ChannelReply, config: dict[str, Any]) -> ChannelOutcome:
        from lofri.superagent.channels import ChannelOutcome

        _validate_cli_config(config)
        if not self.allowed(reply.address, config):
            return ChannelOutcome("gone", reason="destination is outside Source scope")
        chat_id = str(reply.address["chat_id"])
        key = _idempotency_key(reply.id)
        argv = [
            "im",
            "+messages-send",
            "--as",
            "bot",
            "--chat-id",
            chat_id,
            "--text",
            reply.body,
            "--idempotency-key",
            key,
            "--format",
            "json",
        ]
        if reply.dry_run:
            argv.append("--dry-run")
        try:
            result = self.runner(argv, config)
            # An injected runner has the same stdout/stderr contract as the real CLI.
            envelope = _parse_lark_result(result)
        except subprocess.TimeoutExpired as exc:
            raise FeishuError("lark-cli timed out") from exc
        except FileNotFoundError as exc:
            raise FeishuError("lark-cli executable not found") from exc
        except FeishuError as exc:
            if exc.gone:
                return ChannelOutcome("gone", reason=str(exc))
            raise
        return ChannelOutcome(
            "sent",
            result={
                "ok": True,
                "dry_run": reply.dry_run,
                "idempotency_key": key,
                "data": envelope.get("data"),
            },
        )


def fetch_feishu_messages(
    *,
    config: dict[str, Any],
    chat_id: str,
    start: str,
    page_token: str = "",
) -> dict[str, Any]:
    """Fetch one explicit page using lark-cli's documented shortcut."""
    if not isinstance(chat_id, str) or not chat_id.startswith("oc_"):
        raise FeishuError("Feishu polling requires an explicit oc_ chat_id")
    if not isinstance(start, str) or not start:
        raise FeishuError("Feishu polling requires a non-empty start cursor")
    argv = [
        "im",
        "+chat-messages-list",
        "--as",
        "bot",
        "--chat-id",
        chat_id,
        "--start",
        start,
        "--order",
        "asc",
        "--page-size",
        "50",
        "--no-reactions",
        "--format",
        "json",
    ]
    if page_token:
        argv.extend(["--page-token", page_token])
    return run_lark_cli(argv, config)


def parse_feishu_message_page(
    envelope: dict[str, Any],
) -> tuple[list[dict[str, Any]], bool, str]:
    """Accept only explicit CLI/direct envelopes, never guessed message shapes."""
    if not isinstance(envelope, dict):
        raise FeishuError("lark-cli message page must be a JSON object")
    if envelope.get("ok") is False:
        raise _error_from_payload(envelope, returncode=1)
    if "ok" in envelope and envelope.get("ok") is not True:
        raise FeishuError("lark-cli message page did not report ok=true")
    data = envelope.get("data") if envelope.get("ok") is True else envelope
    if not isinstance(data, dict):
        raise FeishuError("lark-cli message page has no explicit data object")
    messages = data.get("messages")
    if messages is None and isinstance(data.get("items"), list):
        messages = data["items"]
    if not isinstance(messages, list) or any(not isinstance(item, dict) for item in messages):
        raise FeishuError("lark-cli message page has no explicit messages array")

    pagination = data.get("meta", {}).get("pagination", {})
    if not isinstance(pagination, dict):
        pagination = {}
    raw_more = data.get("has_more", pagination.get("has_more", False))
    if not isinstance(raw_more, bool):
        raise FeishuError("lark-cli message page has an invalid has_more value")
    next_token = data.get("page_token") or data.get("next_page_token")
    if next_token is None:
        next_token = pagination.get("next_token") or pagination.get("page_token")
    if next_token is not None and not isinstance(next_token, str):
        raise FeishuError("lark-cli message page has an invalid page_token")
    if raw_more and not next_token:
        raise FeishuError("lark-cli message page is incomplete: has_more without page_token")
    return messages, raw_more, next_token or ""


def normalize_feishu_message(message: dict[str, Any], chat_id: str) -> dict[str, Any]:
    """Convert a CLI list message to the normalized receive-event schema."""
    if not isinstance(message, dict):
        raise FeishuError("Feishu message must be an object")
    message_id = message.get("message_id")
    if not isinstance(message_id, str) or not message_id:
        raise FeishuError("Feishu message has no message_id")
    message_chat = message.get("chat_id") or chat_id
    if message_chat != chat_id:
        raise FeishuError("Feishu message chat_id does not match the polled chat")

    sender = message.get("sender")
    sender_dict = sender if isinstance(sender, dict) else {}
    sender_id = message.get("sender_id")
    if sender_id is None:
        sender_id = (
            sender_dict.get("sender_id")
            or sender_dict.get("open_id")
            or sender_dict.get("id")
        )
    sender_type = message.get("sender_type")
    if sender_type is None:
        sender_type = sender_dict.get("sender_type") or sender_dict.get("type")
        if sender_type is None and sender_dict.get("open_bot_id"):
            sender_type = "bot"
    return {
        "message_id": message_id,
        "sender_id": sender_id,
        "sender_type": sender_type,
        "chat_id": chat_id,
        "chat_type": message.get("chat_type") or "",
        "message_type": message.get("message_type") or message.get("msg_type") or "",
        "content": message.get("content"),
        "create_time": message.get("create_time"),
        "root_id": message.get("root_id"),
        "thread_id": message.get("thread_id"),
    }


def _content_object(content: Any) -> dict[str, Any] | None:
    if isinstance(content, dict):
        return content
    if not isinstance(content, str):
        return None
    try:
        value = json.loads(content)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _post_text(content: dict[str, Any]) -> tuple[str, str] | None:
    for locale in content.values():
        if not isinstance(locale, dict) or not isinstance(locale.get("content"), list):
            continue
        title = str(locale.get("title") or "").strip()
        rows: list[str] = []
        for row in locale["content"]:
            if not isinstance(row, list):
                continue
            parts: list[str] = []
            for node in row:
                if not isinstance(node, dict) or node.get("tag") not in {"text", "md", "a"}:
                    continue
                text = node.get("text")
                if isinstance(text, str):
                    parts.append(text)
            rows.append("".join(parts))
        body = "\n".join(([title] if title else []) + rows).strip()
        if body:
            return title, body
    return None


def _message_text(message_type: str, content: Any) -> tuple[str, str] | None:
    parsed = _content_object(content)
    if parsed is None:
        return None
    if message_type == "text":
        body = parsed.get("text")
        if not isinstance(body, str) or not body.strip():
            return None
        title = next((line.strip() for line in body.splitlines() if line.strip()), "")
        return title[:120] or "Feishu message", body
    if message_type == "post":
        return _post_text(parsed)
    return None


def feishu_event_text(event_payload: dict[str, Any]) -> str | None:
    """Plain text of a normalized message event, or None for unsupported types."""
    if not isinstance(event_payload, dict):
        return None
    fields = _message_text(
        str(event_payload.get("message_type") or ""),
        event_payload.get("content"),
    )
    return fields[1] if fields is not None else None


def _create_time_iso(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    raw = str(value)
    if not raw.isdigit():
        return None
    try:
        stamp = datetime.fromtimestamp(int(raw) / 1000, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None
    return stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _queue_feishu_ack(
    service: SuperagentService,
    ticket_id: str,
    *,
    follow_up: bool,
    actor: str,
    message_id: str,
) -> dict[str, Any]:
    if follow_up:
        body = (
            f"Follow-up attached to Superagent ticket `{ticket_id}` "
            f"(from {actor or 'someone'})."
        )
    else:
        body = (
            f"Received as a Superagent ticket `{ticket_id}` "
            f"(made from {actor or 'someone'})."
        )
    return service.reply_ticket(
        ticket_id,
        body,
        actor="feishu-source",
        dedupe_key=f"feishu-source:{ticket_id}:{message_id}",
    )


def _existing_project(
    service: SuperagentService, threads: ThreadService, ticket_id: str
) -> str:
    for assignment in reversed(service.ticket_detail(ticket_id)["assignments"]):
        thread_id = assignment.get("executor_thread_id")
        if thread_id:
            thread = threads.get_thread(str(thread_id))
            if thread is not None:
                return str(thread["project_name"])
    return ""


def handle_feishu_event(
    service: SuperagentService,
    threads: ThreadService,
    source: dict[str, Any],
    event_payload: dict[str, Any],
    main_session: MainSession | None = None,
    decide: bool = True,
) -> dict[str, Any]:
    """Ingest one normalized ``im.message.receive_v1`` event through the Router."""
    from lofri.superagent.router import RouterEngine

    if not isinstance(event_payload, dict):
        return {"ok": True, "ignored": "event payload is not an object"}
    message_id = event_payload.get("message_id")
    if not isinstance(message_id, str) or not message_id:
        return {"ok": True, "ignored": "message_id missing"}
    sender_type = str(event_payload.get("sender_type") or "").lower()
    if sender_type == "bot":
        return {"ok": True, "ignored": "bot message", "message_id": message_id}
    message_type = str(event_payload.get("message_type") or "")
    if message_type not in {"text", "post"}:
        return {
            "ok": True,
            "ignored": f"message_type:{message_type}",
            "message_id": message_id,
        }
    config = source.get("config") or {}
    if not isinstance(config, dict):
        config = {}
    chat_id = event_payload.get("chat_id")
    if not feishu_chat_allowed({"chat_id": chat_id}, config):
        return {"ok": True, "ignored": "chat outside Source scope", "message_id": message_id}
    if sender_type != "user":
        return {"ok": True, "ignored": "sender_type is not user", "message_id": message_id}
    actor = event_payload.get("sender_id")
    if not isinstance(actor, str) or not actor:
        return {"ok": True, "ignored": "sender_id missing", "message_id": message_id}
    fields = _message_text(message_type, event_payload.get("content"))
    if fields is None:
        return {"ok": True, "ignored": "message content has no text", "message_id": message_id}
    title, body = fields
    if not title:
        title = next((line.strip() for line in body.splitlines() if line.strip()), "")
        title = title[:120] or f"Feishu message {message_id}"
    created_at = _create_time_iso(event_payload.get("create_time"))
    source_id = str(source["id"])
    thread_id = service.create_thread(source_id, str(chat_id), title)
    ingested = service.ingest_trigger(
        thread_id,
        external_id=message_id,
        kind="im.message.receive_v1",
        actor=actor,
        payload={
            "title": title,
            "body": body,
            "actor": actor,
            "address": {"chat_id": str(chat_id)},
            "message_id": message_id,
            "chat_type": str(event_payload.get("chat_type") or ""),
            "message_type": message_type,
            "create_time": created_at,
            "root_id": event_payload.get("root_id"),
            "thread_id": event_payload.get("thread_id"),
        },
    )
    trigger_id = str(ingested["trigger_id"])
    duplicate = not ingested.get("created", True)
    existing_ticket = service.ticket_for_thread(thread_id)
    follow_up = existing_ticket is not None and not duplicate
    ticket_id: str
    router = RouterEngine(service.db, service)
    if existing_ticket is not None:
        # ingest_trigger already fanned this message into the subscribed Ticket.
        ticket_id = str(existing_ticket["id"])
    else:
        try:
            candidate_priority = max(
                0, min(100, int(config.get("candidate_priority") or 0))
            )
        except (TypeError, ValueError):
            candidate_priority = 0
        strength, gate_reason = service.gate_strength(trigger_id)
        if strength is None:
            return {
                "ok": True,
                "ignored": gate_reason,
                "actor": actor,
                "trigger_id": trigger_id,
                "thread_id": thread_id,
            }
        candidate = router.enqueue_candidate(
            trigger_id, strength=strength, priority=candidate_priority
        )
        if not decide:
            return {
                "ok": True,
                "ignored": "candidate queued for resident router",
                "route": {"kind": "deferred", "candidate_id": candidate["candidate_id"]},
                "actor": actor,
                "trigger_id": trigger_id,
                "thread_id": thread_id,
            }
        routed = (
            main_session.decide_candidate(str(candidate["candidate_id"]))
            if main_session is not None
            else router.auto_route(str(candidate["candidate_id"]))
        )
        accepted_ticket = routed.get("ticket_id")
        if routed.get("kind") != "accept" or not accepted_ticket:
            return {
                "ok": True,
                "ignored": routed.get("reason") or "router did not accept",
                "route": routed,
                "actor": actor,
                "trigger_id": trigger_id,
                "thread_id": thread_id,
            }
        ticket_id = str(accepted_ticket)

    project_name = (
        _existing_project(service, threads, ticket_id)
        if existing_ticket is not None
        else ""
    ) or str(config.get("project") or "")
    assignment: dict[str, Any] | None = None
    assignment_error: str | None = None
    if project_name and config.get("auto_assign", True):
        assignments = service.ticket_detail(ticket_id)["assignments"]
        incomplete_assignment = any(
            item["state"] == "pending" and not item.get("executor_thread_id")
            for item in assignments
        )
        active_assignment = any(
            item["state"] in {"pending", "running"}
            and item.get("executor_thread_id")
            for item in assignments
        )
        if not active_assignment and (
            not duplicate or not assignments or incomplete_assignment
        ):
            try:
                assignment = service.assign_ticket(
                    ticket_id, project_name=project_name, actor="feishu-source"
                )
            except LofriError as exc:
                assignment_error = str(exc)

    channel_result: dict[str, Any] | None = None
    if config.get("reply", True):
        channel_result = _queue_feishu_ack(
            service,
            ticket_id,
            follow_up=follow_up,
            actor=actor,
            message_id=message_id,
        )
    return {
        "ok": True,
        "duplicate": duplicate,
        "message_id": message_id,
        "chat_id": chat_id,
        "actor": actor,
        "thread_id": thread_id,
        "trigger_id": trigger_id,
        "ticket_id": ticket_id,
        "follow_up": follow_up,
        "assignment": assignment,
        "assignment_error": assignment_error,
        "channel": channel_result,
    }
