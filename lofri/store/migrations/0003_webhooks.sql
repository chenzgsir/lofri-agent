-- Lofri 0003: persistent GitHub webhook delivery dedupe

CREATE TABLE webhook_deliveries (
    delivery_id TEXT PRIMARY KEY,
    event TEXT NOT NULL,
    repo TEXT,
    pr_number INTEGER,
    thread_id TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX idx_webhook_deliveries_repo ON webhook_deliveries(repo, created_at);
