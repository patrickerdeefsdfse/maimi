"""Exercise webhook delivery with a real PostgreSQL ledger and a simulated HTTPS peer."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
import sys
from threading import Event
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'server/gateway'))
from app.observability import diagnostic_webhook as webhook

TEST_DSN = os.environ.get('MAIMI_SALES_REVIEW_TEST_DSN')


@unittest.skipUnless(TEST_DSN, 'Requires the isolated, local PostgreSQL fixture')
class WebhookDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        options = conninfo_to_dict(TEST_DSN)
        if options.get('host') != '127.0.0.1' or not options.get('dbname', '').startswith('maimi_sales_review_qa_'):
            raise ValueError('Webhook tests require the isolated loopback fixture')
        database = 'maimi_webhook_qa_' + uuid4().hex
        cls.dsn = make_conninfo(TEST_DSN, dbname=database)
        with psycopg.connect(TEST_DSN, autocommit=True) as admin:
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(database)))
        cls.addClassCleanup(cls.drop_database, database)
        with psycopg.connect(cls.dsn, autocommit=True) as admin:
            admin.execute((ROOT / 'deploy/postgres/history-schema.sql').read_text('utf8'))
            for name in ('041_monitor_diagnostics.sql', '042_monitor_notice_level.sql'):
                admin.execute((ROOT / 'server/gateway/migrations' / name).read_text('utf8'))
            admin.execute('GRANT USAGE ON SCHEMA maimi_monitor TO maimi_app')
            admin.execute('GRANT SELECT, INSERT, UPDATE, DELETE ON maimi_monitor.state TO maimi_app')

    @staticmethod
    def drop_database(name):
        with psycopg.connect(TEST_DSN, autocommit=True) as admin:
            admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))

    @contextmanager
    def connection(self):
        with psycopg.connect(self.dsn, row_factory=dict_row) as db:
            db.execute('SET LOCAL ROLE maimi_app')
            yield db

    def setUp(self):
        with self.connection() as db:
            db.execute('DELETE FROM maimi_monitor.diagnostic_alerts')
            db.execute("DELETE FROM maimi_monitor.state WHERE name='webhook:claim_until'")
        self.enterContext(patch.object(webhook, 'connect', self.connection))
        self.enterContext(patch.dict(os.environ, {
            'MAIMI_DIAGNOSTICS_WEBHOOK_KIND': 'wecom',
            'MAIMI_DIAGNOSTICS_WEBHOOK_URL': 'https://webhook.invalid/robot',
        }))
        self.https = self.enterContext(patch.object(webhook.http.client, 'HTTPSConnection', autospec=True))
        self.peer = self.https.return_value

    def alert(self, scope, level='ERROR', *, acknowledged=None, resolved=None):
        with self.connection() as db:
            return db.execute("""INSERT INTO maimi_monitor.diagnostic_alerts
                (code,scope,level,first_seen,last_seen,acknowledged_at,resolved_at)
                VALUES('QA_ERROR',%s,%s,1,1,%s,%s) RETURNING id""",
                (scope, level, acknowledged, resolved)).fetchone()['id']

    def receipt(self, alert):
        with self.connection() as db:
            return db.execute('SELECT notification_at,delivered_at FROM maimi_monitor.diagnostic_alerts WHERE id=%s',
                              (alert,)).fetchone()

    def lease(self):
        with self.connection() as db:
            return db.execute("SELECT value FROM maimi_monitor.state WHERE name='webhook:claim_until'").fetchone()

    def reply(self, status=200, body=b'{"errcode":0}'):
        response = Mock(status=status)
        response.read.side_effect = lambda maximum: body[:maximum]
        self.peer.getresponse.return_value = response
        return response

    def test_timeout_allows_another_alert_and_later_retry(self):
        first = self.alert('first')
        second = self.alert('second')
        self.peer.getresponse.side_effect = TimeoutError('synthetic timeout')
        webhook.deliver()
        failed = self.receipt(first)
        self.assertIsNotNone(failed['notification_at'])
        self.assertIsNone(failed['delivered_at'])
        self.assertIsNone(self.lease())
        self.assertIsNone(self.receipt(second)['notification_at'])

        self.peer.getresponse.side_effect = None
        self.reply()
        webhook.deliver()
        self.assertIsNotNone(self.receipt(second)['delivered_at'])
        self.assertEqual(self.receipt(first), failed)
        with self.connection() as db:
            db.execute('UPDATE maimi_monitor.diagnostic_alerts SET notification_at=notification_at-61 WHERE id=%s',
                       (first,))
        webhook.deliver()
        self.assertEqual(self.https.call_count, 2)  # Another successful alert imposes the shared cooldown.
        with self.connection() as db:
            db.execute('UPDATE maimi_monitor.diagnostic_alerts SET delivered_at=delivered_at-301 WHERE id=%s',
                       (second,))
        webhook.deliver()
        self.assertIsNotNone(self.receipt(first)['delivered_at'])
        self.assertIsNone(self.lease())
        self.assertEqual(self.peer.close.call_count, 3)

    def test_provider_http_and_application_failures_remain_pending(self):
        for kind, status, body in (
            ('wecom', 200, b'{"errcode":93000}'),
            ('dingtalk', 200, b'{"errcode":400101}'),
            ('dingtalk', 200, b'{"errcode":false}'),
            ('wecom', 200, b''),
            ('wecom', 200, b' ' * 4097),
            ('generic', 503, b''),
        ):
            with self.subTest(kind=kind, status=status, body_bytes=len(body)):
                alert = self.alert(uuid4().hex)
                self.reply(status, body)
                with patch.dict(os.environ, {'MAIMI_DIAGNOSTICS_WEBHOOK_KIND': kind}):
                    webhook.deliver()
                    before = self.https.call_count
                    webhook.deliver()
                    self.assertEqual(self.https.call_count, before)
                state = self.receipt(alert)
                self.assertIsNotNone(state['notification_at'])
                self.assertIsNone(state['delivered_at'])
                self.assertIsNone(self.lease())
                with self.connection() as db:
                    db.execute('UPDATE maimi_monitor.diagnostic_alerts SET resolved_at=2 WHERE id=%s',(alert,))

    def test_eligible_errors_only_and_expected_success_formats(self):
        ignored = [self.alert('info', 'INFO'), self.alert('warn', 'WARN'),
                   self.alert('resolved', resolved=1), self.alert('acknowledged', acknowledged=1)]
        for kind, status, body in (
            ('wecom', 200, b'{"errcode":0}'), ('dingtalk', 200, b'{"errcode":0}'), ('generic', 204, b''),
        ):
            with self.subTest(kind=kind):
                alert = self.alert(kind)
                self.reply(status, body)
                with patch.dict(os.environ, {'MAIMI_DIAGNOSTICS_WEBHOOK_KIND': kind}):
                    webhook.deliver()
                self.assertIsNotNone(self.receipt(alert)['delivered_at'])
                self.assertIsNone(self.lease())
                with self.connection() as db:
                    db.execute('UPDATE maimi_monitor.diagnostic_alerts SET delivered_at=delivered_at-301 WHERE id=%s',
                               (alert,))
        for alert in ignored:
            self.assertEqual(self.receipt(alert), {'notification_at': None, 'delivered_at': None})
        self.assertEqual(self.https.call_count, 3)

    def test_two_publishers_share_one_inflight_lease(self):
        first = self.alert('first')
        second = self.alert('second')
        started, finish = Event(), Event()
        response = self.reply()
        def delayed_response():
            started.set()
            if not finish.wait(10):
                raise RuntimeError('Fixture release timed out')
            return response
        self.peer.getresponse.side_effect = delayed_response
        with ThreadPoolExecutor(2) as pool:
            leader = pool.submit(webhook.deliver)
            try:
                self.assertTrue(started.wait(5))
                self.assertIsNotNone(self.lease())
                follower = pool.submit(webhook.deliver)
                follower.result(timeout=5)
                self.assertIsNone(self.receipt(second)['notification_at'])
                self.assertEqual(self.peer.request.call_count, 1)
            finally:
                finish.set()
            leader.result(timeout=5)
        self.assertIsNotNone(self.receipt(first)['delivered_at'])
        self.assertIsNone(self.lease())

    def test_expired_lease_recovers_after_publisher_interruption(self):
        first = self.alert('first')
        second = self.alert('second')
        # Simulate a stopped process after its claim has committed, before HTTPS.
        row, _, lease_until = webhook._claim()
        self.assertEqual(row['id'], first)
        self.assertEqual(self.lease()['value'], lease_until)
        self.reply()
        webhook.deliver()
        self.https.assert_not_called()
        with self.connection() as db:
            db.execute("UPDATE maimi_monitor.state SET value=0 WHERE name='webhook:claim_until'")
        webhook.deliver()
        self.assertIsNone(self.receipt(first)['delivered_at'])
        self.assertIsNotNone(self.receipt(second)['delivered_at'])
        self.assertIsNone(self.lease())

    def test_absent_configuration_never_claims(self):
        alert = self.alert('pending')
        with patch.dict(os.environ, {'MAIMI_DIAGNOSTICS_WEBHOOK_URL': ''}):
            webhook.deliver()
        self.assertEqual(self.receipt(alert), {'notification_at': None, 'delivered_at': None})
        self.assertIsNone(self.lease())
        self.https.assert_not_called()
