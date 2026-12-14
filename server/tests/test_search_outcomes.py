"""Exercise the fixed search budget and terminal logs entirely in-process."""
import json
import logging
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from app import connector_official_search as managed
from app import personal_search as native
from app.desktop_auth import TrustedActor


def response(*errors, sources=True):
    blocks = []
    if sources:
        blocks.append({'type': 'web_search_tool_result', 'content': [
            {'type': 'web_search_result', 'url': 'https://example.org/private-canary',
             'title': 'private-canary'}]})
    for error in errors:
        content = {'type': 'web_search_tool_result_error', 'error_code': error} if error else None
        blocks.append({'type': 'web_search_tool_result', 'content': content})
    return {'content': blocks}


class SearchOutcomeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.actor = TrustedActor('private-canary', 'fixture', 'fixture', (), 'private-canary')
        self.validate = AsyncMock(return_value=self.actor)
        self.bing = AsyncMock(return_value={'sources': [{'url': 'https://example.org/backup'}]})
        self.broker = SimpleNamespace(
            base_url='https://search.invalid',
            credential=AsyncMock(return_value=(None, SimpleNamespace(
                api_key='private-canary', expires_at=time.time() + 300))),
            catalog=lambda _: [SimpleNamespace(code=native.SEARCH_MODEL)])

    def markers(self, records):
        logs = [(record.levelname, record.getMessage()) for record in records
                if record.getMessage().startswith('MEGMEET_')]
        self.assertNotIn('private-canary', str(logs))
        return logs

    async def run_search(self, payload, status=200):
        calls = []

        def transport(request):
            calls.append(json.loads(request.content)['tools'][0]['max_uses'])
            return httpx.Response(status, json=payload)

        service = managed.ManagedSearch(transport=httpx.MockTransport(transport),
                                        broker_factory=lambda: self.broker, bing=self.bing)
        with self.assertLogs(level=logging.INFO) as logs:
            self.logged = logs
            result = await service.run(self.actor, {'query': 'private-canary', 'count': 3},
                                       actor_validator=self.validate)
        self.assertEqual(calls, [1])
        return result, self.markers(logs.records)

    async def test_single_budget_with_sources(self):
        result, logs = await self.run_search(response('max_uses_exceeded'))
        self.bing.assert_not_awaited()
        self.assertTrue(result['truncated'])
        self.assertEqual(result['search_warnings'], ['TOOL_LIMIT'])
        self.assertIn('次数上限', result['search_notice'])
        self.assertEqual(len(result['sources']), 1)
        self.assertEqual(logs, [('INFO', 'MEGMEET_MANAGED_SEARCH provider=deepseek-official '
                               'code=NONE upstream_status=200 reason=NATIVE_PARTIAL_RESULT '
                               'warnings=TOOL_LIMIT sources=1')])

    async def test_full_sources(self):
        result, logs = await self.run_search(response())
        self.assertFalse(result['truncated'])
        self.assertEqual(result['search_warnings'], [])
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0][0], 'INFO')
        self.assertIn('upstream_status=200 reason=NATIVE_RESULT warnings=NONE', logs[0][1])

    async def test_real_partial_faults_remain_visible(self):
        for error, reason in [('too_many_requests', 'TOOL_RATE_LIMIT'),
                              ('unavailable', 'TOOL_UNAVAILABLE'), (None, 'SOURCE_PAYLOAD_MISSING')]:
            with self.subTest(error=error):
                result, logs = await self.run_search(response('max_uses_exceeded', error))
                self.assertTrue(result['truncated'])
                self.assertIn(reason, result['search_warnings'])
                self.assertEqual(len(logs), 1)
                self.assertEqual(logs[0][0], 'WARNING')
                self.assertIn(reason, logs[0][1])
                self.assertNotIn('次数上限', result['search_notice'])
        self.bing.assert_not_awaited()

    async def test_no_usable_sources_still_warn_and_fall_back(self):
        for error, reason, code in [('max_uses_exceeded', 'TOOL_LIMIT', 'SEARCH_NO_RESULT'),
                                    ('too_many_requests', 'TOOL_RATE_LIMIT', 'SEARCH_BUSY'),
                                    ('private-canary', 'TOOL_UNKNOWN_ERROR', 'SEARCH_RESPONSE_INVALID'),
                                    (None, 'SOURCE_PAYLOAD_MISSING', 'SEARCH_NO_RESULT')]:
            with self.subTest(error=error):
                result, logs = await self.run_search(response(error, sources=False))
                self.assertEqual(result['search_provider'], 'bing')
                self.assertEqual(result['fallback_reason'], code)
                self.assertTrue(any(level == 'WARNING' and reason in msg for level, msg in logs))
                self.assertTrue(any('code=' + code + ' upstream_status=200' in msg for _, msg in logs))

    async def test_http_rate_limit(self):
        result, logs = await self.run_search({'error': {'message': 'private-canary'}}, 429)
        self.assertEqual(result['fallback_reason'], 'SEARCH_BUSY')
        self.assertTrue(any(level == 'WARNING' and 'upstream_status=429' in msg for level, msg in logs))
        self.assertFalse(any('TOOL_LIMIT' in msg for _, msg in logs))

    async def test_revoked_at_final_check(self):
        self.validate.side_effect = [self.actor] * 4 + [None]
        with self.assertRaises(native.SearchFailure) as caught:
            await self.run_search(response('max_uses_exceeded'))
        self.assertEqual(caught.exception.code, 'SEARCH_SCOPE_REVOKED')
        self.assertEqual(self.markers(self.logged.records), [])
        self.bing.assert_not_awaited()

    async def test_native_terminal_projection(self):
        receive = AsyncMock(return_value={'type': 'http.request', 'body': b'{}'})
        request = native.Request({'type': 'http', 'method': 'POST', 'path': native.PREFIX + 'messages',
                                  'headers': [], 'query_string': b''}, receive)
        with self.assertLogs(level=logging.INFO) as logs, patch.object(native, 'service') as service:
            projected = native.safe_response(response('max_uses_exceeded'))
            service.return_value.dispatch = AsyncMock(return_value=projected)
            result = await native.search(request, 'messages')
        self.assertEqual(result.status_code, 200)
        self.assertTrue(json.loads(result.body)['search_partial'])
        self.assertEqual(self.markers(logs.records), [
            ('INFO', 'MEGMEET_OFFICIAL_SEARCH code=NONE upstream_status=200 '
             'reason=NATIVE_PARTIAL_RESULT warnings=TOOL_LIMIT sources=1')])
