"""Operational history sources, ASGI headers, and real PostgreSQL rollups."""
import asyncio
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'server/gateway'), str(ROOT/'deploy/maintenance')]
from app.observability import gateway_http as http, history_store as store
from maimi_ops_health import redis_aof


class Sources(unittest.TestCase):
    def test_host_samples_and_gaps(self):
        postgres = {'status':'observed','recovery':False, 'replication':[{'state':'streaming','replay_lag_bytes':0}]}
        cache = {'status':'observed','used_bytes':32,'aof':{'status':'observed','bytes':45}}
        view = {'hosts':{'B1':{'status':'observed','redis_memory':cache},'B2':{'status':'stale','redis_memory':cache}},
                'postgres_hosts':{'B2':postgres}}
        self.assertEqual(set(store.flatten(view)), {('redis_used_bytes','B1',32),('redis_aof_bytes','B1',45),
                                                   ('pg_replay_bytes','primary',0)})
        view['postgres_hosts']['B1'] = postgres
        self.assertFalse(any(metric == 'pg_replay_bytes' for metric,_,_ in store.flatten(view)))
        for missing in ('disabled','unavailable'):
            cache['aof'] = {'status':missing}
            self.assertEqual(store.flatten(view), [('redis_used_bytes','B1',32)])
        self.assertEqual(redis_aof({b'aof_enabled':b'0'}), {'status':'disabled'})
        self.assertEqual(redis_aof({b'aof_enabled':b'1'}), {'status':'unavailable'})
        self.assertEqual(redis_aof({b'aof_enabled':b'1',b'aof_current_size':b'0',b'aof_last_write_status':b'err'}),
                         {'status':'observed','bytes':0,'write_state':'error'})

    def test_http_headers_exclusions_and_client_disconnect(self):
        async def exercise():
            collector = http.Histogram()
            async def app(scope, receive, send):
                if scope.get('raise'):
                    raise RuntimeError('fixture')
                await send({'type':'http.response.start','status':scope.get('status',200)})
            meter = http.GatewayHTTP(app, collector)
            for path in ('/health','/ready','/internal/storage/native/files','/v1/example'):
                await meter({'type':'http','path':path}, AsyncMock(), AsyncMock())
            await meter({'type':'http','path':'/v1/example','status':503}, AsyncMock(), AsyncMock())
            with self.assertRaises(RuntimeError):
                await meter({'type':'http','path':'/v1/example','raise':True}, AsyncMock(), AsyncMock())
            with self.assertRaises(OSError):
                await meter({'type':'http','path':'/v1/example'}, AsyncMock(), AsyncMock(side_effect=OSError()))
            rows = collector.ready(time.time(),closing=True)
            self.assertEqual(sum(n for _,counts in rows for key,(n,_) in counts.items() if key in http.METRICS),3)
            self.assertEqual(sum(counts.get(http.ERRORS,(0,0))[0] for _,counts in rows),2)
        asyncio.run(exercise())


@unittest.skipUnless(os.environ.get('MAIMI_SALES_REVIEW_TEST_DSN'), 'Requires isolated local PostgreSQL')
class Rollup(unittest.TestCase):
    def test_two_gateway_publishers_retry_and_hourly_weighting(self):
        from test_sales_download_lifecycle_pg import connect
        present = int(time.time())
        hour = (present // 3600 - 2) * 3600
        with connect() as db:
            db.execute((ROOT/'deploy/postgres/history-schema.sql').read_text('utf8'))
            if db.execute("SELECT to_regclass('maimi_monitor.diagnostic_events') AS t").fetchone()['t'] is None:
                for sql in sorted((ROOT/'server/gateway/migrations').glob('*.sql')):
                    db.execute(sql.read_text('utf8'))
        light, slow = http.Histogram(), http.Histogram()
        for _ in range(98): light.observe(hour,5,200)
        for _ in range(2): slow.observe(hour,2000,500)
        for _ in range(100): light.observe(hour+60,50,200)
        with patch.object(store, 'connect', connect):
            with patch.object(light, 'ack'):
                store.save_http(light)
            store.save_http(light)
            store.save_http(slow)
            self.assertEqual(light.ready(present), [])
            with connect() as db:
                store.maintenance(db,present)
            daily = {p['bucket']:p for p in store.history('day')['gateway_http']}
            weekly = {p['bucket']:p for p in store.history('week')['gateway_http']}
            self.assertEqual(daily[hour]['requests'],100)
            self.assertEqual(daily[hour]['error_ratio'],0.02)
            self.assertEqual(daily[hour]['p95_ms'],5)
            self.assertEqual(weekly[hour],{'bucket':hour,'requests':200,'failed':2,'error_ratio':0.01,
                                           'p50_ms':50,'p95_ms':50})
            self.assertNotIn(hour+120,daily)
            # A quiet tick must not update every closed hour. Replay an
            # already-saved minute from another process after Beijing midnight.
            tomorrow = store.day(present) + store.DAY + 600
            with connect() as db:
                store.maintenance(db,tomorrow,present)
                def aggregates():
                    return list(db.execute("""SELECT step,total,xmin::text AS stamp
                        FROM maimi_monitor.series WHERE scope=%s AND step>60 AND metric=%s
                        ORDER BY step""",(light.publisher,http.METRICS[0])))
                initial=aggregates()
            self.assertEqual([(r['step'],r['total']) for r in initial], [(3600,98),(store.DAY,98)])
            with connect() as db:
                store.maintenance(db,tomorrow+300,tomorrow)
                self.assertEqual(aggregates(),initial)
            for _ in range(99):
                light.observe(hour,5,200)
            store.save_http(light)
            with connect() as db:
                store.maintenance(db,tomorrow+600,tomorrow+300)
                self.assertEqual([r['total'] for r in aggregates()],[99,99])
            with connect() as db:
                fixed=aggregates()
                store.maintenance(db,tomorrow+900)
                self.assertEqual(aggregates(),fixed)
