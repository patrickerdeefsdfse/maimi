-- Keep cold audit data in a separate schema with no application grants.
-- The application continues to resolve the original request id after archiving.
CREATE SCHEMA IF NOT EXISTS worker_archive;
REVOKE ALL ON SCHEMA worker_archive FROM PUBLIC;
CREATE TABLE IF NOT EXISTS worker_archive.events (
    event_id bigint PRIMARY KEY,
    payload jsonb NOT NULL,
    archived_at timestamptz NOT NULL DEFAULT statement_timestamp()
);
CREATE TABLE IF NOT EXISTS worker_archive.files_reservations (
    owner_key varchar(32) NOT NULL,
    generation bigint NOT NULL,
    payload jsonb NOT NULL,
    archived_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (owner_key, generation)
);
CREATE OR REPLACE FUNCTION worker_archive.archive_batch(maximum integer DEFAULT 500)
RETURNS TABLE (file_snapshots bigint, events_moved bigint)
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog AS $archive$
DECLARE
    age_limit timestamptz := statement_timestamp() - interval '120 days';
BEGIN
    IF maximum IS NULL OR maximum NOT BETWEEN 1 AND 2000 THEN
        RAISE EXCEPTION 'invalid archive batch size';
    END IF;
    IF NOT pg_try_advisory_xact_lock(hashtextextended('maimi.worker_archive',0)) THEN
        RETURN QUERY SELECT 0::bigint,0::bigint;
        RETURN;
    END IF;
    WITH selected AS (
        SELECT r.* FROM platform.worker_runtime_reservations r
        WHERE r.purpose='files' AND r.state='RELEASED' AND r.release_audit_id IS NOT NULL
          AND r.released_at<age_limit AND NOT EXISTS (
              SELECT FROM worker_archive.files_reservations a
              WHERE (a.owner_key,a.generation)=(r.owner_key,r.generation))
        ORDER BY r.released_at,r.owner_key,r.generation LIMIT maximum FOR UPDATE OF r SKIP LOCKED
    )
    INSERT INTO worker_archive.files_reservations(owner_key,generation,payload)
        SELECT s.owner_key,s.generation,to_jsonb(s) FROM selected s;
    GET DIAGNOSTICS file_snapshots = ROW_COUNT;
    -- RELEASED is read by the owner transfer protocol; CACHE_SWEEP_COMPLETE
    -- prevents repeated cleanup. Move only non-authoritative operational events.
    WITH selected AS (
        SELECT e.event_id FROM platform.worker_runtime_events e
        WHERE e.created_at<age_limit AND (
            e.event_type='CACHE_SWEEP_ATTEMPT' OR (
            e.event_type IN ('CLAIMED','BOUND','READY','DELETING') AND EXISTS (
                SELECT FROM worker_archive.files_reservations a
                WHERE (a.owner_key,a.generation)=(e.owner_key,e.generation))))
        ORDER BY e.event_id LIMIT maximum FOR UPDATE OF e SKIP LOCKED
    ), moved AS (
        DELETE FROM platform.worker_runtime_events e USING selected s
        WHERE e.event_id=s.event_id RETURNING e.*
    )
    INSERT INTO worker_archive.events(event_id,payload)
        SELECT m.event_id,to_jsonb(m) FROM moved m;
    GET DIAGNOSTICS events_moved = ROW_COUNT;
    RETURN NEXT;
END;
$archive$;
REVOKE ALL ON ALL TABLES IN SCHEMA worker_archive FROM PUBLIC;
REVOKE ALL ON FUNCTION worker_archive.archive_batch(integer) FROM PUBLIC;
