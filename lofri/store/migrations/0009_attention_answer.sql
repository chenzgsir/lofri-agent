-- Attention answers must survive the event log so the Executor can be handed back.
ALTER TABLE sa_attentions ADD COLUMN answer TEXT;