-- Router / Main Session core (P7.1): persistent main session, candidate queue,
-- route decisions, durable effects and ticket inputs.

CREATE TABLE sa_main_sessions (
  id TEXT PRIMARY KEY,
  status TEXT NOT NULL DEFAULT 'idle',
  created_at TEXT NOT NULL,
  last_active_at TEXT NOT NULL,
  metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE sa_main_messages (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sa_main_sessions(id) ON DELETE CASCADE,
  role TEXT NOT NULL,
  content TEXT,
  payload_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE INDEX sa_main_messages_session_idx ON sa_main_messages(session_id, created_at);

CREATE TABLE sa_candidates (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sa_main_sessions(id) ON DELETE CASCADE,
  trigger_id TEXT NOT NULL REFERENCES sa_triggers(id) ON DELETE CASCADE,
  thread_id TEXT NOT NULL REFERENCES sa_threads(id) ON DELETE CASCADE,
  eval_id TEXT REFERENCES sa_evals(id) ON DELETE SET NULL,
  strength TEXT,
  basis_json TEXT NOT NULL DEFAULT '{}',
  state TEXT NOT NULL DEFAULT 'queued'
    CHECK (state IN ('queued', 'delivered', 'decided', 'expired')),
  policy_version INTEGER,
  created_at TEXT NOT NULL,
  delivered_at TEXT,
  deadline TEXT,
  decided_at TEXT,
  UNIQUE (trigger_id)
);

CREATE INDEX sa_candidates_state_idx ON sa_candidates(state, created_at);

CREATE TABLE sa_route_decisions (
  id TEXT PRIMARY KEY,
  candidate_id TEXT NOT NULL REFERENCES sa_candidates(id) ON DELETE CASCADE,
  trigger_id TEXT NOT NULL REFERENCES sa_triggers(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('accept', 'attach', 'stop', 'ignore')),
  ticket_id TEXT REFERENCES sa_tickets(id) ON DELETE SET NULL,
  reason TEXT NOT NULL DEFAULT '',
  note TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX sa_route_decisions_candidate_idx ON sa_route_decisions(candidate_id);

CREATE TABLE sa_effects (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  key TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  state TEXT NOT NULL DEFAULT 'pending'
    CHECK (state IN ('pending', 'running', 'done', 'failed')),
  attempts INTEGER NOT NULL DEFAULT 0,
  due_at TEXT NOT NULL,
  last_error TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (kind, key)
);

CREATE INDEX sa_effects_due_idx ON sa_effects(state, due_at);

CREATE TABLE sa_inputs (
  id TEXT PRIMARY KEY,
  ticket_id TEXT NOT NULL REFERENCES sa_tickets(id) ON DELETE CASCADE,
  assignment_id TEXT REFERENCES sa_assignments(id) ON DELETE SET NULL,
  trigger_id TEXT REFERENCES sa_triggers(id) ON DELETE SET NULL,
  kind TEXT NOT NULL DEFAULT 'trigger',
  payload_json TEXT NOT NULL DEFAULT '{}',
  delivered_at TEXT,
  read_at TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX sa_inputs_ticket_idx ON sa_inputs(ticket_id, created_at);
