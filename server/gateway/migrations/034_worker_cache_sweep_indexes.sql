-- Existing production installations can prebuild these indexes with
-- CREATE INDEX CONCURRENTLY before invoking the transactional migration.
CREATE INDEX IF NOT EXISTS wrk_sweep_complete_owner
    ON platform.worker_runtime_events (owner_key)
    WHERE event_type = 'CACHE_SWEEP_COMPLETE';

CREATE INDEX IF NOT EXISTS wrk_sweep_attempt_recent
    ON platform.worker_runtime_events (owner_key, created_at DESC)
    WHERE event_type = 'CACHE_SWEEP_ATTEMPT';

CREATE INDEX IF NOT EXISTS wrk_sweep_latest_worker
    ON platform.worker_runtime_reservations (owner_key, generation DESC)
    WHERE purpose = 'worker';

CREATE INDEX IF NOT EXISTS wrk_sweep_released_by_time
    ON platform.worker_runtime_reservations (released_at, owner_key, generation)
    WHERE purpose = 'worker' AND state = 'RELEASED' AND release_audit_id IS NOT NULL;
