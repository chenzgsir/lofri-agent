export interface LlmInfo {
  configured: boolean;
  provider?: string | null;
  label?: string | null;
  protocol?: string | null;
  model?: string | null;
  base_url?: string | null;
  masked_key?: string | null;
  key_source?: string | null;
  source?: string | null;
  error?: string | null;
}

export interface Approval {
  id: string;
  thread_id: string;
  thread_title?: string | null;
  tool_call_id?: string | null;
  kind: string;
  request: {
    tool?: string;
    args?: Record<string, unknown>;
    risk?: string;
    reason?: string;
  };
  risk_class?: string;
  status: string;
  created_at: string;
  decided_by?: string | null;
  decided_at?: string | null;
  reason?: string | null;
}

export interface DecideApprovalResult {
  approval_id: string;
  thread_id: string;
  decision: string;
  thread_status: string;
  tool?: string | null;
  args?: Record<string, unknown> | null;
  run_state?: string | null;
  run_error?: string | null;
}

export interface ReviewResult {
  thread_id: string;
  project: string;
  base: string;
  head: string;
  run_state?: string | null;
  run_error?: string | null;
}

export interface ArtifactText {
  id: string;
  name: string;
  content: string;
  truncated: boolean;
}

export interface ReviewComment {
  file: string;
  line?: number;
  severity: "blocker" | "major" | "minor";
  message: string;
  suggestion?: string;
}

export interface ReviewArtifact {
  version: number;
  verdict: "approve" | "request_changes" | "comment";
  summary: string;
  comments: ReviewComment[];
  test_suggestions: string[];
}

export interface GitHubReviewResult {
  ok: boolean;
  dry_run: boolean;
  url: string;
  event?: string | null;
  review_id?: number | null;
  state?: string | null;
  payload?: Record<string, unknown> | null;
}

export interface Health {
  status: string;
  version: string;
  db: string;
  schema_version: number;
  ui_available: boolean;
  llm: LlmInfo;
}

export interface Project {
  id: string;
  name: string;
  workspace_dir: string;
  max_parallel: number;
  created_at: string;
  thread_count: number;
  sandbox: string;
  trust_level: string;
  github_repo?: string | null;
}

export interface ThreadSummary {
  id: string;
  project_id: string;
  project_name?: string | null;
  title: string;
  status: string;
  attempt: number;
  priority: number;
  used_tokens: number;
  used_usd?: number;
  error?: string | null;
  created_at: string;
  updated_at: string;
  summary: string;
}

export interface Step {
  step_no: number;
  attempt: number;
  phase: string;
  status: string;
  started_at: string;
  ended_at?: string | null;
  output?: unknown;
}

export interface Artifact {
  id: string;
  name: string;
  rel_path?: string | null;
  size_bytes?: number | null;
  created_at: string;
}

export interface Message {
  role: string;
  content?: string | null;
  tool_calls?: unknown[] | null;
  tool_call_id?: string | null;
}

export interface EventItem {
  id: string;
  seq: number;
  type: string;
  actor: string;
  step_id?: string | null;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface RunInfo {
  state: string;
  error?: string | null;
  provider?: string | null;
  model?: string | null;
}

export interface ThreadDetail {
  id: string;
  project_name: string;
  title: string;
  status: string;
  attempt: number;
  priority: number;
  used_tokens: number;
  used_usd: number;
  summary: string;
  error?: string | null;
  created_at: string;
  started_at?: string | null;
  ended_at?: string | null;
  input: Record<string, unknown>;
  steps: Step[];
  artifacts: Artifact[];
  messages: Message[];
  approvals: Approval[];
  run: RunInfo;
}

export interface Provider {
  id: string;
  label: string;
  protocol: string;
  base_url?: string | null;
  default_model: string;
  api_key_envs: string[];
  requires_api_key: boolean;
  model_count: number;
}

export interface ModelInfo {
  id: string;
  context_window?: number | null;
  max_output?: number | null;
  tools: boolean;
  vision: boolean;
  known: boolean;
  free?: boolean;
}

export interface RunResult {
  thread_id: string;
  state: string;
  started_at?: string | null;
  finished_at?: string | null;
  error?: string | null;
  provider?: string | null;
  model?: string | null;
}

export interface TestLlmResult {
  ok: boolean;
  provider?: string | null;
  model?: string | null;
  reply?: string | null;
  latency_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  error?: string | null;
}

export interface SimpleAttachment {
  name: string;
  path: string;
  content_base64: string;
}

export interface SimpleCommandResult {
  kind: "task" | "answer";
  thread_id?: string | null;
  title?: string | null;
  project?: string | null;
  answer?: string | null;
  run_state?: string | null;
  run_error?: string | null;
  attachments?: string[] | null;
}

export interface ProjectStats {
  threads: number;
  rounds: number;
  completed: number;
  failed: number;
  cancelled: number;
  active: number;
  tokens: number;
  usd: number;
  progress: number;
}

export interface ProjectFileNode {
  name: string;
  dir: boolean;
  size: number | null;
  children?: ProjectFileNode[];
}

export interface ProjectDetailResult {
  project: Project;
  stats: ProjectStats;
  files: ProjectFileNode[];
  truncated: boolean;
  file_source: "project" | "thread";
  file_thread?: { id: string; title: string } | null;
}

export interface AppendResult {
  thread_id: string;
  state: string;
  status: string;
}

const ERROR_TEXT: Array<[RegExp, string]> = [
  [/^thread not found: (.+)$/, "任务不存在：$1"],
  [/^project not found: (.+)$/, "项目不存在：$1"],
  [/^project already exists: (.+)$/, "项目已存在：$1"],
  [/^thread is running; cancel it instead$/, "任务正在运行，请先取消再恢复"],
  [/^thread is starting; retry cancel$/, "任务正在启动，请稍后再取消"],
  [/^approval is already (.+)$/, "该审批已处理（$1）"],
];

function friendlyError(detail: string): string {
  for (const [pattern, replacement] of ERROR_TEXT) {
    if (pattern.test(detail)) return detail.replace(pattern, replacement);
  }
  return detail;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      detail = body.detail ?? JSON.stringify(body);
    } catch {
      /* keep status text */
    }
    throw new Error(friendlyError(detail));
  }
  return (await response.json()) as T;
}

