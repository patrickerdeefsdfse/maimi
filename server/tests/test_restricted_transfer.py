"""Synthetic restricted handoffs. No cloud actor, network, database or real files."""
import asyncio
from hashlib import sha256
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import uuid4

from app import restricted_transfer as transfer


class RestrictedOutputTests(IsolatedAsyncioTestCase):
    def setUp(self):
        sid = str(uuid4())
        out = '/workspace/maimi-outputs/' + sid + '-' + str(uuid4())
        self.state = transfer.Handoff('fixture', 'session-' + sid, 'fixture', {}, (), out)
        self.payloads = {}
        self.pages = []
        self.list_calls = 0
        self.events = []
        self.block = None
        self.fail_binding = None
        self.enterContext(patch.object(transfer, 'exchange', self.exchange))
        self.enterContext(patch.object(transfer, 'default_store', return_value=self))
        self.enterContext(patch.object(transfer.httpx, 'AsyncClient'))

    def row(self, index, data=b'fixture'):
        name = 'output-' + str(index) + '.txt'
        self.payloads[name] = data
        return dict(path=self.state.out + '/' + name, name=name, bytes=len(data),
                    version=f'1:{index}:{len(data)}:4:5', sha256=sha256(data).hexdigest())

    async def exchange(self, client, state, op, body, **kwargs):
        self.assertIs(state, self.state)
        if op == 'list':
            self.list_calls += 1
            self.assertEqual(body, {})
            return self.pages.pop(0)
        name = body['name']
        self.events.append((op, name))
        if op == 'read':
            self.assertEqual(kwargs, {'binary': True, 'maximum': body['bytes']})
            if self.block == name:
                await asyncio.Event().wait()
            return self.payloads[name]
        self.assertEqual(op, 'ack')
        self.assertEqual(self.events[-2], ('bound', name))
        return {'saved': True}

    # Keep the production publish() path, including digest checks and the binding
    # before acknowledgement. Use the fixture name as the in-memory record ID.
    def reserve(self, owner, sid, **params):
        self.assertEqual((owner, sid), (self.state.owner, self.state.session))
        return {'file_id': params['name']}

    def commit(self, owner, sid, name, data, **params):
        self.assertEqual(data, self.payloads[name])
        return {'file_id': name, 'status': 'active', 'sha256': sha256(data).hexdigest()}

    def bind_task_file(self, owner, sid, name, **params):
        if name == self.fail_binding:
            raise OSError('temporary')
        self.events.append(('bound', name))

    async def collect(self, *pages):
        self.pages = list(pages)
        await transfer.collect(self.state, {'operation': 'process.poll'}, {'empty': True, 'finished': True})

    @property
    def acknowledged(self):
        return [name for op, name in self.events if op == 'ack']

    async def test_legacy_running_and_incomplete_poll(self):
        await transfer.collect(self.state, {'operation': 'process.poll'}, {'empty': True, 'finished': False})
        self.assertEqual(self.list_calls, 0)
        await self.collect({'running': True})
        self.assertEqual(self.events, [])
        row = self.row(1)
        await self.collect({'files': [row]})
        self.assertEqual(self.list_calls, 2)
        self.assertEqual(self.acknowledged, [row['name']])

    async def test_more_drains_multiple_batches_with_snapshot_counts(self):
        rows = [self.row(i) for i in range(65)]
        with self.assertLogs(transfer.LOG, 'WARNING') as log:
            await self.collect({'files': rows[:32], 'more': True, 'pending': True, 'skipped': {'name': 2}},
                               {'files': rows[32:64], 'more': True, 'skipped': {'name': 2}},
                               {'files': rows[64:], 'skipped': {'name': 3, 'linked': 1}})
        self.assertEqual(self.list_calls, 3)
        self.assertEqual(self.acknowledged, [r['name'] for r in rows])
        self.assertEqual(len(log.output), 1)
        self.assertIn('deferred=none', log.output[0])
        self.assertIn("'name': 3", log.output[0])
        self.assertNotIn('output-', log.output[0])
        self.assertNotIn(self.state.session, log.output[0])

    async def test_pending_or_empty_page_does_not_spin(self):
        row = self.row(1)
        with self.assertLogs(transfer.LOG, 'WARNING') as log:
            await self.collect({'files': [row], 'pending': True})
            await self.collect({'files': [], 'more': True})
            await self.collect({'files': [], 'pending': True})
        self.assertEqual(self.list_calls, 3)
        self.assertEqual(self.acknowledged, [row['name']])
        self.assertTrue(all('deferred=pending' in line for line in log.output))

    async def test_batch_cap_leaves_the_next_batch_for_another_rpc(self):
        rows = [self.row(i, b'') for i in range(133)]
        pages = [{'files': rows[i:i+32], 'more': True} for i in range(0, 128, 32)]
        with self.assertLogs(transfer.LOG, 'WARNING') as log:
            await self.collect(*pages)
        self.assertIn('deferred=batches', log.output[0])
        self.assertEqual(self.list_calls, 4)
        self.assertEqual(len(self.acknowledged), 128)
        await self.collect({'files': rows[128:]})
        self.assertEqual(self.acknowledged, [r['name'] for r in rows])

    async def test_byte_cap_is_shared_across_pages_partial_and_exact(self):
        self.assertEqual((transfer.MAX_FILE, transfer.MAX_TOTAL), (32 * 1024**2, 128 * 1024**2))
        rows = [self.row(i, b'123') for i in range(3)]
        with patch.object(transfer, 'MAX_TOTAL', 7), self.assertLogs(transfer.LOG, 'WARNING') as log:
            await self.collect({'files': rows[:1], 'more': True}, {'files': rows[1:]})
        self.assertIn('deferred=bytes', log.output[0])
        self.assertNotIn(('read', rows[-1]['name']), self.events)
        self.assertEqual(len(self.acknowledged), 2)
        with patch.object(transfer, 'MAX_TOTAL', 3), self.assertLogs(transfer.LOG, 'WARNING'):
            await self.collect({'files': rows[2:], 'more': True})
        self.assertEqual(self.list_calls, 3)
        self.assertEqual(self.acknowledged, [r['name'] for r in rows])

    async def test_single_wall_timeout_stops_read_before_ack(self):
        self.assertEqual(transfer.COLLECT_SECONDS, 42)
        first, second = self.row(1), self.row(2)
        self.block = second['name']
        with patch.object(transfer, 'COLLECT_SECONDS', 0.25), self.assertRaises(TimeoutError):
            await self.collect({'files': [first], 'more': True}, {'files': [second]})
        self.assertEqual(self.list_calls, 2)
        self.assertIn(('read', self.block), self.events)
        self.assertEqual(self.acknowledged, [first['name']])

    async def test_publication_failure_preserves_unconfirmed_tail(self):
        rows = [self.row(i) for i in range(3)]
        self.fail_binding = rows[1]['name']
        with self.assertRaises(OSError):
            await self.collect({'files': rows})
        self.assertEqual(self.acknowledged, [rows[0]['name']])
        self.assertNotIn(('read', rows[2]['name']), self.events)
        self.fail_binding = None
        await self.collect({'files': rows[1:]})
        self.assertEqual(self.acknowledged, [r['name'] for r in rows])

    async def test_bad_page_or_repeated_version_never_earns_ack(self):
        row = self.row(1)
        for page in ({'files': [row], 'more': 1},
                     {'files': [row], 'skipped': {'unexpected': 2}},
                     {'files': [self.row(i) for i in range(33)]},
                     {'files': [dict(row, bytes=transfer.MAX_FILE + 1)]},
                     {'files': [dict(self.row(i), bytes=transfer.MAX_FILE) for i in range(5)]}):
            with self.assertRaises(transfer.IAMFailure):
                await self.collect(page)
        self.assertEqual(self.events, [])
        with self.assertRaises(transfer.IAMFailure):
            await self.collect({'files': [row], 'more': True}, {'files': [row]})
        self.assertEqual(self.acknowledged, [row['name']])
