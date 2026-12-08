\set ON_ERROR_STOP on
-- Run with psql against a new disposable database named maimi_archive_fixture.
BEGIN;
SET LOCAL plpgsql.check_asserts TO on;
DO $guard$
BEGIN
    IF current_database() <> 'maimi_archive_fixture' OR to_regnamespace('platform') IS NOT NULL THEN
        RAISE EXCEPTION 'An empty maimi_archive_fixture database is required';
    END IF;
END;
$guard$;
CREATE ROLE maimi_ledger_fixture_reader;
CREATE SCHEMA platform;
CREATE SCHEMA execution;
CREATE TABLE platform.worker_runtime_events(
    event_id bigint primary key,owner_key text,generation bigint,
    event_type text,created_at timestamptz,details jsonb);
CREATE TABLE execution.worker_runtime_events(LIKE platform.worker_runtime_events INCLUDING ALL);
CREATE TABLE platform.worker_runtime_reservations(
    owner_key text,generation bigint,purpose text,state text,
    released_at timestamptz,release_audit_id uuid,primary key(owner_key,generation));
CREATE TABLE execution.worker_runtime_reservations(LIKE platform.worker_runtime_reservations INCLUDING ALL);
\ir ../gateway/migrations/037_worker_ledger_archive.sql
\ir ../gateway/migrations/039_worker_management_retention.sql
\ir ../gateway/migrations/039_worker_management_retention.sql
INSERT INTO platform.worker_runtime_reservations VALUES
    ('a',1,'worker','RELEASED',now()-interval '35 days',gen_random_uuid()),
    ('a',2,'worker','READY',null,null),
    ('a',3,'worker','RELEASED',now()-interval '20 days',gen_random_uuid()),
    ('a',4,'worker','RELEASED',now()-interval '31 days',null),
    ('a',5,'files','RELEASED',now()-interval '130 days',gen_random_uuid());
INSERT INTO execution.worker_runtime_reservations SELECT * FROM platform.worker_runtime_reservations;
INSERT INTO platform.worker_runtime_events VALUES
    (1,'a',1,'MANAGEMENT_UPDATED',now()-interval '31 days','{"fields":["was_busy"]}'),
    (2,'a',2,'MANAGEMENT_UPDATED',now()-interval '35 days','{}'),
    (3,'a',3,'MANAGEMENT_UPDATED',now()-interval '35 days','{}'),
    (4,'a',4,'MANAGEMENT_UPDATED',now()-interval '35 days','{}'),
    (5,'a',1,'MANAGEMENT_UPDATED',now()-interval '29 days','{}'),
    (6,'a',1,'RELEASED',now()-interval '150 days','{}'),
    (7,'a',1,'CACHE_SWEEP_COMPLETE',now()-interval '150 days','{}'),
    (8,'a',5,'BOUND',now()-interval '125 days','{}');
INSERT INTO execution.worker_runtime_events SELECT * FROM platform.worker_runtime_events;
CREATE TEMP TABLE expected AS SELECT to_jsonb(e) AS payload FROM platform.worker_runtime_events e WHERE event_id=1;
DO $test$
DECLARE first_batch record;
BEGIN
    SELECT * INTO first_batch FROM worker_archive.archive_batch(500);
    ASSERT first_batch.file_snapshots=1 AND first_batch.events_moved=3;
    ASSERT (SELECT payload=(TABLE expected) FROM worker_archive.events WHERE event_id=1);
    ASSERT (SELECT payload=(TABLE expected) FROM worker_archive.execution_events WHERE event_id=1);
    ASSERT (SELECT array_agg(event_id ORDER BY event_id) FROM platform.worker_runtime_events)=ARRAY[2,3,4,5,6,7]::bigint[];
    ASSERT (SELECT array_agg(event_id ORDER BY event_id) FROM execution.worker_runtime_events)=ARRAY[2,3,4,5,6,7,8]::bigint[];
    ASSERT (SELECT events_moved FROM worker_archive.archive_batch(500))=0;
    ASSERT (SELECT count(*) FROM platform.worker_runtime_reservations)=5;
    ASSERT (SELECT count(*) FROM worker_archive.files_reservations)=1;
    ASSERT NOT has_schema_privilege('maimi_ledger_fixture_reader','worker_archive','USAGE');
    ASSERT NOT has_function_privilege('maimi_ledger_fixture_reader','worker_archive.archive_batch(integer)','EXECUTE');
    ASSERT NOT has_function_privilege('maimi_ledger_fixture_reader','worker_archive.archive_batch_120d(integer)','EXECUTE');
    INSERT INTO platform.worker_runtime_events SELECT i,'a',1,'MANAGEMENT_UPDATED',now()-interval '40 days','{}'::jsonb FROM generate_series(10,2010) i;
    INSERT INTO worker_archive.events(event_id,payload) VALUES (10,'{}');
    BEGIN
        PERFORM worker_archive.archive_batch(500);
        RAISE EXCEPTION 'duplicate archive key was silently overwritten';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;
    ASSERT (SELECT count(*) FROM platform.worker_runtime_events WHERE event_id=10)=1;
    DELETE FROM worker_archive.events WHERE event_id=10;
    ASSERT (SELECT events_moved FROM worker_archive.archive_batch(1900))=1000;
    ASSERT (SELECT events_moved FROM worker_archive.archive_batch(500))=500;
END;
$test$;
SELECT json_build_object('real_pg_version',current_setting('server_version'),'duplicate_rollback',true,'batch_cap',1000,
    'source_payload_equal',true,'standalone_access_restricted',true,'release_and_sweep_retained',true,
    'active_recent_and_unaudited_retained',true,'legacy_idempotent',true,'separate_event_id_spaces',true);

ROLLBACK;
