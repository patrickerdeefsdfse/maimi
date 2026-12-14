"""Anonymous HTTP route counters and cross-replica PostgreSQL retries."""
import asyncio
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'server/gateway'))
from app.observability import gateway_http as http, history_store as store


def rows(histogram):
    return [{'bucket': minute, 'metric': metric, 'count': count, 'peak': peak}
            for minute, data in histogram.ready(0, closing=True)
            for metric, (count, peak) in data.items()]


class Routes(unittest.TestCase):
    def test_fixed_labels_and_exclusions(self):
        paths = {
            '/internal/personal-cloud/search/messages': 'worker_search',
            '/internal/personal-cloud/search/bing': 'worker_search',
            '/internal/personal-cloud/model/v1/chat/completions': 'worker_model',
            '/internal/personal-cloud/model/v1/vision-capability': 'worker_model_setup',
            '/v1/personal-model/chat/completions': 'model',
            '/v1/personal-cloud/open': 'workspace_open',
            '/v1/personal-cloud/presence': 'presence',
            '/v1/personal-cloud/web/activity': 'presence',
            '/maimi/web/': 'web_entry',
            '/maimi/web/chat': 'web_chat',
            '/v1/iam/login': 'login',
            '/api/session/prompt': 'session_send',
            '/v1/personal-cloud/native/api/session/create': 'session_create',
            '/api/session/uploadFileBinary': 'upload',
            '/api/workspaceFiles/read': 'files',
            '/v1/storage/files/private-name/download': 'files',
            '/internal/personal-cloud/search/private-name': None,
            '/internal/personal-cloud/model/v1/private-name': None,
            '/internal/storage/native/files': None,
            '/health': None, '/ready': None, '/private-name': 'other',
        }
        for path, kind in paths.items():
            self.assertEqual(http.route_kind(path), kind, path)

    def test_private_values_cannot_be_counters(self):
        meter = http.Histogram()
        for i in range(2000):
            meter.observe(120, 5000, 200, 'private-name-' + str(i))
        values = rows(meter)
        summary = http.route_summary(values + [{'metric': 'private-name'}])
        self.assertEqual(len(values), 2)
        self.assertEqual(summary['routes'], [
            {'route':'other','internal':False,'requests':2000,'slow':2000,'peak_ms':5000}])
        self.assertNotIn('private-name', json.dumps([values, summary]))
        self.assertNotIn(meter.publisher, json.dumps(summary))
        self.assertEqual(http.route_summary([])['routes'], [])

    def test_threshold_and_unchanged_public_histogram(self):
        meter = http.Histogram()
        for ms in (4999.99, 5000, 5100):
            meter.observe(120, ms, 503, 'workspace_open')
        before = http.summarize(rows(meter))
        meter.observe(180, 6000, 502, 'worker_search')
        meter.observe(120, 4500, 502, 'worker_model')
        self.assertEqual(http.summarize(rows(meter)), before)
        self.assertEqual(before[0]['failed'], 3)
        report = http.route_summary(rows(meter))
        self.assertEqual((report['threshold_ms'], report['public_count'], report['public_slow']), (5000, 3, 2))
        self.assertEqual((report['internal_count'], report['internal_slow']), (2, 1))
        self.assertEqual([x['route'] for x in report['routes']], ['workspace_open','worker_search','worker_model'])

    def test_asgi_only_response_headers(self):
        async def exercise():
            sink = http.Histogram()
            async def app(scope, receive, send):
                if scope.get('error'):
                    raise scope['error']
                await send({'type':'http.response.start','status':200})
                await send({'type':'http.response.body','body':b'private-text'})
            middleware = http.GatewayHTTP(app, sink)
            scope = {'type':'http','path':'/internal/personal-cloud/search/messages',
                     'headers':[(b'cookie', b'private-cookie')], 'query_string':b'private-query'}
            with patch.object(http.time, 'monotonic', side_effect=[12, 17]):
                await middleware(scope, AsyncMock(), AsyncMock())
            for error in (http.ClientDisconnect(), OSError()):
                with self.assertRaises(type(error)):
                    await middleware(scope, AsyncMock(), AsyncMock(side_effect=error))
            await middleware(dict(scope, type='websocket'), AsyncMock(), AsyncMock())
            with self.assertRaises(RuntimeError):
                await middleware(dict(scope, error=RuntimeError('private-error')), AsyncMock(), AsyncMock())
            observed = rows(sink)
            self.assertNotIn('private-', json.dumps(observed))
            self.assertEqual(http.summarize(observed), [])
            self.assertEqual(http.route_summary(observed)['routes'], [
                {'route':'worker_search','internal':True,'requests':2,'slow':1,'peak_ms':5000}])
        asyncio.run(exercise())


@unittest.skipUnless(os.environ.get('MAIMI_SALES_REVIEW_TEST_DSN'), 'Requires isolated local PostgreSQL')
class Persistence(unittest.TestCase):
    def test_minute_hour_replay_and_scope_filter(self):
        from test_sales_download_lifecycle_pg import connect
        now = int(time.time())
        hour = (now // 3600 - 4) * 3600
        with connect() as db:
            db.execute((ROOT/'deploy/postgres/history-schema.sql').read_text('utf8'))
            if db.execute("SELECT to_regclass('maimi_monitor.diagnostic_events') AS t").fetchone()['t'] is None:
                for sql in sorted((ROOT/'server/gateway/migrations').glob('*.sql')):
                    db.execute(sql.read_text('utf8'))
        a, b = http.Histogram(), http.Histogram()
        a.observe(hour, 5000, 200, 'worker_search')
        b.observe(hour, 5900, 200, 'worker_search')
        a.observe(hour + 60, 40, 200, 'worker_search')
        b.observe(hour + 60, 5100, 503, 'workspace_open')
        with patch.object(store, 'connect', connect):
            with patch.object(a, 'ack'):
                store.save_http(a)
            store.save_http(a)
            store.save_http(b)
            with connect() as db:
                store.maintenance(db, now)
            for window in ('day', 'week'):
                report = store.history(window)
                routes = {x['route']: x for x in report['gateway_slow']['routes']}
                self.assertEqual(routes['worker_search'], {'route':'worker_search','internal':True,
                                 'requests':3,'slow':2,'peak_ms':5900})
                self.assertEqual(routes['workspace_open']['slow'], 1)
                self.assertFalse(any(r['metric'] in http.ROUTE_METRICS for r in report['series']))
                self.assertNotIn(a.publisher, json.dumps(report))
                self.assertNotIn(b.publisher, json.dumps(report))
                points = [p for p in report['gateway_http'] if hour <= p['bucket'] < hour+3600]
                self.assertEqual([p['requests'] for p in points], [1])
                self.assertEqual([p['failed'] for p in points], [1])
