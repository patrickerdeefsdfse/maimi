"""A diagnostic response must never store user-provided text or request attributes."""
import asyncio
import unittest
from unittest.mock import patch
from app.observability import diagnostic_events as events, diagnostic_store as store, diagnostics
from app.observability.alert_catalog import enrich_snapshot

class DiagnosticProjectionTests(unittest.TestCase):
    def test_connector_traces_have_service_filters_in_admin(self):
        from pathlib import Path
        from collections import deque
        from app import request_trace
        ui=(Path(events.__file__).resolve().parents[1]/'admin_assets'/'logs.html').read_text('utf8')
        token=request_trace.current.set('a'*32)
        try:
            with patch.object(request_trace,'_recent',deque()), patch.object(request_trace,'_budget',{}):
                for code in ('TRACE_EW_MATERIAL','TRACE_EW_KB'):
                    request_trace.remember(code)
                rows=request_trace.recent(0)
        finally:
            request_trace.current.reset(token)
        self.assertEqual({r[1] for r in rows},{'material-selection','enterprise-knowledge'})
        for _,source,*_ in rows:
            self.assertIn(source,events.SOURCES)
            self.assertIn(source,events.GATEWAY_SOURCES)
            self.assertEqual(events.SECTIONS[source],'service')
            self.assertIn(f'value="{source}"',ui)

    def test_new_skill_samples_count_tool_calls_separately_from_rpc_health(self):
        from collections import Counter
        with patch.object(events,'_recent',Counter()), patch.object(events.time,'time',return_value=125):
            for code in ('SKILL_ORDER_CALL','SKILL_ORDER_CALL','SKILL_APPROVAL_CALL','SERVICE_OK'):
                events.record('sales-orders',code)
            events.record('gateway','SKILL_ORDER_CALL')
            rows={r[4]:(r[3],r[5]) for r in events.pending(130)}
        self.assertEqual(rows,{'SKILL_ORDER_CALL':('INFO',2),'SKILL_APPROVAL_CALL':('INFO',1),'SERVICE_OK':('INFO',1)})

    def test_known_alerts_share_fixed_titles_and_never_replay_collector_text(self):
        known={'code':'NAS_BACKUP_UNKNOWN','scope':'NAS','catalog_title':'untrusted','suggested_action':'untrusted'}
        unknown={'code':'UNREGISTERED','catalog_title':'untrusted','suggested_action':'untrusted'}
        enrich_snapshot([known,unknown])
        self.assertEqual(known['catalog_title'],store.TITLES[known['code']])
        self.assertNotEqual(known['suggested_action'],'untrusted')
        self.assertEqual(unknown,{'code':'UNREGISTERED'})
        self.assertEqual(store.observations({'alerts':[known]}),{('NAS_BACKUP_UNKNOWN','nas'):'WARN'})

    def test_nas_scope_reuses_historical_open_incident(self):
        from unittest.mock import MagicMock
        connection=MagicMock()
        connection.execute.return_value=[{'id':17,'code':'NAS_BACKUP_UNKNOWN','scope':'cluster','last_seen':85}]
        view={'alerts':[{'code':'NAS_BACKUP_UNKNOWN','scope':'NAS'}]}
        with patch.object(store,'add_events') as add:
            store.monitor_alerts(connection,view,100)
            add.assert_called_once_with(connection,[])
        args=connection.execute.call_args.args
        self.assertIn('UPDATE maimi_monitor.diagnostic_alerts',args[0])
        self.assertEqual(args[1],(100,'WARN','nas',17))

    def test_reject_unknown_codes_and_employee_scope(self):
        data={'alerts':[{'code':'QUEUE_WAIT_HIGH','scope':'employee / chat','severity':'warning'},
                         {'code':'untrusted personal message','scope':'cluster'},
                         {'code':'PG_BACKUP_FAILED','scope':'B1','message':'private input','severity':'critical'},
                         {'code':'PG_BACKUP_FAILED','scope':'B1','message':'private input','severity':'warning'}]}
        self.assertEqual(store.observations(data),{('PG_BACKUP_FAILED','B1'):'ERROR'})

    def test_service_errors_use_only_fixed_metadata(self):
        async def failing_app(scope, receive, send):
            await send({'type':'http.response.start','status':503,'headers':[(b'private',b'example')]})
            await send({'type':'http.response.body','body':b'private response'})
        async def discard(_): pass
        with patch.object(events,'record') as report:
            asyncio.run(events.GatewayOutcomes(failing_app)({'type':'http','path':'/sensitive'},None,discard))
            report.assert_called_once_with('gateway','HTTP_SERVER_ERROR')

    def test_clock_skew_never_extends_retention(self):
        now=2_000_000_000
        with patch.object(diagnostics.time,'time',return_value=now):
            self.assertEqual(diagnostics.bounds(now-30*store.DAY-4,now+10),(now-30*store.DAY,now))
            self.assertEqual(diagnostics.bounds(None,None),(now-30*store.DAY,now))
            with self.assertRaises(diagnostics.HTTPException):
                diagnostics.bounds(now+600,now)

if __name__=='__main__':
    unittest.main()

