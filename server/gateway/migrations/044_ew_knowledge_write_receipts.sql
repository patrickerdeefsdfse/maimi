CREATE TABLE IF NOT EXISTS platform.ew_knowledge_write_receipts (
    owner_hash char(64) NOT NULL,
    content_hash char(64) NOT NULL,
    draft_id uuid NOT NULL,
    action_code varchar(32) NOT NULL,
    state varchar(12) NOT NULL CHECK (state IN ('submitting','completed','rejected','unknown')),
    attempt integer NOT NULL CHECK (attempt > 0),
    outcome text,
    changed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_hash,content_hash),
    UNIQUE (owner_hash,draft_id)
);
CREATE INDEX IF NOT EXISTS ew_knowledge_write_owner_time
    ON platform.ew_knowledge_write_receipts(owner_hash,changed_at DESC);
GRANT SELECT, INSERT, UPDATE ON platform.ew_knowledge_write_receipts TO maimi_app;
