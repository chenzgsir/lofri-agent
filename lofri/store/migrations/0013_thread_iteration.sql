-- Thread iteration: keep one Thread alive across bounded work cycles.
-- The rule is per-thread and never changes the goal; the scheduler observes it.
CREATE TABLE IF NOT EXISTS thread_iterations (
    thread_id TEXT PRIMARY KEY REFERENCES threads(id),
    state TEXT NOT NULL DEFAULT 'active'
        CHECK (state IN ('active', 'paused', 'stopped')),
    statuses TEXT NOT NULL DEFAULT 'SUSPENDED,COMPLETED,WAITING_APPROVAL',
    iteration INTEGER NOT NULL DEFAULT 0,
    max_iterations INTEGER NOT NULL DEFAULT 5,
    budget_increment_tokens INTEGER NOT NULL DEFAULT 50000,
    budget_increment_usd REAL NOT NULL DEFAULT 0.0,
    max_steps_increment INTEGER NOT NULL DEFAULT 50,
    cumulative_tokens INTEGER NOT NULL DEFAULT 0,
    max_cumulative_tokens INTEGER NOT NULL DEFAULT 0,
    cumulative_usd REAL NOT NULL DEFAULT 0.0,
    max_cumulative_usd REAL NOT NULL DEFAULT 0.0,
    convergence_markers TEXT NOT NULL DEFAULT '',
    max_consecutive_failures INTEGER NOT NULL DEFAULT 2,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_step_no INTEGER NOT NULL DEFAULT 0,
    last_status TEXT NOT NULL DEFAULT '',
    stop_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_iteration_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_thread_iterations_state
    ON thread_iterations(state);
