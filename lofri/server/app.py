"""Local web application: REST + SSE + static UI."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import os
import re
import shutil
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from sse_starlette.sse import EventSourceResponse

from lofri import __version__
from lofri.config import Settings, get_settings
from lofri.errors import ConflictError, IllegalTransition, LofriError, NotFoundError
from lofri.events.models import Event
from lofri.github import GitHubError, publish_review
from lofri.llm.client import LLMError, build_llm
from lofri.llm.discovery import discover_catalog
from lofri.llm.registry import (
    PROVIDERS,
    get_provider,
    provider_ids,
    resolve_config,
    save_preference,
)
from lofri.review import create_review_thread
from lofri.scheduler.dispatch import Scheduler
from lofri.server.runs import RunManager
from lofri.server.schemas import (
    AppendRequest,
    AppendResponse,
    ApprovalOut,
    ArtifactOut,
    ArtifactTextOut,
    CreateProjectRequest,
    CreateThreadRequest,
    DecideApprovalRequest,
    DecideApprovalResponse,
    EventOut,
    FeishuBindRequest,
    FeishuChannelTestRequest,
    FeishuCliConfigRequest,
    FeishuLoginPollRequest,
    GitHubReviewRequest,
    GitHubReviewResponse,
    HealthOut,
    LlmInfoOut,
    MessageOut,
    ModelOut,
    PreflightRequest,
    ProjectOut,
    ProviderOut,
    ReviewRequest,
    ReviewResponse,
    RunRequest,
    RunStatusOut,
    SimpleCommandRequest,
    SimpleCommandResponse,
    StepOut,
    SuperagentAnswerRequest,
    SuperagentCandidateRequest,
    SuperagentGoalItemConfirmRequest,
    SuperagentGoalRequest,
    SuperagentPolicyRequest,
    SuperagentReportRequest,
    SuperagentRestartRequest,
    SuperagentRetryRequest,
    SuperagentRouteRequest,
    SuperagentSourceRequest,
    TestLlmResponse,
    ThreadSummary,
    UseLlmRequest,
)
from lofri.service import attachments as attachment_store
from lofri.service.capabilities import preflight_task
from lofri.service.command_risk import classify_command
from lofri.service.iteration import IterationService
from lofri.service.project_detail import file_tree
from lofri.service.project_detail import summarise as summarise_project
from lofri.service.state_machine import TERMINAL, ThreadStatus
from lofri.service.thread_service import ThreadService, service_for
from lofri.store.migrate import current_version
from lofri.superagent import feishu_binding
from lofri.superagent.effects import EffectRunner
from lofri.superagent.feishu import (
    FeishuError,
    add_feishu_profile,
    allowed_feishu_chat_ids,
    feishu_event_text,
    handle_feishu_event,
    list_feishu_chats,
    parse_feishu_webhook,
    probe_lark_cli,
    verify_feishu_webhook_signature,
)
from lofri.superagent.github_source import handle_github_event
from lofri.superagent.main_session import MainSession
from lofri.superagent.passes import PassRunner
from lofri.superagent.planner import GoalPlanner
from lofri.superagent.poller import SourcePoller
from lofri.superagent.router import RouterEngine
from lofri.superagent.semantic_watchdog import SemanticWatchdog
from lofri.superagent.service import SuperagentService
from lofri.superagent.watchdog import Watchdog

DEFAULT_WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


_GREETINGS = {"hi", "hello", "你好", "嗨", "在吗", "谢谢", "thanks"}
_TASK_STARTERS = (
    "新建",
    "创建",
    "实现",
    "修复",
    "写",
    "生成",
    "添加",
    "删除",
    "修改",
    "改",
    "重构",
    "运行",
    "部署",
    "提交",
    "安装",
    "执行",
    "补",
)
_QUESTION_HINTS = (
    "吗",
    "呢",
    "什么",
    "为什么",
    "怎么",
    "如何",
    "哪",
    "谁",
    "多少",
    "是否",
    "能否",
    "介绍",
    "解释",
    "区别",
    "对比",
)
_WORKSPACE_HINTS = (
    "工作区",
    "这个项目",
    "项目里",
    "仓库",
    "代码库",
    "目录里",
    "当前目录",
    "文件里",
)


def _looks_like_question(text: str) -> bool:
    value = text.strip()
    if not value:
        return False
    lowered = value.lower().strip("，,。!！")
    if lowered in _GREETINGS:
        return True
    if value.startswith(_TASK_STARTERS):
        return False
    # 问句只要指向当前工作区/项目内容，就需要工具去实际查看，按任务处理。
    if any(hint in value for hint in _WORKSPACE_HINTS):
        return False
    if value.endswith(("?", "？")):
        return True
    return any(hint in value for hint in _QUESTION_HINTS)


def _display_path(path: Path) -> str:
    """Show a home-relative path so the UI does not expose the local username."""
    try:
        relative = path.resolve().relative_to(Path.home().resolve())
    except ValueError:
        return str(path)
    return f"~/{relative.as_posix()}"


def _llm_info(settings: Settings) -> LlmInfoOut:
    try:
        resolved = resolve_config(settings, require_key=False)
    except LofriError as exc:
        return LlmInfoOut(configured=False, error=str(exc))
    return LlmInfoOut(
        configured=True,
        provider=resolved.provider,
        label=resolved.label,
        protocol=resolved.protocol,
        model=resolved.model,
        base_url=resolved.base_url,
        masked_key=resolved.masked_key,
        key_source=resolved.key_source,
        source=resolved.source,
    )


def _event_out(event: Event) -> EventOut:
    return EventOut(
        id=event.id,
        seq=event.seq,
        type=event.type,
        actor=event.actor,
        step_id=event.step_id,
        payload=event.payload,
        created_at=event.created_at,
    )


def _step_out(row: Any) -> StepOut:
    output = None
    raw = row["output_json"]
    if raw:
        try:
            output = json.loads(raw)
        except json.JSONDecodeError:
            output = raw
    return StepOut(
        step_no=int(row["step_no"]),
        attempt=int(row["attempt"]),
        phase=str(row["phase"]),
        status=str(row["status"]),
        started_at=str(row["started_at"]),
        ended_at=row["ended_at"],
        output=output,
    )


def _project_names(service: ThreadService) -> dict[str, str]:
    return {str(project["id"]): str(project["name"]) for project in service.list_projects()}


def _project_policy_out(project: Any) -> tuple[str, str, str | None]:
    try:
        policy = json.loads(project["policy_json"] or "{}")
    except json.JSONDecodeError:
        policy = {}
    if not isinstance(policy, dict):
        policy = {}
    repo = policy.get("github_repo")
    return (
        str(policy.get("sandbox", "auto")),
        str(policy.get("trust_level", "dev")),
        str(repo) if repo else None,
    )


def _thread_summary(row: Any, project_names: dict[str, str]) -> ThreadSummary:
    return ThreadSummary(
        id=str(row["id"]),
        project_id=str(row["project_id"]),
        project_name=project_names.get(str(row["project_id"])),
        title=str(row["title"]),
        status=str(row["status"]),
        attempt=int(row["attempt"]),
        priority=int(row["priority"]),
        used_tokens=int(row["used_tokens"]),
        used_usd=float(row["used_usd"] or 0.0),
        error=str(row["error"]) if row["error"] else None,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        summary=str(row["summary"]),
    )


def _approval_out(row: Any, service: ThreadService) -> ApprovalOut:
    request: dict[str, Any] = {}
    try:
        parsed = json.loads(row["request_json"])
        if isinstance(parsed, dict):
            request = parsed
    except json.JSONDecodeError:
        request = {}
    thread = service.get_thread(str(row["thread_id"]))
    risk_class = "unknown"
    if request.get("tool") == "shell_exec":
        command = str((request.get("args") or {}).get("command") or "")
        risk_class = classify_command(command)
    return ApprovalOut(
        id=str(row["id"]),
        thread_id=str(row["thread_id"]),
        thread_title=str(thread["title"]) if thread is not None else None,
        tool_call_id=row["tool_call_id"],
        kind=str(row["kind"]),
        request=request,
        risk_class=risk_class,
        status=str(row["status"]),
        created_at=str(row["created_at"]),
        decided_by=row["decided_by"],
        decided_at=row["decided_at"],
        reason=row["reason"],
    )


def create_app(
    *,
    settings: Settings | None = None,
    service: ThreadService | None = None,
    llm_factory: Any = None,
    web_dist: Path | None = None,
    enable_passes: bool = False,
    enable_scheduler: bool = True,
) -> FastAPI:
    resolved_settings = settings or get_settings()
    resolved_settings.ensure_dirs()
    thread_service = service or service_for(resolved_settings)
    iteration_service = IterationService(thread_service.db, thread_service)
    llm_factory = llm_factory or build_llm
    run_manager = RunManager(
        thread_service,
        resolved_settings,
        llm_factory=llm_factory,
    )
    dist = Path(os.environ.get("LOFRI_WEB_DIST", str(web_dist or DEFAULT_WEB_DIST)))

    app = FastAPI(
        title="Lofri",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.settings = resolved_settings
    app.state.service = thread_service
    app.state.run_manager = run_manager

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    api = APIRouter(prefix="/api/v1")

    @api.get("/health", response_model=HealthOut)
    def health() -> HealthOut:
        return HealthOut(
            status="ok",
            version=__version__,
            db=_display_path(resolved_settings.db_path),
            schema_version=current_version(thread_service.db.conn),
            ui_available=(dist / "index.html").exists(),
            llm=_llm_info(resolved_settings),
        )

    @api.post("/preflight")
    def preflight(payload: PreflightRequest) -> dict[str, Any]:
        return preflight_task(payload.goal).as_dict()

    # ------------------------------------------------------------------ projects
    @api.get("/projects", response_model=list[ProjectOut])
    def list_projects() -> list[ProjectOut]:
        names = _project_names(thread_service)
        counts: dict[str, int] = {}
        for row in thread_service.list_threads(limit=5000):
            key = str(row["project_id"])
            counts[key] = counts.get(key, 0) + 1
        projects = []
        for project in thread_service.list_projects():
            pid = str(project["id"])
            sandbox_name, trust_level, github_repo = _project_policy_out(project)
            projects.append(
                ProjectOut(
                    id=pid,
                    name=str(project["name"]),
                    workspace_dir=str(project["workspace_dir"]),
                    max_parallel=int(project["max_parallel"]),
                    created_at=str(project["created_at"]),
                    thread_count=counts.get(pid, 0),
                    sandbox=sandbox_name,
                    trust_level=trust_level,
                    github_repo=github_repo,
                )
            )
        del names
        return projects

    @api.post("/projects", response_model=ProjectOut, status_code=201)
    def create_project(payload: CreateProjectRequest) -> ProjectOut:
        try:
            thread_service.create_project(payload.name, payload.path)
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"invalid workspace: {exc}") from exc
        project = thread_service.get_project_by_name(payload.name)
        if project is None:  # pragma: no cover - defensive
            raise HTTPException(status_code=500, detail="project vanished")
        sandbox_name, trust_level, github_repo = _project_policy_out(project)
        return ProjectOut(
            id=str(project["id"]),
            name=str(project["name"]),
            workspace_dir=str(project["workspace_dir"]),
            max_parallel=int(project["max_parallel"]),
            created_at=str(project["created_at"]),
            thread_count=0,
            sandbox=sandbox_name,
            trust_level=trust_level,
            github_repo=github_repo,
        )

    @api.get("/projects/{name}/detail")
    def project_detail(name: str) -> dict[str, Any]:
        project = thread_service.get_project_by_name(name)
        if project is None:
            raise HTTPException(status_code=404, detail=f"project not found: {name}")
        pid = str(project["id"])
        rows = thread_service.list_threads(project_id=pid, limit=1000)
        sandbox_name, trust_level, github_repo = _project_policy_out(project)
        files, truncated = file_tree(
            Path(str(project["workspace_dir"])), depth=2, limit=200
        )
        file_source = "project"
        file_thread: dict[str, Any] | None = None
        # Tasks with isolated workspaces write into their own copies, so the
        # project base can stay empty. Fall back to the newest copy that has
        # files instead of showing an empty tree.
        if not files:
            for row in rows[:20]:
                workspace = row["workspace_dir"]
                if not workspace:
                    continue
                copied, copied_truncated = file_tree(Path(str(workspace)), depth=2, limit=200)
                if copied:
                    files, truncated = copied, copied_truncated
                    file_source = "thread"
                    file_thread = {"id": str(row["id"]), "title": str(row["title"])}
                    break
        return {
            "project": {
                "id": pid,
                "name": str(project["name"]),
                "workspace_dir": str(project["workspace_dir"]),
                "max_parallel": int(project["max_parallel"]),
                "created_at": str(project["created_at"]),
                "thread_count": len(rows),
                "sandbox": sandbox_name,
                "trust_level": trust_level,
                "github_repo": github_repo,
            },
            "stats": summarise_project(rows),
            "files": files,
            "truncated": truncated,
            "file_source": file_source,
            "file_thread": file_thread,
        }

    @api.get("/artifacts/{artifact_id}")
    def download_artifact(artifact_id: str) -> FileResponse:
        artifact = thread_service.get_artifact(artifact_id)
        if artifact is None:
            raise HTTPException(status_code=404, detail="artifact not found")
        thread = thread_service.get_thread(str(artifact["thread_id"]))
        if thread is None or not artifact["rel_path"]:
            raise HTTPException(status_code=404, detail="artifact file missing")
        workspace = Path(str(thread["workspace_dir"])).resolve()
        target = (workspace / str(artifact["rel_path"])).resolve()
        if workspace not in target.parents or not target.is_file():
            raise HTTPException(status_code=404, detail="artifact file missing")
        return FileResponse(target, filename=str(artifact["name"]))

    @api.get("/artifacts/{artifact_id}/text", response_model=ArtifactTextOut)
    def artifact_text(artifact_id: str) -> ArtifactTextOut:
        artifact = thread_service.get_artifact(artifact_id)
        if artifact is None:
            raise HTTPException(status_code=404, detail="artifact not found")
        thread = thread_service.get_thread(str(artifact["thread_id"]))
        if thread is None or not artifact["rel_path"]:
            raise HTTPException(status_code=404, detail="artifact file missing")
        workspace = Path(str(thread["workspace_dir"])).resolve()
        target = (workspace / str(artifact["rel_path"])).resolve()
        if workspace not in target.parents or not target.is_file():
            raise HTTPException(status_code=404, detail="artifact file missing")
        raw = target.read_bytes()
        limit = 256 * 1024
        truncated = len(raw) > limit
        content = raw[:limit].decode("utf-8", errors="replace")
        return ArtifactTextOut(
            id=str(artifact["id"]),
            name=str(artifact["name"]),
            content=content,
            truncated=truncated,
        )

    # ------------------------------------------------------------------- review
    @api.post("/review", response_model=ReviewResponse, status_code=201)
    def start_review(payload: ReviewRequest) -> ReviewResponse:
        try:
            thread_id = create_review_thread(
                thread_service,
                project=payload.project,
                base=payload.base,
                head=payload.head,
                focus=payload.focus,
                priority=payload.priority,
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        run_state = None
        run_error = None
        if payload.auto_run:
            try:
                record = run_manager.start(
                    thread_id, RunRequest(mode="agent", max_steps=32)
                )
                run_state = record.state
            except LofriError as exc:
                run_error = str(exc)
        return ReviewResponse(
            thread_id=thread_id,
            project=payload.project,
            base=payload.base,
            head=payload.head,
            run_state=run_state,
            run_error=run_error,
        )

    # ------------------------------------------------------------------ webhook
    def _feishu_decision(text: str) -> str | None:
        words = [w for w in re.split(r"[\s,，。.!！:：、]+", text.strip().lower()) if w]
        approve = {"批准", "同意", "通过", "approve", "approved", "ok", "yes"}
        reject = {"拒绝", "驳回", "reject", "rejected", "no"}
        for word in words:
            if word in reject:
                return "reject"
            if word in approve:
                return "approve"
        return None

    def _feishu_try_approval(
        superagent: SuperagentService,
        source: dict[str, Any],
        message: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Decide the chat's current pending approval from a short text command."""
        text = feishu_event_text(message)
        if not text:
            return None
        decision = _feishu_decision(text)
        if decision is None:
            return None
        chat_id = str(message.get("chat_id") or "")
        thread = superagent.find_thread_by_external(str(source["id"]), chat_id)
        if thread is None:
            return None
        ticket = superagent.ticket_for_thread(str(thread["id"]))
        if ticket is None:
            return None
        ticket_id = str(ticket["id"])
        detail = superagent.ticket_detail(ticket_id)
        executor_ids = [
            str(item["executor_thread_id"])
            for item in reversed(detail["assignments"])
            if item.get("executor_thread_id")
        ]
        pending: list[Any] = []
        for executor_id in executor_ids:
            pending = thread_service.list_approvals(
                status="pending", thread_id=executor_id
            )
            if pending:
                break
        if not pending:
            return None
        approval = pending[-1]
        approval_id = str(approval["id"])
        try:
            request = json.loads(approval["request_json"] or "{}")
        except json.JSONDecodeError:
            request = {}
        args = request.get("args") if isinstance(request.get("args"), dict) else {}
        tool = str(request.get("tool") or request.get("name") or approval_id)
        command = str(args.get("command") or "")
        if (
            decision == "approve"
            and command
            and classify_command(command) == "destructive"
            and "确认" not in text
        ):
            superagent.reply_ticket(
                ticket_id,
                "该操作被标记为破坏性命令。确认执行请回复：确认批准",
                actor="feishu-source",
                dedupe_key=f"feishu-approval:{approval_id}:ack",
            )
            return {"ok": True, "approval_id": approval_id, "decision": "needs_ack"}
        reviewer = f"feishu:{message.get('sender_id') or 'user'}"
        try:
            result = thread_service.decide_approval(
                approval_id, decision=decision, reviewer=reviewer, reason="decided via Feishu"
            )
        except (NotFoundError, ConflictError) as exc:
            superagent.reply_ticket(
                ticket_id,
                f"审批未执行：{exc}",
                actor="feishu-source",
                dedupe_key=f"feishu-approval:{approval_id}:error",
            )
            return {"ok": True, "approval_id": approval_id, "error": str(exc)}
        with contextlib.suppress(LofriError):
            run_manager.resume(str(result["thread_id"]))
        label = "通过" if decision == "approve" else "拒绝"
        superagent.reply_ticket(
            ticket_id,
            f"审批已{label}：{tool}",
            actor="feishu-source",
            dedupe_key=f"feishu-approval:{approval_id}:{decision}",
        )
        return {
            "ok": True,
            "approval_id": approval_id,
            "decision": decision,
            "thread_id": str(result["thread_id"]),
        }

    @api.post("/webhooks/feishu")
    async def feishu_webhook(request: Request) -> dict[str, Any]:
        secret = resolved_settings.feishu_webhook_secret or ""
        if not secret:
            raise HTTPException(
                status_code=503,
                detail="LOFRI_FEISHU_WEBHOOK_SECRET is not configured",
            )
        body = await request.body()
        try:
            verify_feishu_webhook_signature(
                body=body,
                timestamp=request.headers.get("x-lark-timestamp", ""),
                nonce=request.headers.get("x-lark-nonce", ""),
                secret=secret,
                signature=request.headers.get("x-lark-signature", ""),
            )
        except FeishuError as exc:
            raise HTTPException(status_code=exc.status or 401, detail=str(exc)) from exc
        try:
            payload = json.loads(body or b"{}")
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="invalid JSON") from exc
        try:
            parsed = parse_feishu_webhook(
                payload,
                verification_token=resolved_settings.feishu_verification_token or "",
            )
        except FeishuError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc
        if parsed["kind"] == "challenge":
            return {"challenge": parsed["challenge"]}
        if parsed["kind"] != "message":
            return {"ok": True, "ignored": parsed.get("event_type")}
        message = parsed["message"]
        superagent = _superagent()
        source = superagent.find_feishu_source(str(message.get("chat_id") or ""))
        if source is None:
            return {
                "ok": True,
                "ignored": "no superagent source for chat",
                "chat_id": message.get("chat_id"),
            }
        approval = _feishu_try_approval(superagent, source, message)
        if approval is not None:
            return {"ok": True, "approval": approval}
        try:
            result = handle_feishu_event(
                superagent, thread_service, source, message, main_session=None
            )
        except FeishuError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc
        return {"ok": True, "superagent": result}

    @api.post("/webhooks/github", status_code=202)
    async def github_webhook(request: Request) -> dict[str, Any]:
        secret = os.environ.get("GITHUB_WEBHOOK_SECRET", "")
        if not secret:
            raise HTTPException(status_code=503, detail="GITHUB_WEBHOOK_SECRET is not configured")
        body = await request.body()
        signature = request.headers.get("x-hub-signature-256", "")
        expected = "sha256=" + hmac.new(
            secret.encode("utf-8"), body, hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise HTTPException(status_code=401, detail="invalid webhook signature")

        event = request.headers.get("x-github-event", "")
        if event == "ping":
            return {"ok": True, "pong": True}
        if event in {
            "issues",
            "issue_comment",
            "pull_request_review_comment",
            "pull_request_review",
        }:
            try:
                payload = json.loads(body or b"{}")
            except json.JSONDecodeError as exc:
                raise HTTPException(status_code=400, detail="invalid JSON") from exc
            repo = str((payload.get("repository") or {}).get("full_name") or "")
            superagent = _superagent()
            source = superagent.find_github_source(repo)
            if source is None:
                return {"ok": True, "ignored": "no superagent source for repo", "repo": repo}
            result = handle_github_event(
                superagent,
                thread_service,
                source,
                payload,
                event=event,
                delivery_id=request.headers.get("x-github-delivery", ""),
                main_session=_main_session(),
            )
            return {"ok": True, "superagent": result}
        if event != "pull_request":
            return {"ok": True, "ignored": f"event:{event}"}

        try:
            payload = json.loads(body or b"{}")
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="invalid JSON") from exc

        # PR lifecycle owns the end of a Superagent Ticket, so it must be recorded
        # even for actions the legacy review flow below ignores (closed/merged).
        superagent_result: dict[str, Any] | None = None
        pr_repo = str((payload.get("repository") or {}).get("full_name") or "")
        if pr_repo:
            superagent = _superagent()
            pr_source = superagent.find_github_source(pr_repo)
            if pr_source is not None:
                superagent_result = handle_github_event(
                    superagent,
                    thread_service,
                    pr_source,
                    payload,
                    event=event,
                    delivery_id=request.headers.get("x-github-delivery", ""),
                    main_session=_main_session(),
                )

        action = payload.get("action")
        if action not in {"opened", "synchronize", "reopened"}:
            return {
                "ok": True,
                "ignored": f"action:{action}",
                "superagent": superagent_result,
            }

        pull = payload.get("pull_request") or {}
        repository = payload.get("repository") or {}
        repo = str(repository.get("full_name", ""))
        base = str((pull.get("base") or {}).get("ref", ""))
        head = str((pull.get("head") or {}).get("ref", ""))
        number = pull.get("number")
        if not repo or not base or not head or not isinstance(number, int):
            raise HTTPException(status_code=400, detail="incomplete pull_request payload")

        delivery = request.headers.get("x-github-delivery", "")
        if delivery:
            claimed = thread_service.claim_webhook_delivery(
                delivery,
                event=event,
                repo=repo,
                pr_number=number,
            )
            if not claimed:
                return {
                    "ok": True,
                    "ignored": "duplicate delivery",
                    "superagent": superagent_result,
                }

        project = thread_service.find_project_by_github_repo(repo)
        if project is None:
            if delivery:
                thread_service.release_webhook_delivery(delivery)
            return {
                "ok": True,
                "ignored": "no project mapped to repo",
                "repo": repo,
                "superagent": superagent_result,
            }

        base_ref, head_ref = base, head
        try:
            policy = json.loads(project["policy_json"] or "{}")
        except json.JSONDecodeError:
            policy = {}
        if isinstance(policy, dict) and policy.get("github_auto_fetch"):
            from lofri.git_sync import fetch_pr_refs

            try:
                base_ref, head_ref = fetch_pr_refs(
                    project["workspace_dir"],
                    base=base,
                    head=head,
                    pr_number=number,
                )
            except LofriError as exc:
                if delivery:
                    thread_service.release_webhook_delivery(delivery)
                raise HTTPException(status_code=502, detail=f"git fetch failed: {exc}") from exc

        try:
            thread_id = create_review_thread(
                thread_service,
                project=str(project["name"]),
                base=base_ref,
                head=head_ref,
                focus=f"GitHub PR #{number}: {pull.get('title', '')}",
                title=f"PR review: {repo}#{number}",
            )
            record = run_manager.start(
                thread_id, RunRequest(mode="agent", max_steps=32)
            )
        except LofriError as exc:
            if delivery:
                thread_service.release_webhook_delivery(delivery)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if delivery:
            thread_service.mark_webhook_thread(delivery, thread_id)
        return {
            "ok": True,
            "thread_id": thread_id,
            "run_state": record.state,
            "repo": repo,
            "pr": number,
            "base": base_ref,
            "head": head_ref,
            "superagent": superagent_result,
        }

    # --------------------------------------------------------------- superagent
    def _superagent() -> SuperagentService:
        assessor = None
        try:
            from lofri.superagent.assessor import LLMAssessor

            assessor = LLMAssessor(llm_factory(resolved_settings))
        except Exception:
            assessor = None
        return SuperagentService(
            thread_service.db, thread_service, assessor=assessor
        )

    def _router() -> RouterEngine:
        return RouterEngine(thread_service.db, _superagent())

    def _router_snapshot(after_message_id: str | None = None) -> dict[str, Any]:
        router = _router()
        detail = router.main_session()
        messages = detail["messages"]
        delta = after_message_id is not None
        if after_message_id:
            index = next(
                (
                    position
                    for position, item in enumerate(messages)
                    if item["id"] == after_message_id
                ),
                None,
            )
            messages = messages[index + 1 :] if index is not None else []
        last_id = (
            str(detail["messages"][-1]["id"])
            if detail["messages"]
            else None
        )
        return {
            "session": detail["session"],
            "messages": messages,
            "delta": delta,
            "last_message_id": last_id,
            "candidates": router.list_candidates(),
            "route_decisions": router.list_route_decisions(),
        }

    def _main_session() -> MainSession:
        llm = None
        try:
            llm = llm_factory(resolved_settings)
        except Exception:
            llm = None
        return MainSession(thread_service.db, _router(), llm=llm)

    def _planner() -> GoalPlanner:
        llm = None
        try:
            llm = llm_factory(resolved_settings)
        except Exception:
            llm = None
        return GoalPlanner(thread_service.db, _superagent(), _router(), llm=llm)

    @api.post("/superagent/router/run")
    def superagent_router_run() -> dict[str, Any]:
        return {"results": _main_session().run_once()}

    def _deliver_input(ticket_id: str, input_id: str) -> str | None:
        input_row = next(
            (
                item
                for item in _router().list_inputs(ticket_id)
                if item["id"] == input_id
            ),
            None,
        )
        if input_row is None:
            raise RuntimeError(f"input not found: {input_id}")
        detail = _superagent().ticket_detail(ticket_id)
        assignment = next(
            (
                item
                for item in reversed(detail["assignments"])
                if item.get("executor_thread_id")
            ),
            None,
        )
        if assignment is None:
            raise RuntimeError(f"no executor thread for ticket: {ticket_id}")
        trigger_id = input_row.get("trigger_id")
        payload = input_row.get("payload") or {}
        content = str(payload.get("body") or payload.get("note") or "")
        if payload.get("answer"):
            question = str(payload.get("question") or "")
            content = f"Answer to your question ({question}): {payload['answer']}"
        if not content and trigger_id:
            trigger = _superagent().get_trigger(str(trigger_id))
            trigger_payload = trigger.get("payload") or {}
            content = str(
                trigger_payload.get("body") or trigger_payload.get("title") or ""
            )
        message = f"[Superagent input {input_id}]\n{content or 'New ticket input'}"
        executor_thread_id = str(assignment["executor_thread_id"])
        already_appended = any(
            str(item.get("content") or "").startswith(f"[Superagent input {input_id}]")
            for item in thread_service.list_messages(executor_thread_id)
        )
        if not already_appended:
            thread_service.append_message(
                executor_thread_id,
                role="user",
                content=message,
            )
        if input_row.get("kind") == "context":
            return None
        run_manager.steer(executor_thread_id, message, persisted=True)
        thread = thread_service.get_thread(executor_thread_id)
        if thread is not None and thread["status"] in {"COMPLETED", "SUSPENDED"}:
            return executor_thread_id
        return None

    def _effect_runner() -> EffectRunner:
        def launch(thread_id: str) -> Any:
            thread = thread_service.get_thread(thread_id)
            if thread is not None and thread["status"] == "COMPLETED":
                thread_service.transition(thread_id, "iterate", actor="superagent")
            try:
                return run_manager.start(
                    thread_id,
                    RunRequest(mode="agent", max_steps=32),
                )
            except ConflictError:
                record = run_manager.get(thread_id)
                if record is not None and record.state == "running":
                    return record
                raise

        def can_launch(thread_id: str) -> bool:
            active_thread_ids = run_manager.active_thread_ids()
            if thread_id in active_thread_ids:
                return True
            thread = thread_service.get_thread(thread_id)
            if thread is None:
                return False
            project_name = str(thread["project_name"])
            project = thread_service.get_project_by_name(project_name)
            limit = (
                int(project["max_parallel"])
                if project is not None
                else resolved_settings.superagent_max_parallel
            )
            # One slot beyond the autonomous limit is reserved for human requests,
            # so proactive work can never starve an explicit ask.
            if _superagent().is_human_initiated(thread_id):
                limit += 1
            active = 0
            for active_thread_id in active_thread_ids:
                active_thread = thread_service.get_thread(active_thread_id)
                if (
                    active_thread is not None
                    and str(active_thread["project_name"]) == project_name
                ):
                    active += 1
            return active < limit

        return EffectRunner(
            thread_service.db,
            _router(),
            launch=launch,
            deliver=_deliver_input,
            can_launch=can_launch,
            send_outbound=_superagent().send_outbound,
        )

    @api.post("/superagent/passes")
    def superagent_passes() -> dict[str, Any]:
        return {"results": _effect_runner().run_due()}

    def _recovery_tick() -> list[str]:
        recovered = thread_service.recover(force=False)
        for thread_id in recovered:
            record = run_manager.get(thread_id)
            if record is not None and record.state == "running":
                continue
            try:
                run_manager.start(
                    thread_id,
                    RunRequest(mode="agent", max_steps=32),
                )
            except Exception:
                continue
        return recovered

    def _superagent_tick() -> dict[str, Any]:
        expired = _router().expire_candidates()
        return {"results": _effect_runner().run_due(), "expired": expired}

    def _recover_watchdog_assignment(assignment_id: str) -> bool:
        assignment = _superagent().get_assignment(assignment_id)
        if assignment["state"] != "running" or not assignment["executor_thread_id"]:
            return False
        return str(assignment["executor_thread_id"]) in _recovery_tick()

    def _semantic_watchdog() -> SemanticWatchdog:
        llm = None
        try:
            llm = llm_factory(resolved_settings)
        except Exception:
            llm = None
        return SemanticWatchdog(
            thread_service.db,
            _superagent(),
            llm=llm,
            recover=_recover_watchdog_assignment,
        )

    def _watchdog_tick() -> dict[str, Any]:
        report = Watchdog(thread_service.db).inspect()
        report["semantic"] = _semantic_watchdog().run_once().get("semantic")
        app.state.watchdog_report = report
        return report

    def _source_poller() -> SourcePoller:
        return SourcePoller(_superagent(), thread_service)

    def _poll_tick() -> list[dict[str, Any]]:
        return _source_poller().poll_all()

    def _router_tick() -> list[dict[str, Any]]:
        return _main_session().run_once()

    def _planner_tick() -> list[dict[str, Any]]:
        return _planner().run_pass()

    pass_runner = PassRunner(_superagent_tick, interval_s=1.0)
    recovery_runner = PassRunner(_recovery_tick, interval_s=15.0)
    watchdog_runner = PassRunner(_watchdog_tick, interval_s=60.0)
    poll_runner = PassRunner(_poll_tick, interval_s=60.0)
    router_runner = PassRunner(_router_tick, interval_s=5.0)
    planner_runner = PassRunner(_planner_tick, interval_s=10.0)
    scheduler = Scheduler(
        thread_service,
        run_manager,
        max_concurrent=resolved_settings.scheduler_max_concurrent,
        iteration=iteration_service,
    )
    scheduler_runner = PassRunner(
        scheduler.tick, interval_s=resolved_settings.scheduler_interval_s
    )
    app.state.pass_runner = pass_runner
    app.state.recovery_runner = recovery_runner
    app.state.watchdog_runner = watchdog_runner
    app.state.poll_runner = poll_runner
    app.state.router_runner = router_runner
    app.state.planner_runner = planner_runner
    app.state.scheduler = scheduler
    app.state.scheduler_runner = scheduler_runner
    if enable_passes:
        app.router.add_event_handler("startup", pass_runner.start)
        app.router.add_event_handler("startup", recovery_runner.start)
        app.router.add_event_handler("startup", watchdog_runner.start)
        app.router.add_event_handler("startup", poll_runner.start)
        app.router.add_event_handler("startup", router_runner.start)
        app.router.add_event_handler("startup", planner_runner.start)
        app.router.add_event_handler("shutdown", pass_runner.stop)
        app.router.add_event_handler("shutdown", recovery_runner.stop)
        app.router.add_event_handler("shutdown", watchdog_runner.stop)
        app.router.add_event_handler("shutdown", poll_runner.stop)
        app.router.add_event_handler("shutdown", router_runner.stop)
        app.router.add_event_handler("shutdown", planner_runner.stop)
        if enable_scheduler:
            app.router.add_event_handler("startup", scheduler_runner.start)
            app.router.add_event_handler("shutdown", scheduler_runner.stop)

    @api.get("/scheduler")
    def scheduler_status() -> dict[str, Any]:
        return {
            "running": scheduler_runner.running,
            "enabled": enable_passes and enable_scheduler,
            "max_concurrent": scheduler.max_concurrent,
            "active": run_manager.active_count(),
            "dispatched": scheduler.dispatched,
            "blocked": scheduler.blocked,
            "pending": len(thread_service.list_claimable(limit=100)),
        }

    @api.get("/superagent/watchdog")
    def superagent_watchdog() -> dict[str, Any]:
        return _watchdog_tick()

    @api.post("/superagent/watchdog/run")
    def superagent_watchdog_run() -> dict[str, Any]:
        return _semantic_watchdog().run_once(force=True)

    @api.get("/superagent/watchdog/session")
    def superagent_watchdog_session() -> dict[str, Any]:
        return _semantic_watchdog().session()

    @api.post("/superagent/watchdog/ask")
    def superagent_watchdog_ask(
        payload: Annotated[dict[str, Any], Body(...)],
    ) -> dict[str, Any]:
        try:
            return _semantic_watchdog().ask(str(payload.get("question") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @api.get("/superagent/attention-metrics")
    def superagent_attention_metrics() -> dict[str, Any]:
        return _superagent().attention_metrics()

    @api.get("/superagent/router")
    def superagent_router() -> dict[str, Any]:
        return _router().main_session()

    @api.get("/superagent/candidates")
    def superagent_candidates(
        state: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        return _router().list_candidates(state=state, limit=limit)

    @api.post("/superagent/candidates")
    def superagent_enqueue_candidate(payload: SuperagentCandidateRequest) -> dict[str, Any]:
        try:
            return _router().enqueue_candidate(
                payload.trigger_id,
                strength=payload.strength,
                policy_version=payload.policy_version,
                priority=payload.priority,
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/superagent/candidates/{candidate_id}/deliver")
    def superagent_deliver_candidate(candidate_id: str) -> dict[str, Any]:
        try:
            return _router().deliver_candidate(candidate_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.get("/superagent/route-decisions")
    def superagent_route_decisions(
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        return _router().list_route_decisions(limit=limit)

    @api.get("/superagent/stream")
    async def superagent_stream(request: Request) -> EventSourceResponse:
        async def generator() -> Any:
            last_payload = ""
            last_message_id: str | None = None
            while True:
                if await request.is_disconnected():
                    return
                snapshot = await asyncio.to_thread(_router_snapshot, last_message_id)
                payload = json.dumps(snapshot, ensure_ascii=False, default=str)
                if payload != last_payload:
                    last_payload = payload
                    last_message_id = snapshot.get("last_message_id")
                    yield {"event": "router", "data": payload}
                await asyncio.sleep(2)

        return EventSourceResponse(generator())

    @api.post("/superagent/router/route")
    def superagent_route(payload: SuperagentRouteRequest) -> dict[str, Any]:
        results = _router().route_batch(
            [item.model_dump() for item in payload.decisions]
        )
        return {"results": results}

    @api.get("/superagent/sources")
    def superagent_sources() -> list[dict[str, Any]]:
        sa = _superagent()
        return [
            {**source, **sa.source_policy_detail(str(source["id"]))}
            for source in sa.list_sources()
        ]

    @api.get("/superagent/channels/feishu")
    def superagent_feishu_channel() -> dict[str, Any]:
        sa = _superagent()
        sources = [
            source for source in sa.list_sources() if source.get("kind") == "feishu"
        ]
        chat_ids: set[str] = set()
        allowed: set[str] = set()
        for source in sources:
            chat_ids |= allowed_feishu_chat_ids(source.get("config") or {})
            allowed |= set(sa.source_policy_detail(str(source["id"])).get("allowed") or [])
        return {
            "webhook_path": "/api/v1/webhooks/feishu",
            "webhook_secret_configured": bool(
                resolved_settings.feishu_webhook_secret
            ),
            "verification_token_configured": bool(
                resolved_settings.feishu_verification_token
            ),
            "encrypted_events_supported": False,
            "event_types": ["im.message.receive_v1"],
            "lark_cli": "lark-cli",
            "lark_cli_found": shutil.which("lark-cli") is not None,
            "source_count": len(sources),
            "chat_ids": sorted(chat_ids),
            "allowed_open_ids": sorted(allowed),
        }

    @api.post("/superagent/channels/feishu/test")
    def superagent_feishu_test(
        payload: FeishuChannelTestRequest | None = None,
    ) -> dict[str, Any]:
        config: dict[str, Any] = {}
        if payload is not None and payload.executable:
            config["executable"] = payload.executable.strip()
        try:
            return probe_lark_cli(config)
        except FeishuError as exc:
            return {"ok": False, "error": str(exc)}

    def feishu_cli_config(payload: FeishuCliConfigRequest | None) -> dict[str, Any]:
        config: dict[str, Any] = {}
        if payload is not None:
            if payload.executable and payload.executable.strip():
                config["executable"] = payload.executable.strip()
            if payload.profile and payload.profile.strip():
                config["profile"] = payload.profile.strip()
        return config

    @api.post("/superagent/channels/feishu/login/start")
    def superagent_feishu_login_start(
        payload: FeishuCliConfigRequest | None = None,
    ) -> dict[str, Any]:
        try:
            return feishu_binding.start_login(feishu_cli_config(payload))
        except FeishuError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/superagent/channels/feishu/login/poll")
    def superagent_feishu_login_poll(payload: FeishuLoginPollRequest) -> dict[str, Any]:
        status = feishu_binding.poll_login(payload.job_id)
        if status is None:
            raise HTTPException(status_code=404, detail="login job not found or expired")
        return status

    @api.post("/superagent/channels/feishu/chats")
    def superagent_feishu_chats(
        payload: FeishuCliConfigRequest | None = None,
    ) -> dict[str, Any]:
        try:
            return list_feishu_chats(feishu_cli_config(payload))
        except FeishuError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/superagent/channels/feishu/bind")
    def superagent_feishu_bind(payload: FeishuBindRequest) -> dict[str, Any]:
        config = feishu_cli_config(payload)
        try:
            return add_feishu_profile(
                app_id=payload.app_id.strip(),
                app_secret=payload.app_secret.get_secret_value(),
                name=payload.name.strip(),
                executable=str(config.get("executable") or "lark-cli"),
            )
        except FeishuError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/superagent/sources", status_code=201)
    def superagent_create_source(payload: SuperagentSourceRequest) -> dict[str, Any]:
        sa = _superagent()
        try:
            source_id = sa.create_source(payload.kind, payload.name, payload.config)
            policy = sa.latest_policy()
            sa.set_source_policy(
                source_id,
                int(policy["version"]),
                allowed=payload.allowed,
                bots=payload.bots,
                admission=payload.admission,
            )
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        source = sa.get_source(source_id)
        return {**source, **sa.source_policy_detail(source_id)}

    @api.post("/superagent/sources/{source_id}/poll")
    def superagent_poll_source(source_id: str) -> dict[str, Any]:
        try:
            return _source_poller().poll_source(source_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.put("/superagent/policy")
    def superagent_publish_policy(payload: SuperagentPolicyRequest) -> dict[str, Any]:
        try:
            _superagent().publish_policy(payload.mode, payload.rules)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _superagent().latest_policy()

    @api.get("/superagent/threads")
    def superagent_threads(
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        return _superagent().list_threads(limit=limit)

    @api.get("/superagent/threads/{thread_id}")
    def superagent_thread(thread_id: str) -> dict[str, Any]:
        try:
            return _superagent().thread_detail(thread_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.get("/superagent/evals")
    def superagent_evals(
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        return _superagent().list_evals(limit=limit)

    @api.get("/superagent/attentions")
    def superagent_attentions(
        status: str | None = Query(default="open"),
    ) -> list[dict[str, Any]]:
        return _superagent().list_attentions(status=status)

    @api.get("/superagent/policy")
    def superagent_policy() -> dict[str, Any]:
        return _superagent().latest_policy()

    @api.post("/superagent/goals")
    def superagent_create_goal(payload: SuperagentGoalRequest) -> dict[str, Any]:
        try:
            snapshot = _planner().create_goal(
                payload.title,
                payload.goal,
                source_id=payload.source_id,
                actor=payload.actor,
                project=payload.project,
                max_iterations=payload.max_iterations,
                max_items=payload.max_items,
            )
            if payload.auto_plan:
                snapshot = _planner().plan(str(snapshot["goal"]["id"]))
            return snapshot
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.get("/superagent/goals")
    def superagent_goals(
        status: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        return _planner().list_goals(status=status, limit=limit)

    @api.get("/superagent/goals/{goal_id}")
    def superagent_goal(goal_id: str) -> dict[str, Any]:
        try:
            return _planner().snapshot(goal_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/superagent/goals/{goal_id}/plan")
    def superagent_plan_goal(goal_id: str) -> dict[str, Any]:
        try:
            return _planner().plan(goal_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/superagent/goals/{goal_id}/pass")
    def superagent_goal_pass(goal_id: str) -> dict[str, Any]:
        try:
            return _planner().pass_once(goal_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/superagent/goals/{goal_id}/items/{item_id}/confirm")
    def superagent_confirm_goal_item(
        goal_id: str, item_id: str, payload: SuperagentGoalItemConfirmRequest
    ) -> dict[str, Any]:
        try:
            return _planner().confirm_item_done(
                goal_id,
                item_id,
                evidence=payload.evidence,
                actor=payload.actor,
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/superagent/goals/{goal_id}/pause")
    def superagent_pause_goal(goal_id: str) -> dict[str, Any]:
        try:
            return _planner().pause_goal(goal_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except IllegalTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.post("/superagent/goals/{goal_id}/resume")
    def superagent_resume_goal(goal_id: str) -> dict[str, Any]:
        try:
            return _planner().resume_goal(goal_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except IllegalTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.get("/superagent/tickets")
    def superagent_tickets(
        state: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        return _superagent().list_tickets(state=state, limit=limit)

    @api.get("/superagent/tickets/{ticket_id}")
    def superagent_ticket(ticket_id: str) -> dict[str, Any]:
        try:
            return _superagent().ticket_detail(ticket_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/superagent/tickets/{ticket_id}/retry")
    def superagent_retry(
        ticket_id: str, payload: SuperagentRetryRequest
    ) -> dict[str, Any]:
        try:
            return _superagent().retry_ticket(
                ticket_id, project_name=payload.project, actor=payload.actor
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ConflictError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.post("/superagent/tickets/{ticket_id}/stop")
    def superagent_stop(ticket_id: str) -> dict[str, Any]:
        try:
            service = _superagent()
            executor_ids = [
                str(assignment["executor_thread_id"])
                for assignment in service.ticket_detail(ticket_id)["assignments"]
                if assignment.get("executor_thread_id")
            ]
            result = service.stop_ticket(ticket_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        for thread_id in executor_ids:
            record = run_manager.get(thread_id)
            if record is not None and record.state == "running":
                run_manager.cancel(thread_id)
        return result

    @api.post("/superagent/assignments/{assignment_id}/run")
    def superagent_run_assignment(assignment_id: str) -> dict[str, Any]:
        try:
            assignment = _superagent().get_assignment(assignment_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        executor_thread_id = assignment.get("executor_thread_id")
        if not executor_thread_id:
            raise HTTPException(status_code=409, detail="assignment has no executor thread")
        try:
            record = run_manager.start(
                str(executor_thread_id),
                RunRequest(mode="agent", max_steps=32),
            )
        except (NotFoundError, ConflictError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "assignment_id": assignment_id,
            "executor_thread_id": executor_thread_id,
            "run_state": record.state,
        }

    @api.post("/superagent/assignments/{assignment_id}/restart")
    def superagent_restart(
        assignment_id: str, payload: SuperagentRestartRequest
    ) -> dict[str, Any]:
        try:
            return _superagent().restart_assignment(
                assignment_id,
                project_name=payload.project,
                recovery_note=payload.recovery_note,
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.post("/superagent/assignments/{assignment_id}/reports")
    def superagent_report(
        assignment_id: str, payload: SuperagentReportRequest
    ) -> dict[str, Any]:
        try:
            return _superagent().report(
                assignment_id,
                kind=payload.kind,
                summary=payload.summary,
                payload=payload.payload,
                question=payload.question,
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ConflictError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.post("/superagent/attentions/{attention_id}/answer")
    def superagent_answer(
        attention_id: str, payload: SuperagentAnswerRequest
    ) -> dict[str, Any]:
        try:
            return _superagent().answer_attention(
                attention_id, answer=payload.answer, actor=payload.actor
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.post("/superagent/recover")
    def superagent_recover() -> dict[str, Any]:
        recovered = _superagent().recover_assignments()
        return {"recovered": recovered}

    # ------------------------------------------------------------------ github
    @api.post("/github/review", response_model=GitHubReviewResponse)
    def github_review(payload: GitHubReviewRequest) -> GitHubReviewResponse:
        try:
            result = publish_review(
                thread_service,
                thread_id=payload.thread_id,
                repo=payload.repo,
                pr_number=payload.pr,
                inline=payload.inline,
                dry_run=payload.dry_run,
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GitHubError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LofriError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return GitHubReviewResponse(
            ok=bool(result.get("ok")),
            dry_run=bool(result.get("dry_run")),
            url=str(result.get("url")),
            event=result.get("event"),
            fallback_event=result.get("fallback_event"),
            review_id=result.get("review_id"),
            state=result.get("state"),
            payload=result.get("payload"),
        )

    # ------------------------------------------------------------------- threads
    @api.post("/threads", response_model=ThreadSummary, status_code=201)
    def create_thread(payload: CreateThreadRequest) -> ThreadSummary:
        try:
            thread_id = thread_service.create_thread(
                project_name=payload.project,
                title=payload.title,
                goal=payload.goal or payload.title,
                priority=payload.priority,
                isolate_workspace=payload.isolate_workspace,
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        thread = thread_service.get_thread(thread_id)
        if thread is None:  # pragma: no cover - defensive
            raise HTTPException(status_code=500, detail="thread vanished")
        return _thread_summary(thread, {str(thread["project_id"]): str(thread["project_name"])})

    @api.post("/threads/{thread_id}/append", response_model=AppendResponse)
    def append_to_thread(thread_id: str, payload: AppendRequest) -> AppendResponse:
        thread = thread_service.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        status = str(thread["status"])
        if status == "WAITING_APPROVAL":
            raise HTTPException(status_code=409, detail="请先处理该任务的审批")
        thread_service.append_message(thread_id, role="user", content=payload.text)
        if run_manager.steer(thread_id, payload.text, persisted=True):
            return AppendResponse(thread_id=thread_id, state="steered", status=status)
        if status == "SUSPENDED":
            thread_service.transition(thread_id, "resume", actor="user")
        elif status == "COMPLETED":
            thread_service.transition(thread_id, "iterate", actor="user")
        if status in {"SUSPENDED", "COMPLETED", "PENDING"}:
            try:
                run_manager.start(thread_id, RunRequest(mode="agent"))
            except (ConflictError, LofriError) as exc:
                return AppendResponse(
                    thread_id=thread_id, state=f"queued: {exc}", status=status
                )
            return AppendResponse(thread_id=thread_id, state="started", status=status)
        return AppendResponse(thread_id=thread_id, state="appended", status=status)

    @api.post("/simple/command", response_model=SimpleCommandResponse)
    def simple_command(payload: SimpleCommandRequest) -> SimpleCommandResponse:
        text = payload.text.strip()
        items = [
            (item.name, item.path, item.content_base64)
            for item in payload.attachments
        ]
        try:
            prepared = attachment_store.prepare(items)
        except attachment_store.AttachmentError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        wants_answer = (
            payload.mode == "ask"
            or (payload.mode == "auto" and _looks_like_question(text))
        ) and not prepared
        if wants_answer:
            try:
                client = llm_factory(resolved_settings)
            except LofriError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            try:
                response = client.chat(
                    [
                        {
                            "role": "system",
                            "content": "You are Lofri (spelled L-o-f-r-i), a general-purpose "
                            "agent built on the SuperAgent concept, not a coding assistant. "
                            "If asked who you are, answer in the user's language with: "
                            "我是 Lofri，基于 SuperAgent 理念构建的通用智能体助手。"
                            " Answer briefly. Do not create or claim to create tasks.",
                        },
                        {"role": "user", "content": text},
                    ],
                    [],
                )
            except LLMError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            return SimpleCommandResponse(
                kind="answer", answer=response.message.get("content") or ""
            )
        name = (payload.project or "").strip() or "默认"
        if thread_service.get_project_by_name(name) is None:
            thread_service.ensure_project(name, resolved_settings.workspaces_dir / name)
        first_line = next(
            (line.strip() for line in text.splitlines() if line.strip()), text
        )
        title = first_line[:80] or "新任务"
        thread_id = thread_service.create_thread(
            project_name=name,
            title=title,
            goal=text,
            priority=1,
            isolate_workspace=True,
        )
        saved: list[str] = []
        if prepared:
            created = thread_service.get_thread(thread_id)
            workspace = Path(str(created["workspace_dir"])) if created else None
            try:
                if workspace is None:
                    raise attachment_store.AttachmentError("thread workspace missing")
                saved = attachment_store.write(workspace, prepared)
            except (attachment_store.AttachmentError, OSError) as exc:
                thread_service.transition(thread_id, "cancel", actor="user")
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            thread_service.append_message(
                thread_id,
                role="user",
                content="用户附带了以下文件（工作区相对路径）：\n"
                + "\n".join(f"- {path}" for path in saved),
            )
        run_state: str | None = None
        run_error: str | None = None
        try:
            record = run_manager.start(thread_id, RunRequest(mode="agent"))
            run_state = record.state
        except ConflictError:
            # The scheduler may claim the fresh PENDING thread a moment before
            # this call. That is a successful start, not a failure.
            current = thread_service.get_thread(thread_id)
            if current is not None and str(current["status"]) in {
                "RUNNING",
                "WAITING_APPROVAL",
            }:
                run_state = "running"
            else:
                run_error = "thread is already running in the web server"
        except LofriError as exc:
            run_error = str(exc)
        return SimpleCommandResponse(
            kind="task",
            thread_id=thread_id,
            title=title,
            project=name,
            run_state=run_state,
            run_error=run_error,
            attachments=saved or None,
        )

    @api.get("/threads", response_model=list[ThreadSummary])
    def list_threads(
        status: str | None = Query(default=None),
        project: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[ThreadSummary]:
        project_id = None
        if project:
            project_row = thread_service.get_project_by_name(project)
            if project_row is None:
                raise HTTPException(status_code=404, detail=f"project not found: {project}")
            project_id = str(project_row["id"])
        rows = thread_service.list_threads(status=status, project_id=project_id, limit=limit)
        names = _project_names(thread_service)
        return [_thread_summary(row, names) for row in rows]

    @api.get("/threads/{thread_id}")
    def get_thread(thread_id: str) -> dict[str, Any]:
        thread = thread_service.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        steps = [_step_out(row) for row in thread_service.list_steps(thread_id)]
        artifacts = [
            ArtifactOut(
                id=str(row["id"]),
                name=str(row["name"]),
                rel_path=row["rel_path"],
                size_bytes=row["size_bytes"],
                created_at=str(row["created_at"]),
            )
            for row in thread_service.list_artifacts(thread_id)
        ]
        messages = [
            MessageOut(
                role=str(message["role"]),
                content=message.get("content"),
                tool_calls=message.get("tool_calls"),
                tool_call_id=message.get("tool_call_id"),
            )
            for message in thread_service.list_messages(thread_id)
        ]
        record = run_manager.get(thread_id)
        approvals = thread_service.list_approvals(thread_id=thread_id)
        if str(thread["status"]) != "WAITING_APPROVAL":
            # Legacy rows written before withdrawal existed must not surface as decidable.
            approvals = [row for row in approvals if row["status"] != "pending"]
        return {
            "id": str(thread["id"]),
            "project_name": str(thread["project_name"]),
            "title": str(thread["title"]),
            "status": str(thread["status"]),
            "attempt": int(thread["attempt"]),
            "priority": int(thread["priority"]),
            "used_tokens": int(thread["used_tokens"]),
            "used_usd": float(thread["used_usd"]),
            "summary": str(thread["summary"]),
            "error": thread["error"],
            "created_at": str(thread["created_at"]),
            "started_at": thread["started_at"],
            "ended_at": thread["ended_at"],
            "input": json.loads(thread["input_json"]) if thread["input_json"] else {},
            "steps": [step.model_dump() for step in steps],
            "artifacts": [artifact.model_dump() for artifact in artifacts],
            "messages": [message.model_dump() for message in messages],
            "approvals": [
                _approval_out(row, thread_service).model_dump() for row in approvals
            ],
            "run": {
                "state": record.state if record else "idle",
                "error": record.error if record else None,
                "provider": record.provider if record else None,
                "model": record.model if record else None,
            },
        }

    @api.get("/threads/{thread_id}/events", response_model=list[EventOut])
    def list_events(
        thread_id: str,
        after_seq: int = Query(default=0, ge=0),
        limit: int = Query(default=200, ge=1, le=2000),
    ) -> list[EventOut]:
        if thread_service.get_thread(thread_id) is None:
            raise HTTPException(status_code=404, detail="thread not found")
        return [
            _event_out(event)
            for event in thread_service.list_events(thread_id, after_seq=after_seq, limit=limit)
        ]

    @api.get("/threads/{thread_id}/messages", response_model=list[MessageOut])
    def list_messages(thread_id: str) -> list[MessageOut]:
        if thread_service.get_thread(thread_id) is None:
            raise HTTPException(status_code=404, detail="thread not found")
        return [
            MessageOut(
                role=str(message["role"]),
                content=message.get("content"),
                tool_calls=message.get("tool_calls"),
                tool_call_id=message.get("tool_call_id"),
            )
            for message in thread_service.list_messages(thread_id)
        ]

    @api.get("/threads/{thread_id}/stream")
    async def stream_events(
        thread_id: str,
        request: Request,
        after_seq: int = Query(default=0, ge=0),
    ) -> EventSourceResponse:
        if await asyncio.to_thread(thread_service.get_thread, thread_id) is None:
            raise HTTPException(status_code=404, detail="thread not found")

        async def generator() -> Any:
            last = after_seq
            while True:
                if await request.is_disconnected():
                    return
                events = await asyncio.to_thread(
                    thread_service.list_events, thread_id, after_seq=last, limit=200
                )
                for event in events:
                    last = event.seq
                    yield {
                        "id": str(event.seq),
                        "data": json.dumps(_event_out(event).model_dump(), ensure_ascii=False),
                    }
                thread = await asyncio.to_thread(thread_service.get_thread, thread_id)
                if thread is None:
                    return
                if ThreadStatus(thread["status"]) in TERMINAL and not events:
                    yield {
                        "event": "done",
                        "data": json.dumps({"status": str(thread["status"])}, ensure_ascii=False),
                    }
                    return
                await asyncio.sleep(0.4)

        return EventSourceResponse(generator())

    @api.post("/threads/{thread_id}/run", response_model=RunStatusOut, status_code=202)
    def run_thread(thread_id: str, payload: RunRequest) -> RunStatusOut:
        try:
            record = run_manager.start(thread_id, payload)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except LofriError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return RunStatusOut(
            thread_id=record.thread_id,
            state=record.state,
            started_at=record.started_at,
            finished_at=record.finished_at,
            error=record.error,
            provider=record.provider,
            model=record.model,
        )

    @api.get("/threads/{thread_id}/run", response_model=RunStatusOut)
    def run_status(thread_id: str) -> RunStatusOut:
        record = run_manager.get(thread_id)
        if record is None:
            return RunStatusOut(thread_id=thread_id, state="idle")
        return RunStatusOut(
            thread_id=record.thread_id,
            state=record.state,
            started_at=record.started_at,
            finished_at=record.finished_at,
            error=record.error,
            provider=record.provider,
            model=record.model,
        )

    @api.post("/threads/{thread_id}/recover")
    def recover_thread(
        thread_id: str, force: bool = Query(default=True)
    ) -> dict[str, Any]:
        if thread_service.get_thread(thread_id) is None:
            raise HTTPException(status_code=404, detail="thread not found")
        record = run_manager.get(thread_id)
        if record is not None and record.state == "running":
            # Forcing a live run would race the supervisor; cancel it instead.
            raise HTTPException(
                status_code=409, detail="thread is running; cancel it instead"
            )
        recovered = thread_service.recover(force=force)
        return {"recovered": recovered}

    @api.post("/threads/{thread_id}/cancel")
    def cancel_thread(thread_id: str) -> dict[str, Any]:
        record = run_manager.get(thread_id)
        if record is not None and record.state == "running":
            if not run_manager.cancel(thread_id):
                raise HTTPException(
                    status_code=409, detail="thread is starting; retry cancel"
                )
            # An in-flight model call completes before the worker stops; the
            # caller polls the thread detail until it turns CANCELLED.
            return {"status": "CANCELLING"}
        try:
            status = thread_service.transition(thread_id, "cancel", actor="user")
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except LofriError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": status}

    # ----------------------------------------------------------------- iteration
    @api.get("/threads/{thread_id}/iteration")
    def get_iteration(thread_id: str) -> dict[str, Any]:
        try:
            return iteration_service.status(thread_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/threads/{thread_id}/iteration", status_code=201)
    def enable_iteration(
        thread_id: str,
        payload: Annotated[dict[str, Any], Body()] | None = None,
    ) -> dict[str, Any]:
        try:
            return iteration_service.enable(thread_id, **(payload or {}))
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except LofriError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.patch("/threads/{thread_id}/iteration")
    def update_iteration(
        thread_id: str, payload: Annotated[dict[str, Any], Body()]
    ) -> dict[str, Any]:
        state = payload.get("state")
        if state not in {"active", "paused", "stopped"}:
            raise HTTPException(status_code=400, detail="state must be active/paused/stopped")
        try:
            return iteration_service.set_state(
                thread_id, state=state, reason=str(payload.get("reason", ""))
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.get("/iterations")
    def list_iterations(limit: int = Query(default=100, ge=1)) -> list[dict[str, Any]]:
        return iteration_service.list_rules(limit=limit)

    @api.post("/iterations/tick")
    def tick_iterations() -> list[dict[str, Any]]:
        return iteration_service.tick()

    # ----------------------------------------------------------------- approvals
    @api.get("/approvals", response_model=list[ApprovalOut])
    def list_approvals(
        status: str | None = Query(default="pending"),
        thread_id: str | None = Query(default=None),
    ) -> list[ApprovalOut]:
        rows = thread_service.list_approvals(status=status, thread_id=thread_id)
        return [_approval_out(row, thread_service) for row in rows]

    @api.post("/approvals/{approval_id}/decide", response_model=DecideApprovalResponse)
    def decide_approval(
        approval_id: str, payload: DecideApprovalRequest
    ) -> DecideApprovalResponse:
        if payload.decision == "approve":
            approval = thread_service.get_approval(approval_id)
            if approval is not None:
                try:
                    request = json.loads(approval["request_json"] or "{}")
                except json.JSONDecodeError:
                    request = {}
                command = str((request.get("args") or {}).get("command") or "")
                risk_class = classify_command(command) if command else "unknown"
                if risk_class == "destructive" and not payload.ack_destructive:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            "destructive command requires explicit ack_destructive"
                        ),
                    )
        try:
            result = thread_service.decide_approval(
                approval_id,
                decision=payload.decision,
                reviewer=payload.reviewer,
                reason=payload.reason,
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        run_state = None
        run_error = None
        if payload.auto_run:
            try:
                record = run_manager.resume(str(result["thread_id"]))
                run_state = record.state
            except LofriError as exc:
                run_error = str(exc)
        return DecideApprovalResponse(
            approval_id=str(result["approval_id"]),
            thread_id=str(result["thread_id"]),
            decision=str(result["decision"]),
            thread_status=str(result["thread_status"]),
            tool=result.get("tool"),
            args=result.get("args") if isinstance(result.get("args"), dict) else None,
            run_state=run_state,
            run_error=run_error,
        )

    # ----------------------------------------------------------------------- llm
    @api.get("/llm", response_model=LlmInfoOut)
    def llm_info() -> LlmInfoOut:
        return _llm_info(resolved_settings)

    @api.get("/llm/providers", response_model=list[ProviderOut])
    def llm_providers() -> list[ProviderOut]:
        result = [
            ProviderOut(
                id=spec.id,
                label=spec.label,
                protocol=spec.protocol,
                base_url=spec.base_url,
                default_model=spec.default_model,
                api_key_envs=list(spec.api_key_envs),
                requires_api_key=spec.requires_api_key,
                model_count=len(spec.models),
            )
            for spec in (PROVIDERS[provider_id] for provider_id in provider_ids())
        ]
        result.append(
            ProviderOut(
                id="custom",
                label="Custom OpenAI-compatible",
                protocol="openai",
                base_url=None,
                default_model="custom-model",
                api_key_envs=["LOFRI_LLM_API_KEY"],
                requires_api_key=False,
                model_count=0,
            )
        )
        result.append(
            ProviderOut(
                id="scripted",
                label="Scripted (offline demo)",
                protocol="scripted",
                base_url=None,
                default_model="scripted-demo",
                api_key_envs=[],
                requires_api_key=False,
                model_count=0,
            )
        )
        return result

    @api.get("/llm/models", response_model=list[ModelOut])
    def llm_models(
        provider: str = Query(...),
        refresh: bool = Query(default=False),
    ) -> list[ModelOut]:
        try:
            spec = get_provider(provider)
        except LofriError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        ids = [model.id for model in spec.models]
        free_ids = {model.id for model in spec.models if model.free}
        non_tool_ids = {model.id for model in spec.models if not model.tools}
        source_ids = ids
        candidate = resolved_settings.model_copy(update={"llm_provider": provider})
        try:
            resolved = resolve_config(candidate)
            catalog, _source = discover_catalog(
                resolved, resolved_settings.home, refresh=refresh
            )
            source_ids = list(catalog.models)
            free_ids.update(catalog.free_models)
            non_tool_ids.update(catalog.non_tool_models)
        except LofriError as exc:
            if refresh:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        known = {model.id: model for model in spec.models}
        return [
            ModelOut(
                id=model_id,
                context_window=known[model_id].context_window if model_id in known else None,
                max_output=known[model_id].max_output if model_id in known else None,
                tools=model_id not in non_tool_ids
                and (known[model_id].tools if model_id in known else True),
                vision=known[model_id].vision if model_id in known else False,
                known=model_id in known,
                free=model_id in free_ids,
            )
            for model_id in source_ids
        ]

    @api.post("/llm/use", response_model=LlmInfoOut)
    def llm_use(payload: UseLlmRequest) -> LlmInfoOut:
        candidate = resolved_settings.model_copy(
            update={"llm_provider": payload.provider, "llm_model": payload.model}
        )
        try:
            resolved = resolve_config(candidate)
        except LofriError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        save_preference(
            resolved_settings.home,
            provider=resolved.provider,
            model=payload.model or resolved.model,
        )
        return _llm_info(resolved_settings)

    @api.post("/llm/test", response_model=TestLlmResponse)
    def llm_test() -> TestLlmResponse:
        try:
            client = build_llm(resolved_settings)
        except LofriError as exc:
            return TestLlmResponse(ok=False, error=str(exc))
        if client.name == "scripted":
            return TestLlmResponse(
                ok=True,
                provider="scripted",
                model=client.model,
                reply="ok (scripted provider: offline)",
            )
        try:
            response = client.chat(
                [{"role": "user", "content": "Reply with the single word: ok"}], []
            )
        except LLMError as exc:
            return TestLlmResponse(ok=False, error=str(exc))
        return TestLlmResponse(
            ok=True,
            provider=client.name,
            model=client.model,
            reply=response.message.get("content"),
            latency_ms=response.latency_ms,
            prompt_tokens=response.usage.prompt_tokens,
            completion_tokens=response.usage.completion_tokens,
        )

    app.include_router(api)

    index = dist / "index.html"
    if index.exists():

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa(full_path: str) -> Any:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="not found")
            candidate = (dist / full_path).resolve()
            if candidate != dist and dist not in candidate.parents:
                raise HTTPException(status_code=404, detail="not found")
            if candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(index)

    else:

        @app.get("/", include_in_schema=False)
        async def missing_ui() -> Any:
            return HTMLResponse(
                "<h1>Lofri API is running</h1>"
                "<p>UI is not built yet. Run "
                "<code>cd web &amp;&amp; pnpm install &amp;&amp; pnpm build</code> "
                "then restart <code>lofri web</code>.</p>"
                "<p>API docs: <a href='/api/docs'>/api/docs</a></p>"
            )

    return app
