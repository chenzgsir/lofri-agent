-- P7.16: candidate priority (higher number is routed first).
ALTER TABLE sa_candidates ADD COLUMN priority INTEGER NOT NULL DEFAULT 0;
CREATE INDEX sa_candidates_priority_idx ON sa_candidates(state, priority DESC, created_at);
