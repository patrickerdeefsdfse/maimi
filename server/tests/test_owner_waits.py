"""Run inside either manager image. No network or live reservations needed."""
import asyncio
from contextlib import asynccontextmanager
import sys
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, '/opt/personal-cloud')
try:
    import worker_reservations as reservations
except ModuleNotFoundError as exc:
    if exc.name != 'worker_reservations':
        raise
    raise unittest.SkipTest('requires the manager image') from None
finally:
    sys.path.pop(0)

OWNER = 'a' * 32


class Session:
    def __init__(self):
        self.queries = []
        self.closed = False

    @asynccontextmanager
    async def transaction(self):
        yield

    async def execute(self, sql, args):
        self.queries.append(sql)
        return self

    async def fetchone(self):
        return {'acquired': True}

    async def close(self):
        self.closed = True


class OwnerWaitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = reservations.PostgresReservations('dbname=unused')
        self.sessions = []

        async def connect():
            session = Session()
            self.sessions.append(session)
            return session

        self.store._connect = connect

    def tearDown(self):
        self.assertEqual(self.store._operation_waiters, 0)
        self.assertFalse(self.store._owner_waiters)
        self.assertFalse(self.store._wait_turns)
        self.assertFalse(self.store._local_holders)
        self.assertTrue(all(conn.closed for conn in self.sessions))

    async def acquire(self, owner=OWNER):
        async with self.store.operation(owner, wait=True) as op:
            self.assertIn('pg_advisory_lock(', op.connection.queries[0])
            return op.operation_id

    async def test_queue_defers_opening_but_everyone_still_takes_pg_lock(self):
        async with self.store.operation(OWNER) as holder:
            self.assertIn('pg_try_advisory_lock(', holder.connection.queries[0])
            pending = [asyncio.create_task(self.acquire()) for _ in range(5)]
            await asyncio.sleep(0)
            self.assertEqual(len(self.sessions), 1)
            self.assertTrue(await self.acquire('b' * 32))
            self.assertEqual(len(self.sessions), 2)
        self.assertEqual(len(set(await asyncio.gather(*pending))), 5)
        self.assertEqual(len(self.sessions), 7)

    async def test_head_and_middle_cancellation_free_only_their_slots(self):
        async with self.store.operation(OWNER):
            pending = [asyncio.create_task(self.acquire()) for _ in range(16)]
            await asyncio.sleep(0)
            with self.assertRaisesRegex(reservations.ReservationError, 'OWNER_OPERATION_BUSY'):
                await self.acquire()
            for i in (0, 7):
                pending[i].cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await pending[i]
            self.assertEqual(self.store._operation_waiters, 14)
            self.assertEqual(len(self.sessions), 1)
        completed = await asyncio.gather(*(task for task in pending if not task.cancelled()))
        self.assertEqual(len(set(completed)), 14)

    async def test_connection_failure_is_not_a_busy_owner(self):
        for failure in (TimeoutError(), ConnectionError()):
            with patch.object(self.store, '_connect', AsyncMock(side_effect=failure)):
                with self.assertRaises(type(failure)) as caught:
                    await self.acquire()
            self.assertIs(caught.exception, failure)
            self.assertTrue(await self.acquire())

    async def test_connect_is_part_of_same_deadline(self):
        blocked = asyncio.Event()
        real_timeout_at = asyncio.timeout_at
        limit = asyncio.get_running_loop().time() + .05
        with patch.object(self.store, '_connect', blocked.wait), \
             patch.object(asyncio, 'timeout_at', side_effect=lambda _: real_timeout_at(limit)):
            with self.assertRaisesRegex(reservations.ReservationError, 'OWNER_OPERATION_BUSY'):
                await self.acquire()
        self.assertTrue(await self.acquire())

    async def test_cancel_during_pg_wait_closes_session(self):
        entered = asyncio.Event()
        blocked = asyncio.Event()

        async def wait_for_lock(*args):
            entered.set()
            await blocked.wait()

        with patch.object(Session, 'execute', wait_for_lock):
            task = asyncio.create_task(self.acquire())
            await entered.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(self.sessions[0].closed)
        self.assertTrue(await self.acquire())

    async def test_cancelling_holder_does_not_cancel_queued_work(self):
        entered = asyncio.Event()

        async def hold():
            async with self.store.operation(OWNER):
                entered.set()
                await asyncio.Event().wait()

        holder = asyncio.create_task(hold())
        await entered.wait()
        queued = asyncio.create_task(self.acquire())
        await asyncio.sleep(0)
        holder.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await holder
        self.assertTrue(self.sessions[0].closed)
        self.assertTrue(await queued)
