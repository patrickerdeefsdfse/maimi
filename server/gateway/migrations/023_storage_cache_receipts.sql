-- Cache invalidation is acknowledged independently of NAS object deletion.
CREATE TABLE platform.storage_cache_receipts (
 file_id UUID PRIMARY KEY REFERENCES platform.storage_files(file_id),
 attempted_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 cleared_at TIMESTAMPTZ,
 acknowledgement VARCHAR(40),
 CHECK(acknowledgement IS NULL OR acknowledgement IN ('native_cache_cleared','no_active_worker'))
);
