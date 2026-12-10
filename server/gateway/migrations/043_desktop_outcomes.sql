CREATE TABLE IF NOT EXISTS maimi_monitor.desktop_outcomes (
    device_key char(32) NOT NULL,
    event_id uuid NOT NULL,
    occurred bigint NOT NULL,
    received bigint NOT NULL,
    version varchar(32) NOT NULL,
    kind varchar(24) NOT NULL CHECK (kind IN
        ('runtime_main','runtime_host','runtime_renderer','update_check','update_download','update_install','installed')),
    reason varchar(12) NOT NULL CHECK (reason IN ('none','network','disk','integrity','unknown')),
    PRIMARY KEY (device_key,event_id)
);
CREATE INDEX IF NOT EXISTS desktop_outcomes_occurred ON maimi_monitor.desktop_outcomes (occurred);
CREATE INDEX IF NOT EXISTS desktop_outcomes_device_received ON maimi_monitor.desktop_outcomes (device_key,received);
GRANT SELECT,INSERT,DELETE ON maimi_monitor.desktop_outcomes TO maimi_app;
