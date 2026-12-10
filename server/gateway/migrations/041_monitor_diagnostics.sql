-- Only bounded operational metadata. No access to application payloads is granted.
CREATE TABLE IF NOT EXISTS maimi_monitor.diagnostic_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    observed bigint NOT NULL,
    source varchar(32) NOT NULL,
    scope varchar(48) NOT NULL,
    level varchar(5) NOT NULL CHECK (level IN ('INFO','WARN','ERROR')),
    code varchar(64) NOT NULL,
    occurrences integer NOT NULL CHECK (occurrences > 0),
    UNIQUE (observed,source,scope,code)
);
CREATE INDEX IF NOT EXISTS diagnostic_events_time ON maimi_monitor.diagnostic_events(observed DESC,id DESC);
CREATE TABLE IF NOT EXISTS maimi_monitor.diagnostic_alerts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code varchar(64) NOT NULL, scope varchar(48) NOT NULL,
    level varchar(5) NOT NULL CHECK (level IN ('WARN','ERROR')),
    first_seen bigint NOT NULL, last_seen bigint NOT NULL,
    acknowledged_at bigint, acknowledged_by varchar(32), resolved_at bigint,
    notification_at bigint, delivered_at bigint
);
CREATE UNIQUE INDEX IF NOT EXISTS diagnostic_active ON maimi_monitor.diagnostic_alerts(code,scope) WHERE resolved_at IS NULL;
CREATE INDEX IF NOT EXISTS diagnostic_alerts_time ON maimi_monitor.diagnostic_alerts(last_seen DESC,id DESC);
GRANT SELECT,INSERT,UPDATE,DELETE ON maimi_monitor.diagnostic_events,maimi_monitor.diagnostic_alerts TO maimi_app;
GRANT USAGE ON SEQUENCE maimi_monitor.diagnostic_events_id_seq, maimi_monitor.diagnostic_alerts_id_seq TO maimi_app;

-- Return only a count for the current application database. The gateway never obtains
-- SQL text, bind values, backend IDs, pg_read_all_stats or other roles' metadata.
CREATE OR REPLACE FUNCTION maimi_monitor.slow_active_count()
RETURNS bigint LANGUAGE sql SECURITY DEFINER STABLE SET search_path=pg_catalog AS $$
    SELECT count(*) FROM pg_catalog.pg_stat_activity
    WHERE datname=current_database() AND backend_type='client backend'
      AND pid<>pg_backend_pid() AND state='active' AND query_start < statement_timestamp()-interval '2 seconds'
$$;
REVOKE ALL ON FUNCTION maimi_monitor.slow_active_count() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION maimi_monitor.slow_active_count() TO maimi_app;

