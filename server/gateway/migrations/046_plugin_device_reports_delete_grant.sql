-- Allow the gateway application role to prune stale per-device plugin receipt
-- reports beyond the per-(employee, client, plugin_key, version) retention cap.
GRANT DELETE ON platform.plugin_device_reports TO maimi_app;
