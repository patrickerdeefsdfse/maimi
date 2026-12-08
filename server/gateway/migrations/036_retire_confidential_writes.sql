-- Executed by the migration runner inside one transaction.
-- Fail immediately if employees are using either table. A later run is safe.
LOCK TABLE platform.hybrid_workspaces, platform.plugin_release_events IN ACCESS EXCLUSIVE MODE NOWAIT;

DO $guard$
BEGIN
  IF EXISTS (SELECT 1 FROM platform.hybrid_workspaces WHERE kind='confidential')
     OR EXISTS (SELECT 1 FROM platform.plugin_release_events WHERE action='web_network_review') THEN
    RAISE EXCEPTION 'confidential retirement requires empty policy and private workspace history';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='platform.hybrid_workspaces'::regclass
                 AND conname='maimi_036_no_confidential_workspace') THEN
    ALTER TABLE platform.hybrid_workspaces ADD CONSTRAINT maimi_036_no_confidential_workspace
      CHECK (kind <> 'confidential');
  END IF;
  IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='platform.plugin_release_events'::regclass
                 AND conname='maimi_036_no_web_network_review') THEN
    ALTER TABLE platform.plugin_release_events ADD CONSTRAINT maimi_036_no_web_network_review
      CHECK (action <> 'web_network_review');
  END IF;
  IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='platform.hybrid_workspaces'::regclass
       AND conname='maimi_036_no_confidential_workspace' AND contype='c' AND convalidated
       AND pg_get_constraintdef(oid) = 'CHECK (((kind)::text <> ''confidential''::text))')
     OR NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='platform.plugin_release_events'::regclass
       AND conname='maimi_036_no_web_network_review' AND contype='c' AND convalidated
       AND pg_get_constraintdef(oid) = 'CHECK ((action <> ''web_network_review''::text))') THEN
    RAISE EXCEPTION 'unexpected confidential retirement constraint definition';
  END IF;
END;
$guard$;
