-- Goal planner: one persistent goal decomposes into bounded ticket iterations.
-- Router keeps admission; the planner only stores intent and observes results.
CREATE TABLE IF NOT EXISTS sa_goals (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    source_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    project TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'paused', 'completed')),
    iteration INTEGER NOT NULL DEFAULT 1,
    max_iterations INTEGER NOT NULL DEFAULT 3,
    max_items INTEGER NOT NULL DEFAULT 3,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_progress_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sa_goal_items (
    id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL REFERENCES sa_goals(id),
    iteration INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    title TEXT NOT NULL,
    detail TEXT NOT NULL,
    acceptance TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('planned', 'queued', 'running', 'done', 'blocked', 'skipped')),
    ticket_id TEXT,
    evidence TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (goal_id, iteration, seq)
);

CREATE INDEX IF NOT EXISTS idx_sa_goal_items_goal ON sa_goal_items(goal_id, iteration);
CREATE INDEX IF NOT EXISTS idx_sa_goal_items_ticket ON sa_goal_items(ticket_id);
