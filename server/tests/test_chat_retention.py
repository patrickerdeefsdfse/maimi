import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'manager' / 'personal-cloud'))
from chat_retention import business_hours, memory_healthy, node_has_headroom, retained_seconds


class ChatRetentionTests(unittest.TestCase):
    def test_beijing_weekdays(self):
        for date, expected in {
            '2026-12-08T00:29:59Z': False, '2026-12-08T00:30:00Z': True,
            '2026-12-08T10:59:59Z': True, '2026-12-08T11:00:00Z': False,
            '2026-12-12T01:15:00Z': False}.items():
            with self.subTest(date=date):
                self.assertEqual(business_hours(datetime.fromisoformat(date).timestamp()), expected)

    def test_budget_pressure(self):
        f = lambda load, waiting=False, healthy=True: retained_seconds(
            900, 7200, 60, waiting=waiting, load=load, healthy=healthy)
        self.assertEqual(f(.59), 7200)
        self.assertAlmostEqual(f(.65), 4050, delta=1)
        self.assertEqual(f(.70), 900)
        self.assertEqual(f(.1, waiting=True), 60)
        self.assertEqual(f(.1, healthy=False), 900)
        self.assertEqual(f(None), 900)

    def test_measured_memory_and_freshness(self):
        node = {'metadata': {'name': 'chat-a'}, 'status': {'allocatable': {'memory': '12Gi'},
            'conditions': [{'type': 'Ready', 'status': 'True'}, {'type': 'MemoryPressure', 'status': 'False'}]}}
        metrics = {'metadata': {'name': 'chat-a'}, 'timestamp': '2026-12-08T03:00:00Z', 'usage': {'memory': '6Gi'}}
        sampled = datetime.fromisoformat(metrics['timestamp']).timestamp()
        self.assertTrue(node_has_headroom('chat-a', node, metrics, sampled + 15))
        self.assertFalse(node_has_headroom('chat-b', node, metrics, sampled))
        self.assertFalse(node_has_headroom('chat-a', node, metrics, sampled + 91))
        node['status']['conditions'][1]['status'] = 'Unknown'
        self.assertFalse(node_has_headroom('chat-a', node, metrics, sampled))
        node['status']['conditions'][1]['status'] = 'False'
        metrics['usage']['memory'] = '10Gi'
        self.assertFalse(node_has_headroom('chat-a', node, metrics, sampled))

    def test_iam_deadline_and_passive_presence(self):
        from manager_kubernetes import retained, Settings
        self.assertEqual(Settings().business_idle_seconds, 7200)
        with self.assertRaises(ValueError):
            Settings(business_idle_seconds=7201)
        record = {'work_touched': 0, 'touched': 1000, 'expires_at': 99999, 'clients': {'visible:qa': 10000}}
        self.assertTrue(retained(record, 8199, 5400, page_states=('visible:',)))
        self.assertFalse(retained(record, 8200, 5400, page_states=('visible:',)))
        self.assertEqual(record['touched'], 1000)

    def test_health_permissions_are_limited_to_named_reads(self):
        from k8s_worker_provider import KubernetesHTTPS, ProviderError
        transport = KubernetesHTTPS.__new__(KubernetesHTTPS)
        transport.namespace = 'chat-namespace'
        path = '/apis/metrics.k8s.io/v1beta1/nodes/chat-a'
        transport.health_paths = {path}
        transport.validate_path('GET', path)
        for method, candidate in [('GET', path.rsplit('/', 1)[0]), ('GET', path + '/status'),
                                  ('GET', path + '?limit=200'), ('DELETE', path), ('POST', path)]:
            with self.subTest(method=method, candidate=candidate), self.assertRaises(ProviderError):
                transport.validate_path(method, candidate)


class RetentionHealthTests(unittest.IsolatedAsyncioTestCase):
    async def test_transient_metric_failure_is_cached_and_cannot_extend_retention(self):
        provider = AsyncMock()
        provider.call.return_value = (503, {})
        cache = {}
        self.assertFalse(await memory_healthy(provider, cache, 'node'))
        self.assertFalse(await memory_healthy(provider, cache, 'node'))
        self.assertEqual(provider.call.await_count, 2)


if __name__ == '__main__':
    unittest.main()
