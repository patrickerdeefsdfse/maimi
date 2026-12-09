-- Apply on the elected primary. Fail fast if the relations are busy.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '500ms';
SET LOCAL statement_timeout = '30s';
ALTER TABLE platform.worker_runtime_events
    SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_analyze_scale_factor = 0.01);
ALTER TABLE platform.worker_runtime_reservations
    SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_analyze_scale_factor = 0.01);
COMMIT;
-- These run separately so VACUUM can release locks between relations.
SET lock_timeout = '500ms';
SET statement_timeout = '30s';
VACUUM (ANALYZE, SKIP_LOCKED) platform.worker_runtime_events;
VACUUM (ANALYZE, SKIP_LOCKED) platform.worker_runtime_reservations;
