-- On existing production tables build this index CONCURRENTLY before replaying
-- the transactional migration. Keep the earlier owner-only index for rollback.
CREATE INDEX IF NOT EXISTS wrk_sweep_complete_generation
    ON platform.worker_runtime_events (owner_key, ((details->>'chat_generation')::bigint))
    WHERE event_type = 'CACHE_SWEEP_COMPLETE';
