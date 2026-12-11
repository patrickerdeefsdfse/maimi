from dataclasses import replace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4
from cryptography.fernet import Fernet

from app import enterprise_connectors as connectors, builtin_skill_grants as grants
from app.desktop_auth import TrustedActor
from app.plugin_admin import BUILTINS, DEFAULT_GRANTS
from app.request_trace import current


class ReadonlyConnectorAccess(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.actor = TrustedActor('fixture-employee', 'fixture', 'fixture', (), 'fixture-session')
        self.service = connectors.ConnectorService.__new__(connectors.ConnectorService)
        self.service.store = AsyncMock()
        self.service.cipher = Fernet(Fernet.generate_key())
        self.fixture_key = 'synthetic-material-key'
        self.service.store.ew_binding.return_value = self.service.seal(self.actor.user_no,
            {'purpose':'ew-api-key','connector':'material-selection','key':self.fixture_key})
        self.body = connectors.InvokeRequest(connector='material-selection', action='categories', request_id=uuid4())

    def test_admin_registration_and_positive_grants(self):
        for key in grants.READONLY_GRANTS:
            self.assertIn(key, BUILTINS)
            self.assertNotIn(key, DEFAULT_GRANTS)
        cur = MagicMock()
        cur.fetchall.return_value = [{'plugin_key':'builtin:enterprise-knowledge'}]
        self.assertEqual(grants._granted_readonly_connectors(cur, self.actor.user_no), {'enterprise-knowledge'})
        sql, args = cur.execute.call_args.args
        self.assertIn('g.enabled AND p.enabled', sql)
        self.assertEqual(args[0], self.actor.user_no)
        self.assertIn(grants.READONLY_RUNNER, args)

    async def test_default_hidden_and_one_grant_visible(self):
        with patch.object(connectors, 'granted_readonly_connectors', side_effect=(set(), {'enterprise-knowledge'})):
            first = await self.service.catalog(self.actor)
            self.assertEqual([x['plugin_key'] for x in first['items']], ['web-search'])
            second = await self.service.catalog(self.actor)
        self.assertEqual([x['plugin_key'] for x in second['items']], ['web-search', 'enterprise-knowledge'])
        self.assertEqual({t['name'] for t in second['items'][1]['tools']},
                         {'search_kb','list_repos','list_write_targets','prepare_basic_document',
                          'prepare_insert_rows','prepare_blueprint'})

    async def test_denied_modes_and_revocation_without_upstream(self):
        with patch.object(connectors, 'granted_readonly_connectors', return_value=set()), patch.object(connectors.ew_readonly, 'invoke_ew', new_callable=AsyncMock) as upstream:
            for actor in (self.actor, replace(self.actor, network_mode='confidential'), replace(self.actor, task_network_mode='confidential')):
                with self.assertRaises(connectors.ConnectorFailure) as error:
                    await self.service.invoke(actor, self.body)
                self.assertEqual(error.exception.status,403)
            upstream.assert_not_awaited()

    async def test_catalog_reports_missing_setup_without_contacting_upstream(self):
        with patch.object(connectors, 'granted_readonly_connectors', return_value={'material-selection'}), \
             patch.dict('os.environ', MAIMI_EW_MATERIAL_ORIGIN=''), \
             patch.object(connectors.ew_readonly, '_pool', side_effect=AssertionError):
            row = (await self.service.catalog(self.actor))['items'][1]
            self.assertEqual(row['status'], 'not_configured')
            self.assertIn('只读接口或凭据', row['reason'])
            self.assertFalse(any(tool['available'] for tool in row['tools']))

    async def test_grant_store_failure_hides_only_optional_sources(self):
        with patch.object(connectors, 'granted_readonly_connectors', side_effect=RuntimeError):
            self.assertEqual([x['plugin_key'] for x in (await self.service.catalog(self.actor))['items']], ['web-search'])

    async def test_revocation_while_reading_discards_result(self):
        with patch.object(connectors, 'granted_readonly_connectors', side_effect=({'material-selection'}, set())), patch.object(connectors.ew_readonly, 'invoke_ew', new_callable=AsyncMock, return_value={'rows':[]}) as upstream:
            with self.assertRaises(connectors.ConnectorFailure) as error:
                await self.service.invoke(self.actor,self.body)
            self.assertEqual(error.exception.status,403)
            upstream.assert_awaited_once()

    async def test_validated_action_and_trace(self):
        validator = AsyncMock()
        trace = current.set('a' * 32)
        try:
            with patch.object(connectors, 'granted_readonly_connectors', return_value={'material-selection'}), patch.object(connectors.ew_readonly, 'invoke_ew', new_callable=AsyncMock, return_value={'rows':[]}) as upstream:
                result = await self.service.invoke(self.actor,self.body,actor_validator=validator)
                self.assertEqual(result,{'status':'completed','result':{'rows':[]}})
                upstream.assert_awaited_once_with('material-selection','categories',{},trace_id='a'*32,personal_key=self.fixture_key)
                validator.assert_awaited_once_with(self.actor)
                with self.assertRaises(connectors.ConnectorFailure):
                    await self.service.invoke(self.actor,self.body.model_copy(update={'action':'create_bom'}))
                upstream.assert_awaited_once()
        finally:
            current.reset(trace)
