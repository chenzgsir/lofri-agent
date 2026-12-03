-- Durable parent-process jobs for asynchronous tool execution.
CREATE TABLE IF NOT EXISTS async_tool_jobs (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES threads(id),
    tool_call_id TEXT NOT NULL UNIQUE REFERENCES tool_calls(id),
    owner TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    args_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('running', 'succeeded', 'failed', 'stopped', 'unknown')),
    sandbox TEXT NOT NULL DEFAULT '',
    pid INTEGER,
    result_json TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_async_tool_jobs_thread
    ON async_tool_jobs(thread_id, created_at);
CREATE INDEX IF NOT EXISTS idx_async_tool_jobs_state
    ON async_tool_jobs(state, started_at);
