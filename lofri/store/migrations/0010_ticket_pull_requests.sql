-- A Ticket only ends when its pull request is merged or closed, not when the
-- Executor reports ready (DSH 003: person/review waits for a person).
CREATE TABLE sa_pull_requests (
  id TEXT PRIMARY KEY,
  ticket_id TEXT NOT NULL REFERENCES sa_tickets(id) ON DELETE CASCADE,
  repo TEXT NOT NULL,
  number INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT 'open',
  html_url TEXT,
  merged INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (repo, number)
);

CREATE INDEX sa_pull_requests_ticket_idx ON sa_pull_requests(ticket_id, state);