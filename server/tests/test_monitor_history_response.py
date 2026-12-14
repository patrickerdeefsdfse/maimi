"""History is an admin report, cached per app only after a per-request gate."""
import asyncio
import gzip
import json
import threading
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, Request
from app.observability import cluster_monitor as monitor, history_store


class HistoryDelivery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.owner = f'M{1:08d}'
        self.auth = self.enterContext(patch.object(monitor, 'actual_iam', AsyncMock(return_value=self.owner)))
        self.enterContext(patch.object(monitor, 'DEVELOPERS', frozenset([self.owner])))
        self.enterContext(patch('app.observability.history_runtime.enabled', return_value=True))
        self.enterContext(patch('app.observability.history_runtime.install'))
        self.enterContext(patch('app.observability.diagnostics.install'))
        self.read = self.enterContext(patch.object(history_store, 'history'))
        self.value = {'status': 'available', 'series': [1234] * 1024}
        self.read.return_value = self.value
        app = FastAPI()
        with patch.object(app, 'include_router', wraps=app.include_router) as added:
            monitor.install(app, {'MAIMI_CLUSTER_MONITOR_ENABLED': 'true'})
        router = added.call_args.args[0]
        self.endpoint = next(r.endpoint for r in router.routes if r.path.endswith('/history/{window}'))

    async def fetch(self, window='day', encoding=b'', site=b'same-origin'):
        return await self.endpoint(Request({'type': 'http', 'scheme': 'https', 'path': '/',
            'query_string': b'', 'headers': [(b'accept-encoding', encoding), (b'sec-fetch-site', site)]}), window)

    async def test_parallel_readers_share_one_worker_and_two_encodings(self):
        caller = threading.get_ident()
        thread_ids = []
        def read(window):
            thread_ids.append(threading.get_ident())
            return self.value
        self.read.side_effect = read
        replies = await asyncio.gather(*(self.fetch(encoding=b'br, gzip') for _ in range(10)))
        regular = await self.fetch(encoding=b'gzip;q=0, *;q=1')
        self.assertEqual(self.read.call_count, 1)
        self.assertNotIn(caller, thread_ids)
        self.assertEqual(self.auth.await_count, 11)
        self.assertNotIn('content-encoding', regular.headers)
        self.assertEqual(json.loads(regular.body), self.value)
        for reply in replies:
            self.assertEqual(reply.headers['content-encoding'], 'gzip')
            self.assertIn('no-store', reply.headers['cache-control'])
            self.assertEqual(reply.headers['vary'], 'Cookie, Accept-Encoding')
            self.assertEqual(gzip.decompress(reply.body), regular.body)
            self.assertEqual(int(reply.headers['content-length']), len(reply.body))

    async def test_warm_cache_rechecks_identity_cross_site_and_quota(self):
        self.assertEqual((await self.fetch()).status_code, 200)
        self.auth.return_value = f'M{2:08d}'
        self.assertEqual((await self.fetch()).status_code, 403)
        self.auth.return_value = self.owner
        self.assertEqual((await self.fetch(site=b'cross-site')).status_code, 403)
        for _ in range(29):
            self.assertEqual((await self.fetch()).status_code, 200)
        self.assertEqual((await self.fetch()).status_code, 429)
        self.assertEqual(self.read.call_count, 1)

    async def test_window_boundaries_and_expiry(self):
        self.assertEqual((await self.fetch('year')).status_code, 400)
        await self.fetch('day')
        with patch.object(monitor, 'HISTORY_CACHE_SECONDS', 0):
            await self.fetch('week')
        await self.fetch('week')
        await self.fetch('day')
        self.assertEqual([x.args[0] for x in self.read.call_args_list], ['day','week','week'])

    async def test_transient_failures_are_not_cached(self):
        self.read.side_effect = [RuntimeError('failed'), {'status':'unavailable'}, self.value]
        self.assertEqual((await self.fetch()).status_code, 503)
        self.assertEqual(json.loads((await self.fetch()).body)['status'], 'unavailable')
        self.assertEqual(json.loads((await self.fetch()).body), self.value)
        self.assertEqual(self.read.call_count, 3)

    async def test_large_result_not_retained(self):
        with patch.object(monitor, 'HISTORY_CACHE_BYTES_PER_WINDOW', 1024):
            await self.fetch()
            await self.fetch()
        self.assertEqual(self.read.call_count, 2)
