"""Keep the desktop Lua contract compatible with the shared Redis application role."""
import ast
import inspect
import json
import re
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from app import desktop_auth as desktop
from app import desktop_device_auth as devices


class DesktopFlowStoreTests(IsolatedAsyncioTestCase):
    def test_commands_fit_deployed_application_role(self):
        # Mirror the command contract of the managed data service. Mocking
        # eval alone cannot catch unsupported commands inside a Lua script.
        allowed = set('get set getdel del exists expire incr ttl pttl eval sadd smembers scard srem time info role'.split())
        calls = set()
        for module in (desktop, devices):
            for node in ast.walk(ast.parse(inspect.getsource(module))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    calls.update(k.lower() for k in re.findall(
                        r"""redis\.(?:p?call)\(\s*['"]([a-zA-Z]+)['"]""", node.value))
        self.assertTrue({'set', 'get', 'time', 'del', 'incr'} <= calls)
        self.assertEqual(calls - allowed, set())

    async def test_reservation_and_consumption_share_one_bounded_index(self):
        redis = AsyncMock()
        store = desktop.RedisDesktopStore(redis)
        for ttl in (True, 0, -1, 301, 1.5):
            with self.assertRaises(ValueError):
                await store.create('test', 'instance', 'sample', ttl=ttl)
        redis.eval.assert_not_called()
        redis.eval.return_value = 1
        await store.create('test', 'instance', 'sample')
        create, count, *args = redis.eval.call_args.args
        self.assertEqual(args[3], store.ACTIVE)
        self.assertEqual(args[count+1], 300)
        self.assertIn('record.active_until', create)
        record = json.dumps(dict(status='ready', instance='instance', challenge='sample'))
        redis.get.return_value = record
        redis.eval.return_value = record
        self.assertEqual((await store.consume('test', 'instance', 'sample'))['status'], 'ready')
        consume, count, *args = redis.eval.call_args.args
        self.assertEqual(count, 2)
        self.assertEqual(args, [store.key('flow','test'), store.ACTIVE, record])
        self.assertIn(store.RELEASE_SLOT, consume)
        self.assertIn('KEEPTTL', consume)
