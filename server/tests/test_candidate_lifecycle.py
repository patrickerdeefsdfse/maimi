"""Offline regressions for exclusive cache leases and single-use sign-in."""
import json
import os
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

from app import desktop_auth as desktop, mcp_platform as mcp


class CacheTests(TestCase):
    def setUp(self):
        self.pool = mcp._Clients()
        self.enterContext(patch.object(mcp, '_clients', self.pool))
        self.addCleanup(self.pool.close)
        self.enterContext(patch.dict(os.environ, dict(MAIMI_MCP_REDIS_REUSE='1', REDIS_URL='memory'), clear=True))
        self.factory = self.enterContext(patch.object(mcp.shared_redis, 'sync_client', side_effect=lambda *a, **k: Mock()))

    def test_idle_capacity_and_failure(self):
        with ExitStack() as stack:
            active = [stack.enter_context(mcp.store()) for _ in range(10)]
            self.assertEqual(len(set(active)), 10)
        self.assertEqual(sum(c.close.called for c in active), 10 - self.pool.limit)
        with self.assertRaises(TimeoutError), mcp.store() as broken:
            self.assertIn(broken, active)
            raise TimeoutError
        broken.close.assert_called_once()
        with mcp.store() as other:
            self.assertIsNot(other, broken)

    def test_expiry_process_rotation_and_opt_out(self):
        with patch.object(mcp.time, 'monotonic', return_value=0), mcp.store() as first:
            pass
        with patch.object(mcp.time, 'monotonic', return_value=100), mcp.store() as second:
            first.close.assert_called_once()
        with patch.object(mcp.os, 'getpid', return_value=-1), mcp.store() as third:
            second.close.assert_called_once()
        with mcp.store() as fourth:
            third.close.assert_called_once()
        os.environ['REDIS_URL'] = 'different'
        with mcp.store() as fifth:
            fourth.close.assert_called_once()
        os.environ['MAIMI_MCP_REDIS_REUSE'] = '0'
        with mcp.store() as sixth:
            fifth.close.assert_called_once()
        sixth.close.assert_called_once()
        self.assertFalse(self.pool.idle)

    def test_refresh_votes_each_time(self):
        os.environ.update(MAIMI_REDIS_MODE='sentinel', MAIMI_REDIS_SECURITY_FENCE='postgres-v1')
        with mcp.store() as one:
            pass
        with mcp.store() as two:
            self.assertIs(one, two)
            self.assertEqual(two.quorum.invalidate.call_count, 2)

    def test_audit_material(self):
        self.assertNotEqual(mcp._audit_material()[0], mcp._audit_material()[0])
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'fixture'
            os.environ['MAIMI_MCP_AUDIT_KEY_FILE'] = str(path)
            with self.assertRaises(RuntimeError):
                mcp._audit_material()
            for size in (31, 33):
                path.write_bytes(os.urandom(size))
                with self.assertRaises(RuntimeError):
                    mcp._audit_material()
            path.write_bytes(os.urandom(32))
            key, tag = mcp._audit_material()
            self.assertEqual((key, tag), mcp._audit_material())
            path.write_bytes(os.urandom(32))
            self.assertNotEqual(tag, mcp._audit_material()[1])
            with patch.object(mcp, '_audit_key', key), patch.object(mcp, '_audit_scope', tag), \
                    self.assertLogs(mcp.AUDIT, level='INFO') as logs:
                mcp.audit('issue', 'test-subject', 'test-subject')
            self.assertIn(tag, logs.output[0])
            self.assertNotIn('test-subject', logs.output[0])
            self.assertNotIn(key.hex(), logs.output[0])


class BrowserTests(IsolatedAsyncioTestCase):
    async def test_confirming_browser_can_return_but_does_not_confirm(self):
        flow, cookie, confirmation = 'f'*43, 'b'*43, 'c'*43
        store = desktop.RedisDesktopStore(AsyncMock())
        stamp = dict(status='confirming', confirmation=confirmation, expires_at=time.time()+60)
        ticket = dict(binding=desktop._hash(cookie), flow=flow)
        data = {store.key('flow', flow): stamp, store.key('confirmation', confirmation): ticket}
        store.redis.get.side_effect = lambda k: json.dumps(data[k]) if k in data else None
        store.redis.eval.return_value = 0
        service = SimpleNamespace(desktop_store=store, begin=AsyncMock())

        async def run(fn):
            return await fn(service)

        async def attempt(value=cookie):
            request = SimpleNamespace(cookies={desktop.CONFIRM_COOKIE: value})
            return await desktop.authorize(request, flow)

        with patch.object(desktop, '_check_mode'), patch.object(desktop.iam, '_with_service', run):
            page = await attempt()
            self.assertIn(confirmation.encode(), page.body)
            self.assertIn(desktop.verification_code(flow).encode(), page.body)
            self.assertNotIn('set-cookie', page.headers)
            self.assertEqual('no-store', page.headers['cache-control'])
            for value in ('', 'x'*43):
                with self.assertRaises(desktop.iam.IAMFailure):
                    await attempt(value)
            for state in ('ready', 'pending', 'authorizing'):
                with patch.dict(stamp, status=state), self.assertRaises(desktop.iam.IAMFailure):
                    await attempt()
            with patch.dict(stamp, expires_at=0), self.assertRaises(desktop.iam.IAMFailure):
                await attempt()
            with patch.dict(ticket, flow='another'), self.assertRaises(desktop.iam.IAMFailure):
                await attempt()
            del data[store.key('confirmation', confirmation)]
            with self.assertRaises(desktop.iam.IAMFailure):
                await attempt()
        service.begin.assert_not_called()
        store.redis.set.assert_not_called()
