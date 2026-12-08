-- Extend the existing invoker-only hourly archive. Event IDs are local to
-- each source schema, so execution events have a separate primary key space.
CREATE TABLE IF NOT EXISTS worker_archive.execution_events
    (LIKE worker_archive.events INCLUDING ALL);
REVOKE ALL ON worker_archive.execution_events FROM PUBLIC;

DO $preserve$
BEGIN
    IF to_regprocedure('worker_archive.archive_batch_120d(integer)') IS NULL THEN
        ALTER FUNCTION worker_archive.archive_batch(integer) RENAME TO archive_batch_120d;
    END IF;
END;
$preserve$;

CREATE OR REPLACE FUNCTION worker_archive.archive_batch(maximum integer DEFAULT 500)
RETURNS TABLE (file_snapshots bigint, events_moved bigint)
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog AS $archive$
DECLARE
    cutoff timestamptz := statement_timestamp() - interval '30 days';
    budget integer;
    allowance integer;
    moved_count bigint;
    source_schema text;
    destination text;
BEGIN
    IF maximum IS NULL OR maximum NOT BETWEEN 1 AND 2000 THEN
        RAISE EXCEPTION 'invalid archive batch size';
    END IF;
    budget := least(maximum, 1000);
    IF NOT pg_try_advisory_xact_lock(hashtextextended('maimi.worker_archive', 0)) THEN
        RETURN QUERY SELECT 0::bigint, 0::bigint;
        RETURN;
    END IF;
    SELECT legacy.file_snapshots, legacy.events_moved INTO file_snapshots, events_moved
        FROM worker_archive.archive_batch_120d(budget) AS legacy;

    -- Let execution use up to half of the budget first. Chat can use all of
    -- the space left when the smaller execution ledger has fewer candidates.
    FOREACH source_schema IN ARRAY ARRAY['execution', 'platform'] LOOP
        allowance := budget - events_moved;
        EXIT WHEN allowance <= 0;
        IF source_schema = 'execution' THEN
            allowance := least(allowance, greatest(1, budget / 2));
            destination := 'execution_events';
        ELSE
            destination := 'events';
        END IF;
        EXECUTE format($move$
            WITH selected AS (
                SELECT e.event_id FROM %1$I.worker_runtime_events AS e
                JOIN %1$I.worker_runtime_reservations AS r
                  ON (r.owner_key, r.generation) = (e.owner_key, e.generation)
                WHERE e.event_type = 'MANAGEMENT_UPDATED' AND e.created_at < $1
                  AND r.state = 'RELEASED' AND r.release_audit_id IS NOT NULL
                  AND r.released_at < $1
                ORDER BY e.event_id LIMIT $2 FOR UPDATE OF e SKIP LOCKED
            ), moved AS (
                DELETE FROM %1$I.worker_runtime_events AS e USING selected AS s
                WHERE e.event_id = s.event_id RETURNING e.*
            )
            INSERT INTO worker_archive.%2$I (event_id, payload)
                SELECT m.event_id, to_jsonb(m) FROM moved AS m
        $move$, source_schema, destination) USING cutoff, allowance;
        GET DIAGNOSTICS moved_count = ROW_COUNT;
        events_moved := events_moved + moved_count;
    END LOOP;
    RETURN NEXT;
END;
$archive$;
REVOKE ALL ON FUNCTION worker_archive.archive_batch(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION worker_archive.archive_batch_120d(integer) FROM PUBLIC;
