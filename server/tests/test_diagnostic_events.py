"""A diagnostic response must never store user-provided text or request attributes."""
import asyncio
import unittest
from unittest.mock import patch
from app.observability import diagnostic_events as events, diagnostic_store as store, diagnostics

class DiagnosticProjectionTests(unittest.TestCase):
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

