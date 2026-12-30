"""Offline coverage for per-login Flash defaults and exact-ID request routing."""
import json
from types import SimpleNamespace
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx

from app import personal_cloud as cloud
from app import personal_cloud_web as web
from app import personal_model_proxy as proxy
from app import personal_search as search
from app.desktop_auth import TrustedActor
from app.host_catalog import manager_catalog


COMPANY = 'deepseek-v4.1-flash'
ROLLING = 'deepseek-flash'
DATED = 'deepseek-v4.1-flash-1214'
LABEL = 'DeepSeek V4.1 Flash 1214'


def grant(code, name=None, modes=('text',)):
    return {'model_code': code, 'model_name': name or code, 'inputModalities': list(modes)}


class LoginCatalog(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.actor = TrustedActor('fixture', 'account', 'display', (), 'session')
        self.check = AsyncMock(return_value=self.actor)
        self.calls = []

    def broker(self, *rows):
        # Include the encrypted-session schema round trip, without any real login.
        models = proxy._catalog([item.stored() for item in proxy._tokenkey_catalog(list(rows))])
        credential = proxy.PersonalCredential(self.actor.user_no, 'fixture', time.time() + 60, models)
        provider = SimpleNamespace(resolve=AsyncMock(return_value=credential))

        def upstream(request):
            body = json.loads(request.content)
            self.calls.append(body)
            if request.url.path.endswith('/messages'):
                return httpx.Response(200, json={'content': [{
                    'type': 'web_search_tool_result', 'content': [{
                        'type': 'web_search_result', 'url': 'https://example.org/', 'title': 'Example'}]}]})
            return httpx.Response(200, json={'model': body['model'], 'choices': []})

        return proxy.PersonalModelBroker(provider, 'https://example.invalid/v1',
                                         httpx.MockTransport(upstream), self.check)

    async def test_default_is_an_exact_grant_on_desktop_web_and_manager(self):
        for rows, preferred in (
            ([grant('other'), grant(ROLLING)], ROLLING),
            ([grant(ROLLING), grant(COMPANY)], COMPANY),
            ([grant(COMPANY), grant(ROLLING), grant(DATED)], DATED),
            ([grant('deepseek-v4.1-flash-261214'), grant('deepseek-v4.1-flash-20261214'), grant(DATED)], DATED),
            ([grant(COMPANY), grant('company-flash', LABEL)], 'company-flash'),
            ([grant(COMPANY), grant('DeepSeek-V4.1-Flash-261214')], 'DeepSeek-V4.1-Flash-261214'),
            ([grant(COMPANY), grant(DATED, modes=('image',))], COMPANY),
            ([grant(DATED), grant(DATED, modes=('image',))], None),
            ([grant(DATED + '-unrelated'), grant('other', LABEL + ' preview')], None),
            ([], None),
        ):
            with self.subTest(preferred=preferred):
                broker = self.broker(*rows)
                catalog = await proxy.web_models(broker, self.actor)
                host = manager_catalog(catalog)
                self.assertEqual(proxy.public_default(catalog), preferred)
                self.assertEqual(host['default_model'], preferred or
                                 (host['data'][0]['id'] if host['data'] else None))
                with patch.object(proxy, 'require_trusted_actor', self.check), \
                     patch.object(cloud, 'actor_for', self.check), \
                     patch.object(proxy, 'get_broker', return_value=broker):
                    desktop = json.loads((await proxy.models(None)).body)
                    visible = json.loads((await web.models(SimpleNamespace(method='GET'), '')).body)
                self.assertEqual(desktop['default_model'], preferred)
                self.assertEqual(visible['defaultModel'], preferred)
                self.assertEqual(visible['preferredAvailable'], preferred is not None)
                self.assertEqual([m['id'] for m in visible['models']], [m['id'] for m in host['data']])
        self.assertEqual(self.calls, [])

    async def test_explicit_model_and_parallel_tool_protocol_are_preserved(self):
        broker = self.broker(grant(COMPANY), grant(DATED))
        for code in (COMPANY, DATED):
            body = {'model': code, 'messages': [{'role': 'user', 'content': 'test'}],
                    'parallel_tool_calls': True, 'tools': [{'type': 'function',
                                      'function': {'name': 'lookup', 'parameters': {'type': 'object'}}}]}
            with patch.object(proxy.metering, 'model', return_value=None):
                reply = await broker.complete(self.actor, body)
            self.assertEqual(reply['model'], code)
            self.assertEqual(self.calls[-1], {**body, 'stream': False})

    async def test_image_admission_is_consistent_on_desktop_and_web(self):
        body = {'model': DATED, 'messages': [{'role': 'user', 'content': [
            {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,aW1hZ2U='}}]}]}
        for web in (False, True):
            with patch.object(proxy.metering, 'model', return_value=None):
                before = len(self.calls)
                with self.assertRaises(proxy.IAMFailure) as denied:
                    await self.broker(grant(DATED)).complete(self.actor, body, web=web)
                self.assertEqual(str(denied.exception), 'personal_model_image_not_supported')
                self.assertEqual(len(self.calls), before)
                legacy = {'model_code': DATED, 'model_name': LABEL}
                for row in (legacy, grant(DATED, modes=('text', 'image'))):
                    response = await self.broker(row).complete(self.actor, body, web=web)
                    self.assertEqual(response['model'], DATED)
                    self.assertEqual(self.calls[-1]['messages'], body['messages'])
                self.assertEqual(len(self.calls), before + 2)

    async def test_no_cross_session_grant_or_substitution(self):
        first = await self.broker(grant(DATED)).models(self.actor)
        self.assertEqual(first['default_model'], DATED)
        second = self.broker(grant(COMPANY))
        with self.assertRaises(proxy.IAMFailure) as error:
            await second.complete(self.actor, {'model': DATED, 'messages': [{'role': 'user'}]})
        self.assertEqual(str(error.exception), 'personal_model_not_authorized')
        self.assertEqual(self.calls, [])

    async def test_refresh_rechecks_identity_and_uses_the_current_catalog(self):
        request = SimpleNamespace(method='POST')
        manager = AsyncMock()
        with patch.object(cloud, 'actor_for', self.check), \
             patch.object(cloud, 'ensure_personal_workspace'), \
             patch.object(cloud, 'owner_key', return_value='owner'), \
             patch.object(cloud, 'issue_lease', AsyncMock(return_value=('lease', time.time() + 60))), \
             patch.object(cloud, 'manager', manager), \
             patch.object(proxy, 'get_broker', return_value=self.broker(grant(COMPANY), grant(DATED))):
            refreshed = json.loads((await web.models(request, '/refresh')).body)
            self.assertEqual(refreshed['defaultModel'], DATED)
            self.assertTrue(refreshed['preferredAvailable'])
            self.assertFalse(refreshed['native_reload_required'])
            self.assertEqual(manager.await_args.args[2]['catalog']['default_model'], DATED)
            self.check.assert_awaited()
        self.assertEqual(self.calls, [])

    async def test_revision_uses_upstream_response_not_request_alias(self):
        broker = self.broker(grant(ROLLING))
        broker.transport = httpx.MockTransport(lambda request: httpx.Response(200, json={
            'model': DATED, 'choices': [{'message': {'content': 'sample'}}]}))
        meter = Mock(sent_at=None)
        with patch.object(proxy.metering, 'model', return_value=meter):
            await broker.complete(self.actor, {'model': ROLLING, 'messages': [{'role': 'user'}]})
        meter.observe_response.assert_called_once_with(DATED)
        self.assertEqual(meter.mock_calls[0][0], 'observe_response')
        self.assertEqual(meter.mock_calls[1][0], 'finish')

    async def test_search_wire_is_fixed_and_uses_only_explicit_grants(self):
        body = {'model': COMPANY, 'max_tokens': 2048,
                'messages': [{'role': 'user', 'content': [{'type': 'text',
                              'text': search.QUERY_PREFIX + 'test'}]}],
                'tools': [{'type': 'web_search_20250305', 'name': 'web_search', 'max_uses': 1}]}
        for rows, expected in (([grant(COMPANY), grant(DATED)], COMPANY),
                               ([grant(ROLLING)], ROLLING), ([grant(DATED)], DATED),
                               ([grant(search.LEGACY_SEARCH_MODEL)], None),
                               ([grant('other', LABEL)], None), ([], None)):
            with self.subTest(expected=expected):
                self.calls.clear()
                broker = self.broker(*rows)
                op = search.official_messages(self.actor, body, actor_validator=self.check,
                                              broker_factory=lambda: broker, transport=broker.transport)
                if expected:
                    await op
                    self.assertEqual(self.calls, [{**body, 'model': expected}])
                else:
                    with self.assertRaises(search.SearchFailure) as error:
                        await op
                    self.assertEqual(error.exception.code, 'SEARCH_MODEL_UNAVAILABLE_FOR_ACCOUNT')
                    self.assertEqual(self.calls, [])
                self.assertEqual(body['model'], COMPANY)
        with self.assertRaises(search.SearchFailure):
            search.validate_search({**body, 'model': DATED})
