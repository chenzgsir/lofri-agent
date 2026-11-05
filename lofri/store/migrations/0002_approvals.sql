-- Lofri 0002: approval-gated tool calls

ALTER TABLE tool_calls ADD COLUMN tool_call_id TEXT;
CREATE INDEX idx_tool_calls_call_id ON tool_calls(tool_call_id);

CREATE INDEX idx_approvals_thread ON approvals(thread_id, created_at);
