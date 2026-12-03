"""HTTP schemas for the local web API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, SecretStr


class CreateProjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    path: str = Field(min_length=1)
    max_parallel: int = Field(default=2, ge=1, le=64)


class ProjectOut(BaseModel):
    id: str
    name: str
    workspace_dir: str
    max_parallel: int
    created_at: str
    thread_count: int = 0
    sandbox: str = "auto"
    trust_level: str = "dev"
    github_repo: str | None = None


class CreateThreadRequest(BaseModel):
    project: str
    title: str = Field(min_length=1, max_length=200)
    goal: str = ""
    priority: int = Field(default=1, ge=0, le=9)
    isolate_workspace: bool = True


class PreflightRequest(BaseModel):
    goal: str = Field(min_length=1)


class ThreadSummary(BaseModel):
    id: str
    project_id: str
    project_name: str | None = None
    title: str
    status: str
    attempt: int
    priority: int
    used_tokens: int
    used_usd: float = 0.0
    error: str | None = None
    created_at: str
    updated_at: str
    summary: str = ""


class StepOut(BaseModel):
    step_no: int
    attempt: int
    phase: str
    status: str
    started_at: str
    ended_at: str | None = None
    output: Any | None = None


class ArtifactOut(BaseModel):
    id: str
    name: str
    rel_path: str | None
    size_bytes: int | None
    created_at: str


class MessageOut(BaseModel):
    role: str
    content: str | None = None
    tool_calls: list[Any] | None = None
    tool_call_id: str | None = None


class EventOut(BaseModel):
    id: str
    seq: int
    type: str
    actor: str
    step_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class RunRequest(BaseModel):
    provider: str | None = None
    model: str | None = None
    mode: str = Field(default="agent", pattern="^(agent|fake)$")
    max_steps: int | None = Field(default=None, ge=1, le=64)
    crash_after: int | None = None


class RunStatusOut(BaseModel):
    thread_id: str
    state: str
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None
    provider: str | None = None
    model: str | None = None


class LlmInfoOut(BaseModel):
    configured: bool
    provider: str | None = None
    label: str | None = None
    protocol: str | None = None
    model: str | None = None
    base_url: str | None = None
    masked_key: str | None = None
    key_source: str | None = None
    source: str | None = None
    error: str | None = None


class ProviderOut(BaseModel):
    id: str
    label: str
    protocol: str
    base_url: str | None
    default_model: str
    api_key_envs: list[str]
    requires_api_key: bool
    model_count: int


class ModelOut(BaseModel):
    id: str
    context_window: int | None = None
    max_output: int | None = None
    tools: bool = True
    vision: bool = False
    known: bool = True
    free: bool = False


class UseLlmRequest(BaseModel):
    provider: str
    model: str | None = None


class TestLlmResponse(BaseModel):
    ok: bool
    provider: str | None = None
    model: str | None = None
    reply: str | None = None
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: str | None = None


class ApprovalOut(BaseModel):
    id: str
    thread_id: str
    thread_title: str | None = None
    tool_call_id: str | None = None
    kind: str
    request: dict[str, Any] = Field(default_factory=dict)
    risk_class: str = "unknown"
    status: str
    created_at: str
    decided_by: str | None = None
    decided_at: str | None = None
    reason: str | None = None


class DecideApprovalRequest(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    reason: str | None = None
    reviewer: str = "web"
    auto_run: bool = True
    ack_destructive: bool = False


class DecideApprovalResponse(BaseModel):
    approval_id: str
    thread_id: str
    decision: str
    thread_status: str
    tool: str | None = None
    args: dict[str, Any] | None = None
    run_state: str | None = None
    run_error: str | None = None


class ReviewRequest(BaseModel):
    project: str
    base: str = "main"
    head: str = "HEAD"
    focus: str = ""
    priority: int = Field(default=1, ge=0, le=9)
    auto_run: bool = True


class ReviewResponse(BaseModel):
    thread_id: str
    project: str
    base: str
    head: str
    run_state: str | None = None
    run_error: str | None = None


class ArtifactTextOut(BaseModel):
    id: str
    name: str
    content: str
    truncated: bool = False


class GitHubReviewRequest(BaseModel):
    thread_id: str
    repo: str
    pr: int = Field(ge=1)
    inline: bool = False
    dry_run: bool = True


class GitHubReviewResponse(BaseModel):
    ok: bool
    dry_run: bool
    url: str
    event: str | None = None
    fallback_event: str | None = None
    review_id: int | None = None
    state: str | None = None
    payload: dict[str, Any] | None = None


class SuperagentRetryRequest(BaseModel):
    project: str | None = None
    actor: str = "person"


class SuperagentRestartRequest(BaseModel):
    project: str | None = None
    recovery_note: str = (
        "Host restarted; verify the workspace before repeating work."
    )


class SuperagentReportRequest(BaseModel):
    kind: str = Field(pattern="^(progress|waiting|ready|blocked|failed|dropped)$")
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    question: str | None = None


class SuperagentAnswerRequest(BaseModel):
    answer: str = Field(min_length=1)
    actor: str = "person"


class SuperagentSourceRequest(BaseModel):
    kind: str = Field(default="github", pattern="^(github|feishu|manual)$")
    name: str = Field(min_length=1, max_length=120)
    config: dict[str, Any] = Field(default_factory=dict)
    allowed: list[str] = Field(default_factory=list)
    bots: list[str] = Field(default_factory=list)
    admission: dict[str, Any] = Field(default_factory=dict)


class SuperagentPolicyRequest(BaseModel):
    mode: str = Field(pattern="^(off|observe|auto)$")
    rules: list[dict[str, Any]] = Field(default_factory=list)


class SuperagentCandidateRequest(BaseModel):
    trigger_id: str = Field(min_length=1)
    strength: str | None = Field(default=None, pattern="^(explicit|inferred)$")
    policy_version: int | None = None
    priority: int = Field(default=0, ge=0, le=100)


class SuperagentRouteItem(BaseModel):
    candidate_id: str = Field(min_length=1)
    kind: str = Field(pattern="^(accept|attach|stop|ignore)$")
    ticket_id: str | None = None
    reason: str = ""
    note: str | None = None


class SuperagentRouteRequest(BaseModel):
    decisions: list[SuperagentRouteItem] = Field(min_length=1, max_length=20)


class SuperagentGoalRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=8000)
    source_id: str = Field(min_length=1)
    actor: str = Field(min_length=1, max_length=100)
    project: str = Field(min_length=1, max_length=100)
    max_iterations: int = Field(default=3, ge=1, le=20)
    max_items: int = Field(default=3, ge=1, le=10)
    auto_plan: bool = True


class SuperagentGoalItemConfirmRequest(BaseModel):
    evidence: str = Field(min_length=1, max_length=2000)
    actor: str = Field(min_length=1, max_length=100, default="person")


class HealthOut(BaseModel):
    status: str
    version: str
    db: str
    schema_version: int
    ui_available: bool
    llm: LlmInfoOut


class AttachmentIn(BaseModel):
    name: str = Field(default="", max_length=255)
    path: str = Field(default="", max_length=500)
    content_base64: str = Field(min_length=1)


class SimpleCommandRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    project: str | None = None
    mode: str = Field(default="auto", pattern="^(auto|task|ask)$")
    attachments: list[AttachmentIn] = Field(default_factory=list)


class SimpleCommandResponse(BaseModel):
    kind: str
    thread_id: str | None = None
    title: str | None = None
    project: str | None = None
    answer: str | None = None
    run_state: str | None = None
    attachments: list[str] | None = None
    run_error: str | None = None


class FeishuChannelTestRequest(BaseModel):
    executable: str | None = Field(default=None, max_length=500)


class FeishuCliConfigRequest(BaseModel):
    executable: str | None = Field(default=None, max_length=500)
    profile: str | None = Field(default=None, max_length=100)


class FeishuLoginPollRequest(BaseModel):
    job_id: str = Field(min_length=8, max_length=64)


class FeishuBindRequest(FeishuCliConfigRequest):
    app_id: str = Field(min_length=1, max_length=120)
    app_secret: SecretStr = Field(min_length=8, max_length=200)
    name: str = Field(min_length=1, max_length=100)


class AppendRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


class AppendResponse(BaseModel):
    thread_id: str
    state: str
    status: str
