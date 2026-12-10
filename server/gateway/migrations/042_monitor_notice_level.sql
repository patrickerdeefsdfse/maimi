-- Keep informational findings distinct from warnings on the operational ledger.
ALTER TABLE maimi_monitor.diagnostic_alerts DROP CONSTRAINT IF EXISTS diagnostic_alerts_level_check;
ALTER TABLE maimi_monitor.diagnostic_alerts ADD CONSTRAINT diagnostic_alerts_level_check CHECK (level IN ('INFO','WARN','ERROR'));

