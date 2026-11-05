-- Lofri 0001: initial schema (S0/M1 subset, aligned with docs/research/mvp-engineering.md §3.2)

CREATE TABLE projects (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  slug TEXT NOT NULL UNIQUE,
  workspace_dir TEXT NOT NULL,
  policy_json TEXT NOT NULL DEFAULT '{}',
  max_parallel INTEGER NOT NULL DEFAULT 2,
  default_model_config_id TEXT,
  created_at TEXT NOT NULL,
  archived_at TEXT
);

CREATE TABLE model_configs (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL DEFAULT 'openai_compat',
  base_url TEXT NOT NULL,
  api_key_env TEXT,
  model TEXT NOT NULL,
  context_window INTEGER NOT NULL DEFAULT 32768,
  max_output_tokens INTEGER NOT NULL DEFAULT 4096,
  caps_json TEXT NOT NULL DEFAULT '{}',
  price_in_per_1k REAL NOT NULL DEFAULT 0,
  price_out_per_1k REAL NOT NULL DEFAULT 0,
  priority INTEGER NOT NULL DEFAULT 100,
  enabled INTEGER NOT NULL DEFAULT 1,
  last_probe_at TEXT,
  last_probe_ok INTEGER,
  created_at TEXT NOT NULL
);

CREATE TABLE threads (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id),
  title TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN (
    'PENDING','RUNNING','WAITING_APPROVAL','WAITING_INPUT',
    'SUSPENDED','COMPLETED','FAILED','CANCELLED'
  )),
  priority INTEGER NOT NULL DEFAULT 1,
  model_config_id TEXT REFERENCES model_configs(id),
  input_json TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  last_seq INTEGER NOT NULL DEFAULT 0,
  last_step_no INTEGER NOT NULL DEFAULT 0,
  budget_tokens INTEGER NOT NULL DEFAULT 200000,
  used_tokens INTEGER NOT NULL DEFAULT 0,
  budget_usd REAL NOT NULL DEFAULT 0,
  used_usd REAL NOT NULL DEFAULT 0,
  max_wall_seconds INTEGER NOT NULL DEFAULT 1800,
  attempt INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  idempotency_key TEXT UNIQUE,
  created_at TEXT NOT NULL,
  started_at TEXT,
  ended_at TEXT,
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_threads_queue ON threads(status, priority DESC, created_at);
CREATE INDEX idx_threads_project ON threads(project_id, created_at DESC);

CREATE TABLE messages (
  id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
  seq_no INTEGER NOT NULL,
  role TEXT NOT NULL,
  content TEXT,
  tool_calls_json TEXT,
  tool_call_id TEXT,
  taint INTEGER NOT NULL DEFAULT 0,
  tokens INTEGER NOT NULL DEFAULT 0,
  compacted INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  UNIQUE(thread_id, seq_no)
);
CREATE INDEX idx_messages_ctx ON messages(thread_id, compacted, seq_no);

CREATE TABLE steps (
  id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
  step_no INTEGER NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 1,
  phase TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('running','succeeded','failed','interrupted','skipped')),
  idempotency_key TEXT NOT NULL UNIQUE,
  input_digest TEXT,
  output_json TEXT,
  started_at TEXT NOT NULL,
  ended_at TEXT,
  UNIQUE(thread_id, step_no, attempt)
);

CREATE TABLE events (
  id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL,
  type TEXT NOT NULL,
  actor TEXT NOT NULL,
  step_id TEXT,
  payload_json TEXT NOT NULL DEFAULT '{}',
  schema_v INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  UNIQUE(thread_id, seq)
);
CREATE INDEX idx_events_type ON events(type, created_at);
CREATE INDEX idx_events_thread ON events(thread_id, seq);

CREATE TABLE tool_calls (
  id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
  step_id TEXT REFERENCES steps(id),
  tool_name TEXT NOT NULL,
  args_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL,
  risk TEXT NOT NULL DEFAULT 'read',
  approval_id TEXT,
  result_json TEXT,
  error TEXT,
  dedupe_key TEXT NOT NULL DEFAULT '',
  started_at TEXT,
  ended_at TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_tool_calls_thread ON tool_calls(thread_id, created_at);
CREATE INDEX idx_tool_calls_open ON tool_calls(status) WHERE status IN ('proposed','awaiting_approval','running');
CREATE INDEX idx_tool_calls_dedupe ON tool_calls(dedupe_key, status);

CREATE TABLE approvals (
  id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
  tool_call_id TEXT,
  kind TEXT NOT NULL DEFAULT 'tool',
  request_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL CHECK (status IN ('pending','approved','rejected','expired')),
  decided_by TEXT,
  decided_at TEXT,
  reason TEXT,
  remember TEXT,
  expires_at TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_approvals_pending ON approvals(created_at) WHERE status='pending';

CREATE TABLE artifacts (
  id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
  step_id TEXT,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  rel_path TEXT,
  sha256 TEXT,
  size_bytes INTEGER,
  mime TEXT,
  inline_json TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE usage_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  thread_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  model_config_id TEXT,
  step_id TEXT,
  purpose TEXT NOT NULL,
  prompt_tokens INTEGER NOT NULL DEFAULT 0,
  completion_tokens INTEGER NOT NULL DEFAULT 0,
  cached_tokens INTEGER NOT NULL DEFAULT 0,
  usd REAL NOT NULL DEFAULT 0,
  estimated INTEGER NOT NULL DEFAULT 0,
  latency_ms INTEGER,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_usage_day ON usage_ledger(project_id, created_at);

CREATE TABLE leases (
  resource TEXT PRIMARY KEY,
  owner_epoch TEXT NOT NULL,
  owner_pid INTEGER,
  run_id TEXT,
  acquired_at TEXT NOT NULL,
  heartbeat_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE INDEX idx_leases_expiry ON leases(expires_at);

CREATE TABLE tools (
  id TEXT PRIMARY KEY,
  project_id TEXT,
  name TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'builtin',
  mcp_server_json TEXT,
  schema_json TEXT NOT NULL DEFAULT '{}',
  capabilities_json TEXT NOT NULL DEFAULT '[]',
  risk TEXT NOT NULL DEFAULT 'read',
  timeout_s INTEGER NOT NULL DEFAULT 60,
  idempotency TEXT NOT NULL DEFAULT 'retry_safe',
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  UNIQUE(project_id, name)
);
CREATE INDEX idx_tools_enabled ON tools(enabled, source);
