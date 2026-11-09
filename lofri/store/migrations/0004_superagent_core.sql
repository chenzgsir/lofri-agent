-- Superagent core domain (P1): Source -> Trigger -> Thread -> Eval -> Ticket -> Assignment.
-- All tables are prefixed sa_ to stay separate from the existing executor thread schema.

CREATE TABLE sa_sources (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  name TEXT NOT NULL UNIQUE,
  config_json TEXT NOT NULL DEFAULT '{}',
  read_position TEXT,
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE sa_threads (
  id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES sa_sources(id) ON DELETE CASCADE,
  external_key TEXT NOT NULL,
  title TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (source_id, external_key)
);

CREATE TABLE sa_triggers (
  id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES sa_sources(id) ON DELETE CASCADE,
  thread_id TEXT NOT NULL REFERENCES sa_threads(id) ON DELETE CASCADE,
  external_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  actor TEXT,
  payload_json TEXT NOT NULL DEFAULT '{}',
  dedupe_key TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL
);

CREATE INDEX sa_triggers_thread_idx ON sa_triggers(thread_id, created_at);

CREATE TABLE sa_thread_triggers (
  thread_id TEXT NOT NULL REFERENCES sa_threads(id) ON DELETE CASCADE,
  trigger_id TEXT NOT NULL REFERENCES sa_triggers(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  PRIMARY KEY (thread_id, trigger_id)
);

CREATE TABLE sa_policies (
  version INTEGER PRIMARY KEY AUTOINCREMENT,
  mode TEXT NOT NULL CHECK (mode IN ('off', 'observe', 'auto')),
  rules_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL
);

CREATE TABLE sa_source_policies (
  source_id TEXT NOT NULL REFERENCES sa_sources(id) ON DELETE CASCADE,
  policy_version INTEGER NOT NULL REFERENCES sa_policies(version),
  allowed_json TEXT NOT NULL DEFAULT '[]',
  bots_json TEXT NOT NULL DEFAULT '[]',
  admission_json TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY (source_id, policy_version)
);

CREATE TABLE sa_evals (
  id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL REFERENCES sa_threads(id) ON DELETE CASCADE,
  policy_version INTEGER NOT NULL REFERENCES sa_policies(version),
  state TEXT NOT NULL,
  decision TEXT,
  strength TEXT,
  reason TEXT NOT NULL DEFAULT '',
  matched_rules_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  ended_at TEXT
);

CREATE TABLE sa_decisions (
  id TEXT PRIMARY KEY,
  trigger_id TEXT NOT NULL REFERENCES sa_triggers(id) ON DELETE CASCADE,
  eval_id TEXT NOT NULL REFERENCES sa_evals(id) ON DELETE CASCADE,
  decision TEXT NOT NULL,
  strength TEXT,
  reason TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

CREATE TABLE sa_mandates (
  id TEXT PRIMARY KEY,
  policy_version INTEGER NOT NULL REFERENCES sa_policies(version),
  scope_json TEXT NOT NULL DEFAULT '{}',
  strength TEXT NOT NULL CHECK (strength IN ('explicit', 'inferred')),
  rules_json TEXT NOT NULL DEFAULT '[]',
  sender_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE TABLE sa_tickets (
  id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES sa_sources(id) ON DELETE CASCADE,
  mandate_id TEXT NOT NULL REFERENCES sa_mandates(id),
  origin_trigger_id TEXT REFERENCES sa_triggers(id),
  origin_eval_id TEXT REFERENCES sa_evals(id),
  title TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('open', 'ended')),
  stage TEXT NOT NULL DEFAULT 'working/queued',
  outcome TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  ended_at TEXT
);

CREATE INDEX sa_tickets_state_idx ON sa_tickets(state, updated_at);

CREATE UNIQUE INDEX sa_decisions_accept_once
  ON sa_decisions(trigger_id) WHERE decision = 'accept';

CREATE TABLE sa_subscriptions (
  ticket_id TEXT NOT NULL REFERENCES sa_tickets(id) ON DELETE CASCADE,
  thread_id TEXT NOT NULL REFERENCES sa_threads(id) ON DELETE CASCADE,
  context_only INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  PRIMARY KEY (ticket_id, thread_id)
);

CREATE TABLE sa_assignments (
  id TEXT PRIMARY KEY,
  ticket_id TEXT NOT NULL REFERENCES sa_tickets(id) ON DELETE CASCADE,
  executor_thread_id TEXT REFERENCES threads(id) ON DELETE SET NULL,
  state TEXT NOT NULL CHECK (state IN ('pending', 'running', 'ended')),
  created_at TEXT NOT NULL,
  started_at TEXT,
  ended_at TEXT
);

CREATE INDEX sa_assignments_ticket_idx ON sa_assignments(ticket_id, created_at);

CREATE TABLE sa_reports (
  id TEXT PRIMARY KEY,
  assignment_id TEXT NOT NULL REFERENCES sa_assignments(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('progress', 'waiting', 'ready', 'blocked', 'failed', 'dropped')),
  summary TEXT NOT NULL DEFAULT '',
  payload_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE TABLE sa_attentions (
  id TEXT PRIMARY KEY,
  ticket_id TEXT NOT NULL REFERENCES sa_tickets(id) ON DELETE CASCADE,
  question TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered', 'cancelled')),
  created_at TEXT NOT NULL,
  answered_at TEXT,
  answered_by TEXT
);

CREATE TABLE sa_channels (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  config_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE TABLE sa_outbound_messages (
  id TEXT PRIMARY KEY,
  ticket_id TEXT NOT NULL REFERENCES sa_tickets(id) ON DELETE CASCADE,
  channel_id TEXT REFERENCES sa_channels(id) ON DELETE SET NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  sent_at TEXT
);

CREATE TABLE sa_events (
  id TEXT PRIMARY KEY,
  ticket_id TEXT REFERENCES sa_tickets(id) ON DELETE CASCADE,
  thread_id TEXT REFERENCES sa_threads(id) ON DELETE CASCADE,
  type TEXT NOT NULL,
  actor TEXT NOT NULL DEFAULT 'system',
  payload_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE INDEX sa_events_ticket_idx ON sa_events(ticket_id, created_at);
