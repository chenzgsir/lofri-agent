-- P8: per-thread workspace isolation.
ALTER TABLE threads ADD COLUMN workspace_dir TEXT;
