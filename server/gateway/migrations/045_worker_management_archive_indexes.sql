CREATE INDEX IF NOT EXISTS wrk_management_archive_order
    ON platform.worker_runtime_events(event_id) INCLUDE (created_at)
    WHERE event_type = 'MANAGEMENT_UPDATED';
CREATE INDEX IF NOT EXISTS wrk_management_archive_cutoff
    ON execution.worker_runtime_events(created_at,event_id)
    WHERE event_type = 'MANAGEMENT_UPDATED';
