-- A guarded gateway operation is acknowledged only after its Redis replication
-- position is durable in the authoritative PostgreSQL primary.
CREATE TABLE IF NOT EXISTS platform.redis_security_watermark (
    cluster_name text PRIMARY KEY,
    config_epoch bigint NOT NULL CHECK (config_epoch>=0),
    host text NOT NULL,
    port integer NOT NULL CHECK (port BETWEEN 1 AND 65535),
    process_id text NOT NULL CHECK(process_id ~ '^[0-9a-f]{40}$'),
    replication_id text NOT NULL CHECK(replication_id ~ '^[0-9a-f]{40}$'),
    confirmed_offset bigint NOT NULL CHECK (confirmed_offset>=0),
    rotation_enabled boolean NOT NULL DEFAULT false
);
GRANT SELECT ON platform.redis_security_watermark TO maimi_app;
GRANT INSERT(cluster_name,config_epoch,host,port,process_id,replication_id,confirmed_offset),
      UPDATE(config_epoch,host,port,process_id,replication_id,confirmed_offset)
      ON platform.redis_security_watermark TO maimi_app;
