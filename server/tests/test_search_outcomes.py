"""Exercise the fixed search budget and terminal logs entirely in-process."""
import json
import logging
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx

from app import connector_official_search as managed
from app import personal_search as native
from app.desktop_auth import TrustedActor
from app.enterprise_connectors import ConnectorFailure, ConnectorService, InvokeRequest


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
            calls.append((request.method, str(request.url), json.loads(request.content)['tools'][0]['max_uses']))
            if isinstance(payload, Exception):
                raise payload
            return httpx.Response(status, json=payload)

        service = managed.ManagedSearch(transport=httpx.MockTransport(transport),
                                        broker_factory=lambda: self.broker)
        try:
            with self.assertLogs(level=logging.INFO) as logs:
                result = await service.run(self.actor, {'query': 'private-canary', 'count': 3},
                                           actor_validator=self.validate)
        finally:
            self.assertEqual(calls, [('POST', 'https://search.invalid/messages', 1)])
            self.logged = self.markers(logs.records)
        return result, self.logged

    async def test_single_budget_with_sources(self):
        result, logs = await self.run_search(response('max_uses_exceeded'))
        self.assertEqual(result['search_provider'], 'deepseek-official')
        self.assertTrue(result['truncated'])
        self.assertEqual(result['search_warnings'], ['TOOL_LIMIT'])
        self.assertIn('次数上限', result['search_notice'])
        self.assertEqual(len(result['sources']), 1)
        self.assertEqual(logs, [('INFO', 'MEGMEET_MANAGED_SEARCH provider=deepseek-official '
                               'code=NONE upstream_status=200 reason=NATIVE_PARTIAL_RESULT '
                               'warnings=TOOL_LIMIT sources=1')])

    async def test_full_sources(self):
        result, logs = await self.run_search(response())
        self.assertEqual(set(result), {'query', 'sources', 'truncated', 'untrusted_external_content',
                                       'search_provider', 'search_warnings', 'search_notice'})
        self.assertEqual(result['search_provider'], 'deepseek-official')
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

    async def test_no_usable_sources_preserve_official_failure(self):
        for error, reason, code, status in [('max_uses_exceeded', 'TOOL_LIMIT', 'SEARCH_NO_RESULT', 502),
                                            ('too_many_requests', 'TOOL_RATE_LIMIT', 'SEARCH_BUSY', 429),
                                            ('unavailable', 'TOOL_UNAVAILABLE', 'SEARCH_UPSTREAM_UNAVAILABLE', 502),
                                            ('private-canary', 'TOOL_UNKNOWN_ERROR', 'SEARCH_RESPONSE_INVALID', 502),
                                            (None, 'SOURCE_PAYLOAD_MISSING', 'SEARCH_NO_RESULT', 502)]:
            with self.subTest(error=error):
                with self.assertRaises(native.SearchFailure) as caught:
                    await self.run_search(response(error, sources=False))
                exc = caught.exception
                self.assertEqual((exc.code, exc.status, exc.upstream_status), (code, status, 200))
                self.assertTrue(any(level == 'WARNING' and reason in msg for level, msg in self.logged))
                self.assertIn(('WARNING', 'MEGMEET_MANAGED_SEARCH provider=deepseek-official '
                               f'code={code} upstream_status=200'), self.logged)

    async def test_http_errors_are_terminal(self):
        for upstream, code, status in [(403, 'SEARCH_AUTH_REQUIRED', 401),
                                       (422, 'SEARCH_UPSTREAM_UNSUPPORTED', 502),
                                       (429, 'SEARCH_BUSY', 429),
                                       (503, 'SEARCH_UPSTREAM_UNAVAILABLE', 502)]:
            with self.subTest(upstream=upstream):
                with self.assertRaises(native.SearchFailure) as caught:
                    await self.run_search({'error': {'message': 'private-canary'}}, upstream)
                exc = caught.exception
                self.assertEqual((exc.code, exc.status, exc.upstream_status), (code, status, upstream))
                self.assertIn(('WARNING', 'MEGMEET_MANAGED_SEARCH provider=deepseek-official '
                               f'code={code} upstream_status={upstream}'), self.logged)
                self.assertFalse(any('TOOL_LIMIT' in msg for _, msg in self.logged))

    async def test_transport_errors_are_terminal(self):
        for error, code, status in [(httpx.ReadTimeout, 'SEARCH_TIMEOUT', 504),
                                    (httpx.ConnectError, 'SEARCH_UPSTREAM_UNAVAILABLE', 502)]:
            with self.subTest(error=error):
                with self.assertRaises(native.SearchFailure) as caught:
                    await self.run_search(error('private-canary'))
                self.assertEqual((caught.exception.code, caught.exception.status), (code, status))

    async def test_connector_default_and_explicit_page_reader(self):
        reader = AsyncMock(return_value={'text': 'page'})
        data = response()
        data['content'][0]['content'] = [{'type': 'web_search_result', 'url': f'https://example.org/{i}'}
                                         for i in range(6)]
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=data))
        service = ConnectorService(SimpleNamespace(budget=AsyncMock()), None, transport, reader)
        service.managed_search.broker_factory = lambda: self.broker
        request = InvokeRequest(connector='web-search', action='web_search',
                                arguments={'query': 'private-canary'}, request_id=uuid4())
        result = await service.invoke(self.actor, request, actor_validator=self.validate)
        self.assertEqual(len(result['result']['sources']), 5)
        self.assertTrue(result['result']['truncated'])
        self.broker.catalog = lambda _: []
        with self.assertLogs(level=logging.WARNING), self.assertRaises(ConnectorFailure) as caught:
            await service.invoke(self.actor, request, actor_validator=self.validate)
        self.assertEqual((caught.exception.code, caught.exception.status), ('SEARCH_MODEL_UNAVAILABLE_FOR_ACCOUNT', 503))
        reader.assert_not_awaited()
        url = 'https://example.org/page'
        await service.invoke(self.actor, InvokeRequest(connector='web-search', action='web_read',
                             arguments={'url': url}, request_id=uuid4()), actor_validator=self.validate)
        reader.assert_awaited_once_with(url)

    async def test_revoked_at_final_check(self):
        self.validate.side_effect = [self.actor] * 4 + [None]
        with self.assertRaises(native.SearchFailure) as caught:
            await self.run_search(response('max_uses_exceeded'))
        self.assertEqual(caught.exception.code, 'SEARCH_SCOPE_REVOKED')
        self.assertEqual(self.logged, [])

    async def test_only_messages_route_and_payload_are_accepted(self):
        path = '/internal/personal-cloud/search/messages'
        self.assertEqual(native.INTERNAL_PATHS, {path})
        self.assertEqual([(route.path, route.methods) for route in native.router.routes], [(path, {'POST'})])
        authority = SimpleNamespace(inspect=AsyncMock())
        service = native.PersonalSearch(authority=authority)
        with self.assertRaises(native.SearchFailure) as caught:
            await service.dispatch('lease', {'native_session_id': 'session', 'invocation_id': 'invocation',
                                             'body': {'query': 'private-canary', 'count': 3}})
        self.assertEqual(caught.exception.code, 'SEARCH_REQUEST_INVALID')
        authority.inspect.assert_not_awaited()

    async def test_native_terminal_projection(self):
        receive = AsyncMock(return_value={'type': 'http.request', 'body': b'{}'})
        request = native.Request({'type': 'http', 'method': 'POST', 'path': native.MESSAGES_PATH,
                                  'headers': [], 'query_string': b''}, receive)
        with self.assertLogs(level=logging.INFO) as logs, patch.object(native, 'service') as service:
            projected = native.safe_response(response('max_uses_exceeded'))
            service.return_value.dispatch = AsyncMock(return_value=projected)
            result = await native.search(request)
        self.assertEqual(result.status_code, 200)
        self.assertTrue(json.loads(result.body)['search_partial'])
        self.assertEqual(self.markers(logs.records), [
            ('INFO', 'MEGMEET_OFFICIAL_SEARCH code=NONE upstream_status=200 '
             'reason=NATIVE_PARTIAL_RESULT warnings=TOOL_LIMIT sources=1')])
