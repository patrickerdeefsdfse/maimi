-- Preserve release bodies, receipts, native bindings and history; stop execution and delivery.
-- Temporary table makes the key list identical for all three updates in this transaction.
CREATE TEMP TABLE maimi_retired_skills (plugin_key text PRIMARY KEY) ON COMMIT DROP;
INSERT INTO maimi_retired_skills
SELECT prefix || name
FROM unnest(ARRAY['employee-cards','employee-badges','heatcost','drawing-cost-analysis',
                  'service','server-operations','logistics-query','patent-review',
                  'onboarding-health-review','enterprise-tools','dingtalk','megmeet-office']) AS n(name)
CROSS JOIN unnest(ARRAY['','builtin:']) AS p(prefix);
UPDATE platform.enterprise_plugin_catalog
SET enabled=FALSE
WHERE enabled AND plugin_key IN (SELECT plugin_key FROM maimi_retired_skills);
UPDATE platform.plugin_releases
SET state='withdrawn', updated_at=clock_timestamp()
WHERE state <> 'withdrawn' AND plugin_key IN (SELECT plugin_key FROM maimi_retired_skills);
UPDATE platform.enterprise_plugin_grants
SET enabled=FALSE, decision_at=clock_timestamp(), changed_at=clock_timestamp()
WHERE enabled AND plugin_key IN (SELECT plugin_key FROM maimi_retired_skills);
