"""Offline regression of desktop start budgets and short database sessions."""
import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
import threading
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import HTTPException
from starlette.requests import Request

from app import db_pool, desktop_auth as desktop, ew_kb_drafts as drafts
from app.observability import cluster_monitor, owner_monitor


def request(peer, real=(), forwarded=(), port=50000):
    headers = [(b'x-real-ip', value.encode()) for value in real]
    headers += [(b'x-forwarded-for', value.encode()) for value in forwarded]
    return Request({'type': 'http', 'headers': headers, 'client': (peer, port)})


class Release37Tests(IsolatedAsyncioTestCase):
    def test_entry_peers_are_explicit_site_values(self):
        self.assertEqual(desktop._entry_peers(""), frozenset())
        self.assertEqual(desktop._entry_peers(" 192.0.2.121, ::ffff:192.0.2.122 "),
                         frozenset(("192.0.2.121", "192.0.2.122")))
        for invalid in ("192.0.2.1,", "0.0.0.0/0", "::", "192.0.2.1,::ffff:192.0.2.1",
                        "example.invalid", "192.0.2.1,192.0.2.2,192.0.2.3"):
            with self.assertRaisesRegex(ValueError, "MAIMI_ENTRY_PEERS"):
                desktop._entry_peers(invalid)
        with patch.object(desktop, "ENTRY_PEERS", frozenset()):
            self.assertEqual(desktop._start_addresses(request("192.0.2.121", ["192.0.2.25"], ["192.0.2.25"])),
                             ("192.0.2.121", None))

    @patch.object(desktop, "ENTRY_PEERS", frozenset(("192.0.2.121", "192.0.2.122")))
    def test_site_entry_requires_one_matching_pair_and_original_transport(self):
        client = '192.0.2.53'
        for peer in ('192.0.2.121', '192.0.2.122'):
            self.assertEqual(desktop._start_addresses(request(peer, [client], [client])), (peer, client))
            self.assertEqual(desktop._start_addresses(request(peer, ['::ffff:' + client], [client])), (peer, client))
            numeric = '2001:db8::73'
            self.assertEqual(desktop._start_addresses(request(peer, [numeric], ['2001:db8:0::73'])), (peer, numeric))
            for real, forwarded in [([], []), ([client], []), ([], [client]), ([client], ['192.0.2.54']),
                                    ([client, client], [client]), ([client], [client + ', 192.0.2.22']),
                                    (['missing'], ['missing']), (['::'], ['::']), (['fe80::3%1'], ['fe80::3%1'])]:
                self.assertEqual(desktop._start_addresses(request(peer, real, forwarded)), (peer, None))
            self.assertEqual(desktop._start_addresses(request(peer, [client], [client], 0)), (peer, None))
        direct = '192.0.2.7'
        self.assertEqual(desktop._start_addresses(request(direct, [client], [client])), (direct, None))

    @patch.object(desktop, "ENTRY_PEERS", frozenset(("192.0.2.121", "192.0.2.122")))
    async def test_start_passes_only_additive_limits_without_storing_address_text(self):
        redis = AsyncMock()
        redis.eval.return_value = 1
        store = desktop.RedisDesktopStore(redis)
        service = SimpleNamespace(desktop_store=store, config=SimpleNamespace(identity_mode='sso_tokenkey',public_origin='https://example.invalid'))
        async def run(fn):
            return await fn(service)
        peer, client = '192.0.2.122', '192.0.2.33'
        instance = str(uuid4())
        body = desktop.StartBody(instance_id=instance,code_challenge='a' * 43)
        with patch.object(desktop.iam, '_enabled'), patch.object(desktop.iam, '_with_service', run):
            result = await desktop.start(request(peer, [client], [client]), body)
        self.assertEqual(result.status_code, 200)
        _, count, *values = redis.eval.call_args.args
        self.assertEqual(count, 6)
        self.assertEqual(values[1:6], ['megmeet:desktop:start-count', store.key('start-peer', peer), store.ACTIVE,
                                      store.key('start-instance', instance), store.key('start-client', client)])
        self.assertNotIn(peer, str(values))
        self.assertNotIn(client, str(values))
        self.assertEqual(values[-5:], [1200, 720, 4800, 12, 600])

    def test_short_session_defaults_and_reuse_clear_previous_settings(self):
        conn = MagicMock()
        db_pool._configure(conn)
        self.assertFalse(conn.autocommit)
        sql = conn.execute.call_args.args[0]
        self.assertIn("current_setting('statement_timeout')='0'", sql)
        self.assertIn("current_setting('lock_timeout')='0'", sql)
        conn.reset_mock()
        db_pool._reset(conn)
        self.assertEqual([c.args[0] for c in conn.execute.call_args_list], ['DISCARD ALL', sql])
        self.assertFalse(conn.autocommit)

    def test_monitor_views_share_pool_with_short_wait_and_readonly_transactions(self):
        class Stop(Exception):
            pass
        for fn, begin in [(cluster_monitor.database_view, 'SET TRANSACTION READ ONLY'),
                          (owner_monitor.ledger_view, 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')]:
            conn = MagicMock()
            cur = conn.cursor.return_value.__enter__.return_value
            cur.execute.side_effect = [None, None, None, Stop]
            with patch.object(db_pool, 'transaction', return_value=nullcontext(conn)) as pooled, self.assertRaises(Stop):
                fn()
            pooled.assert_called_once_with(timeout=1)
            self.assertEqual([c.args[0] for c in cur.execute.call_args_list[:3]],
                             [begin, "SET LOCAL statement_timeout='3s'", "SET LOCAL lock_timeout='500ms'"])

    def test_claim_is_dedicated_and_waits_for_commit_before_returning(self):
        db = MagicMock()
        db.__enter__.return_value = db
        cur = db.cursor.return_value.__enter__.return_value
        cur.rowcount = 1
        with patch.object(db_pool,'dedicated',return_value=db), patch.object(drafts,'_connect') as pooled:
            self.assertTrue(drafts.receipts('claim','synthetic',job='fixture',draft=str(uuid4()),action='basic_document',attempt=0))
        pooled.assert_not_called()
        self.assertIn('statement_timeout', db.execute.call_args.args[0])
        self.assertIn('lock_timeout', db.execute.call_args.args[0])
        self.assertIn("synchronous_commit='remote_apply'", cur.execute.call_args_list[0].args[0])
        db.__exit__.assert_called_once()

    async def test_uncertain_replication_never_returns_a_claim(self):
        db = MagicMock()
        db.__enter__.return_value = db
        db.cursor.return_value.__enter__.return_value.rowcount = 1
        def interrupted(*args):
            db.add_notice_handler.call_args.args[0](SimpleNamespace(sqlstate='57014'))
            return False
        db.__exit__.side_effect = interrupted
        with patch.object(db_pool, 'dedicated', return_value=db), self.assertRaises(HTTPException) as exc:
            await drafts.ledger('claim','fixture',job='fixture',draft=str(uuid4()),action='basic_document',attempt=0)
        self.assertEqual(exc.exception.status_code, 503)

    async def test_late_commit_keeps_slot_until_database_thread_exits(self):
        slots = threading.BoundedSemaphore(1)
        reached, finish, closed = threading.Event(), threading.Event(), threading.Event()
        db = MagicMock()
        db.__enter__.return_value = db
        db.cursor.return_value.__enter__.return_value.rowcount = 1
        def wait(*args):
            reached.set()
            finish.wait(4)
            closed.set()
            return False
        db.__exit__.side_effect = wait
        with patch.object(db_pool,'dedicated',return_value=db) as connect, patch.object(drafts,'CLAIM_SLOTS',slots), \
                patch.object(drafts,'CLAIM_WAIT',0.3):
            try:
                with self.assertRaises(HTTPException) as exc:
                    await drafts.ledger('claim','fixture',job='fixture',draft=str(uuid4()),action='basic_document',attempt=0)
                self.assertEqual(exc.exception.status_code,503)
                self.assertTrue(reached.is_set())
                with self.assertRaises(HTTPException):
                    await drafts.ledger('claim','fixture',job='fixture',draft=str(uuid4()),action='basic_document',attempt=0)
                connect.assert_called_once()
            finally:
                finish.set()
                await asyncio.to_thread(closed.wait,2)
        self.assertTrue(await asyncio.to_thread(slots.acquire,True,2))
        slots.release()

    async def test_receipt_failure_has_no_internal_details(self):
        with patch.object(drafts,'receipts',side_effect=drafts.DatabaseError('internal-fixture')), self.assertRaises(HTTPException) as exc:
            await drafts.ledger('finish','fixture')
        self.assertEqual(exc.exception.status_code,503)
        self.assertNotIn('internal-fixture',exc.exception.detail)