export interface SuperagentSource {
  id: string;
  kind: string;
  name: string;
  config?: Record<string, unknown>;
  enabled?: number;
  read_position?: string | null;
  created_at: string;
  allowed?: string[];
  bots?: string[];
  admission?: Record<string, unknown>;
}

export interface FeishuChannelStatus {
  webhook_path: string;
  webhook_secret_configured: boolean;
  verification_token_configured: boolean;
  encrypted_events_supported: boolean;
  event_types: string[];
  lark_cli: string;
  lark_cli_found: boolean;
  source_count: number;
  chat_ids: string[];
  allowed_open_ids: string[];
}

export interface FeishuCliProbe {
  ok: boolean;
  executable?: string;
  version?: string;
  error?: string;
}

export interface FeishuCliConfig {
  executable?: string;
  profile?: string;
}

export interface FeishuLoginStart {
  job_id: string;
  verification_url: string;
  qr_data_url: string;
  expires_in: number;
}

export interface FeishuLoginStatus {
  state: "pending" | "authorized" | "error";
  error: string;
}

export interface FeishuChat {
  chat_id: string;
  name: string;
  chat_type: string;
  description: string;
}

export interface FeishuChatList {
  ok: boolean;
  chats: FeishuChat[];
  has_more: boolean;
}

export interface FeishuBindResult {
  ok: boolean;
  profile: string;
}

export interface SuperagentTicket {
  id: string;
  source_id: string;
  mandate_id: string;
  title: string;
  state: "open" | "ended" | string;
  stage: string;
  outcome?: string | null;
  created_at: string;
  updated_at: string;
  ended_at?: string | null;
}

