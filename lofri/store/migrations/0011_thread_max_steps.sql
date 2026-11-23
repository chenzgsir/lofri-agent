-- The step cap is a property of the task, not of one invocation. Without it a
-- resume re-runs with the caller's default (12) while last_step_no is cumulative,
-- so a thread that stopped at step 13 suspends again without doing any work.
ALTER TABLE threads ADD COLUMN max_steps INTEGER NOT NULL DEFAULT 0;