export interface SuperagentThread {
  id: string;
  source_id: string;
  external_key: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface SuperagentTrigger {
  id: string;
  thread_id: string;
  external_id: string;
  kind: string;
  actor?: string | null;
  payload?: Record<string, unknown>;
  created_at: string;
}

export interface SuperagentEval {
  id: string;
  thread_id: string;
  policy_version: number;
  state: string;
  decision?: string | null;
  strength?: string | null;
  reason?: string | null;
  matched_rules?: string[];
  created_at: string;
}

export interface SuperagentAttention {
  id: string;
  ticket_id: string;
  question: string;
  status: string;
  created_at: string;
  answered_at?: string | null;
  answered_by?: string | null;
}

export interface SuperagentAssignment {
  id: string;
  ticket_id: string;
  executor_thread_id?: string | null;
  state: string;
  created_at: string;
  started_at?: string | null;
  ended_at?: string | null;
}

export interface SuperagentReport {
  id: string;
  assignment_id: string;
  kind: string;
  summary: string;
  created_at: string;
}

export interface SuperagentTicketDetail {
  ticket: SuperagentTicket;
  mandate?: Record<string, unknown> | null;
  subscriptions: Array<Record<string, unknown>>;
  assignments: SuperagentAssignment[];
  reports: SuperagentReport[];
  attentions: SuperagentAttention[];
  events: Array<Record<string, unknown>>;
}

export interface SuperagentThreadDetail {
  thread: SuperagentThread;
  triggers: SuperagentTrigger[];
  evals: SuperagentEval[];
  ticket?: SuperagentTicket | null;
}

export interface SuperagentPolicy {
  version: number;
  mode: string;
  rules?: Array<Record<string, unknown>>;
  created_at: string;
}

export interface SuperagentRouterMessage {
  id: string;
  session_id: string;
  role: string;
  content?: string | null;
  payload?: Record<string, unknown>;
  created_at: string;
}

export interface SuperagentRouterInfo {
  session: { id: string; status: string; created_at: string; last_active_at: string };
  messages: SuperagentRouterMessage[];
}

export interface SuperagentCandidate {
  id: string;
  session_id: string;
  trigger_id: string;
  thread_id: string;
  strength?: string | null;
  state: string;
  created_at: string;
  delivered_at?: string | null;
  decided_at?: string | null;
}

export interface SuperagentRouteDecision {
  id: string;
  candidate_id: string;
  trigger_id: string;
  kind: string;
  ticket_id?: string | null;
  reason: string;
  note?: string | null;
  created_at: string;
}

export const api = {
  health: () => request<Health>("/health"),
  simpleCommand: (payload: {
    text: string;
    project?: string;
    mode?: "auto" | "task" | "ask";
    attachments?: SimpleAttachment[];
  }) =>
    request<SimpleCommandResult>("/simple/command", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  appendToThread: (id: string, text: string) =>
    request<AppendResult>(`/threads/${id}/append`, {
      method: "POST",
      body: JSON.stringify({ text }),
    }),
  projects: () => request<Project[]>("/projects"),
  projectDetail: (name: string) =>
    request<ProjectDetailResult>(`/projects/${encodeURIComponent(name)}/detail`),
  createProject: (name: string, path: string) =>
    request<Project>("/projects", { method: "POST", body: JSON.stringify({ name, path }) }),
  threads: (params: { status?: string; project?: string; limit?: number } = {}) => {
    const query = new URLSearchParams();
    if (params.status) query.set("status", params.status);
    if (params.project) query.set("project", params.project);
    query.set("limit", String(params.limit ?? 100));
    return request<ThreadSummary[]>(`/threads?${query.toString()}`);
  },
  createThread: (project: string, title: string, goal: string) =>
    request<ThreadSummary>("/threads", {
      method: "POST",
      body: JSON.stringify({ project, title, goal }),
    }),
  superagentSources: () => request<SuperagentSource[]>("/superagent/sources"),
  feishuChannel: () => request<FeishuChannelStatus>("/superagent/channels/feishu"),
  testFeishuCli: (executable?: string) =>
    request<FeishuCliProbe>("/superagent/channels/feishu/test", {
      method: "POST",
      body: JSON.stringify(executable ? { executable } : {}),
    }),
  startFeishuLogin: (config?: FeishuCliConfig) =>
    request<FeishuLoginStart>("/superagent/channels/feishu/login/start", {
      method: "POST",
      body: JSON.stringify(config || {}),
    }),
  pollFeishuLogin: (job_id: string) =>
    request<FeishuLoginStatus>("/superagent/channels/feishu/login/poll", {
      method: "POST",
      body: JSON.stringify({ job_id }),
    }),
  feishuChats: (config?: FeishuCliConfig) =>
    request<FeishuChatList>("/superagent/channels/feishu/chats", {
      method: "POST",
      body: JSON.stringify(config || {}),
    }),
  bindFeishuCredentials: (payload: {
    app_id: string;
    app_secret: string;
    name: string;
    executable?: string;
  }) =>
    request<FeishuBindResult>("/superagent/channels/feishu/bind", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  createSuperagentSource: (payload: {
    kind: string;
    name: string;
    config: Record<string, unknown>;
    allowed: string[];
    bots: string[];
    admission: Record<string, unknown>;
  }) =>
    request<SuperagentSource>("/superagent/sources", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateSuperagentPolicy: (mode: string, rules: Array<Record<string, unknown>>) =>
    request<SuperagentPolicy>("/superagent/policy", {
      method: "PUT",
      body: JSON.stringify({ mode, rules }),
    }),
  superagentTickets: (state?: string) =>
    request<SuperagentTicket[]>(
      `/superagent/tickets${state ? `?state=${encodeURIComponent(state)}` : ""}`,
    ),
  superagentTicket: (id: string) =>
    request<SuperagentTicketDetail>(`/superagent/tickets/${id}`),
  superagentThreads: () => request<SuperagentThread[]>("/superagent/threads?limit=200"),
  superagentThread: (id: string) =>
    request<SuperagentThreadDetail>(`/superagent/threads/${id}`),
  superagentEvals: () => request<SuperagentEval[]>("/superagent/evals?limit=200"),
  superagentAttentions: (status = "open") =>
    request<SuperagentAttention[]>(`/superagent/attentions?status=${encodeURIComponent(status)}`),
  superagentPolicy: () => request<SuperagentPolicy>("/superagent/policy"),
  superagentRouter: () => request<SuperagentRouterInfo>("/superagent/router"),
  superagentCandidates: (state?: string) =>
    request<SuperagentCandidate[]>(
      `/superagent/candidates${state ? `?state=${encodeURIComponent(state)}` : ""}`,
    ),
  superagentRouteDecisions: () =>
    request<SuperagentRouteDecision[]>("/superagent/route-decisions"),
  superagentRunRouter: () =>
    request<{ results: Array<Record<string, unknown>> }>("/superagent/router/run", {
      method: "POST",
    }),
  superagentRunPasses: () =>
    request<{ results: Array<Record<string, unknown>> }>("/superagent/passes", {
      method: "POST",
    }),
  superagentRetry: (id: string, project?: string) =>
    request<SuperagentAssignment>(`/superagent/tickets/${id}/retry`, {
      method: "POST",
      body: JSON.stringify({ project: project || null, actor: "panel" }),
    }),
  superagentStop: (id: string) =>
    request<SuperagentTicket>(`/superagent/tickets/${id}/stop`, { method: "POST" }),
  superagentRunAssignment: (id: string) =>
    request<{ assignment_id: string; executor_thread_id: string; run_state: string }>(
      `/superagent/assignments/${id}/run`,
      { method: "POST" },
    ),
  superagentAnswer: (attentionId: string, answer: string) =>
    request<SuperagentAttention>(`/superagent/attentions/${attentionId}/answer`, {
      method: "POST",
      body: JSON.stringify({ answer, actor: "panel" }),
    }),
  review: (payload: { project: string; base: string; head: string; focus?: string }) =>
    request<ReviewResult>("/review", {
      method: "POST",
      body: JSON.stringify({ ...payload, auto_run: true }),
    }),
  thread: (id: string) => request<ThreadDetail>(`/threads/${id}`),
  events: (id: string, afterSeq = 0, limit = 500) =>
    request<EventItem[]>(`/threads/${id}/events?after_seq=${afterSeq}&limit=${limit}`),
  runThread: (id: string, payload: { mode?: string; max_steps?: number } = {}) =>
    request<RunResult>(`/threads/${id}/run`, {
      method: "POST",
      body: JSON.stringify({ mode: payload.mode ?? "agent", max_steps: payload.max_steps ?? 12 }),
    }),
  recover: (id: string) =>
    request<{ recovered: string[] }>(`/threads/${id}/recover?force=true`, { method: "POST" }),
  cancel: (id: string) => request<{ status: string }>(`/threads/${id}/cancel`, { method: "POST" }),
  approvals: (status = "pending", threadId?: string) => {
    const query = new URLSearchParams({ status });
    if (threadId) query.set("thread_id", threadId);
    return request<Approval[]>(`/approvals?${query.toString()}`);
  },
  decideApproval: (
    id: string,
    decision: "approve" | "reject",
    reason?: string,
    autoRun = true,
    ackDestructive = false,
  ) =>
    request<DecideApprovalResult>(`/approvals/${id}/decide`, {
      method: "POST",
      body: JSON.stringify({
        decision,
        reason,
        auto_run: autoRun,
        ack_destructive: ackDestructive,
      }),
    }),
  llm: () => request<LlmInfo>("/llm"),
  providers: () => request<Provider[]>("/llm/providers"),
  models: (provider: string, refresh = false) =>
    request<ModelInfo[]>(`/llm/models?provider=${encodeURIComponent(provider)}&refresh=${refresh}`),
  useLlm: (provider: string, model?: string) =>
    request<LlmInfo>("/llm/use", {
      method: "POST",
      body: JSON.stringify({ provider, model }),
    }),
  testLlm: () => request<TestLlmResult>("/llm/test", { method: "POST" }),
  artifactText: (id: string) => request<ArtifactText>(`/artifacts/${id}/text`),
  publishGithubReview: (payload: {
    thread_id: string;
    repo: string;
    pr: number;
    inline?: boolean;
    dry_run?: boolean;
  }) =>
    request<GitHubReviewResult>("/github/review", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};

export interface StreamHandlers {
  onEvent: (event: EventItem) => void;
  onDone: (status: string) => void;
  onError?: () => void;
}

export function openThreadStream(
  threadId: string,
  afterSeq: number,
  handlers: StreamHandlers,
): EventSource {
  const source = new EventSource(
    `/api/v1/threads/${threadId}/stream?after_seq=${afterSeq}`,
  );
  source.onmessage = (message) => {
    try {
      handlers.onEvent(JSON.parse(message.data) as EventItem);
    } catch {
      /* ignore malformed frame */
    }
  };
  source.addEventListener("done", (message: MessageEvent) => {
    try {
      handlers.onDone((JSON.parse(message.data) as { status: string }).status);
    } catch {
      handlers.onDone("");
    }
    source.close();
  });
  source.onerror = () => handlers.onError?.();
  return source;
}
