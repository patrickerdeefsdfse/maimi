"""EW grants are opt-in, distinct and shared by both delivery channels."""
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import HTTPException
from app import builtin_skill_grants as grants, employee_self_check, ew_access
from app import plugin_admin as admin, plugin_batches as batches


SKILLS = {
    'material-selection', 'material-alternatives', 'datasheet-assistant', 'bom-draft',
    'bom-optimization', 'enterprise-knowledge', 'knowledge-authoring', 'ew-case-search',
    'component-compare', 'technical-research',
}
STAFF = ['M91000001', 'M91000002']
MANAGER = 'M91000003'


class EwDistribution(unittest.IsolatedAsyncioTestCase):
    def test_admin_inventory_defaults_to_unassigned_on_both_clients(self):
        self.assertEqual(grants.READONLY_CONNECTORS.keys(), SKILLS)
        self.assertEqual(ew_access.SCOPES.keys(), SKILLS)
        self.assertEqual(grants.READONLY_GRANTS, {'builtin:' + k: k for k in SKILLS})
        with patch.object(admin, '_connect') as connect:
            cur = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            cur.fetchall.return_value = []
            rows = {r['plugin_key']: r for r in admin.inventory(STAFF[0])}
            preview = {r['plugin_key']: r for r in admin.inventory(None, STAFF)}
        for plugin, skill in grants.READONLY_GRANTS.items():
            self.assertNotIn(plugin, admin.DEFAULT_GRANTS)
            row = rows[plugin]
            self.assertEqual((row['skill'], row['delivery']), (skill, 'bundled_skill'))
            self.assertEqual(row['skill_group'], 'EW')
            self.assertEqual(row['clients'], ['web', 'desktop'])
            self.assertFalse(row['effective'])
            self.assertEqual(preview[plugin]['grant_totals'], {'on': 0, 'off': 2, 'retained': 0})

    def test_batch_submit_deduplicates_employees_and_processes_all_keys(self):
        plugins = [{'plugin': key, 'version': admin.VERSION} for key in grants.READONLY_GRANTS]
        for enabled in (True, False):
            batch = batches.Batch(request_id=uuid4(), employees=[*STAFF, STAFF[0]],
                                  plugins=[*plugins, plugins[0]], enabled=enabled)
            with patch.object(batches, '_connect') as connect:
                cur = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
                job = dict.fromkeys(batches.JOB_FIELDS.split(','))
                job.update(enabled=enabled, pending=20, total=20)
                cur.fetchone.side_effect = [None, job]
                result = batches.create(MANAGER, batch)
            self.assertEqual(result['job']['status'], 'queued')
            job_args = cur.execute.call_args_list[-2].args[1]
            self.assertEqual(job_args[5:8], (enabled, 20, 20))
            _, employees, keys, versions = cur.execute.call_args.args[1]
            self.assertEqual(employees, STAFF)
            self.assertEqual(keys, sorted(grants.READONLY_GRANTS))
            self.assertEqual(versions, [admin.VERSION] * len(SKILLS))

    def test_worker_persists_and_audits_per_employee_grant_and_revocation(self):
        for plugin in grants.READONLY_GRANTS:
            for enabled in (True, False):
                conn = MagicMock()
                cur = conn.cursor.return_value.__enter__.return_value
                job = dict(id=uuid4(), actor=MANAGER, enabled=enabled, intent_at=None)
                item = dict(employee=STAFF[0], plugin=plugin, version=admin.VERSION)
                cur.fetchone.side_effect = [job, item, dict(enabled=True, state=None, kind=None),
                                            None if enabled else dict(enabled=True, decision_at=None)]
                with patch.object(admin, 'lock_role'), patch.object(admin, 'role_in_transaction',
                        return_value={'role':'manager'}), patch('app.plugin_distribution.event') as event:
                    self.assertTrue(batches.run_one(conn))
                statements = [call.args for call in cur.execute.call_args_list if len(call.args) == 2]
                catalog = next(args for sql, args in statements if 'INSERT INTO platform.enterprise_plugin_catalog' in sql)
                self.assertEqual(catalog, (plugin, admin.VERSION, admin.BUILTINS[plugin], grants.READONLY_RUNNER))
                grant = next(args for sql, args in statements if 'INSERT INTO platform.enterprise_plugin_grants' in sql)
                self.assertEqual(grant[:4], (plugin, admin.VERSION, STAFF[0], enabled))
                event.assert_called_once_with(cur, MANAGER, plugin, admin.VERSION,
                                              'grant' if enabled else 'revoke', employee=STAFF[0])

    def test_withdrawn_manager_cannot_complete_a_queued_assignment(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchone.side_effect = [dict(id=uuid4(), actor=MANAGER, enabled=True, intent_at=None),
                                    dict(employee=STAFF[0], plugin='builtin:knowledge-authoring', version=admin.VERSION)]
        with patch.object(admin, 'lock_role'), patch.object(admin, 'role_in_transaction',
                return_value={'role':'reader'}), patch.object(admin, 'change_in_transaction') as change:
            self.assertTrue(batches.run_one(conn))
            change.assert_not_called()
        self.assertEqual(cur.execute.call_args_list[-2].args[1][:2], ('failed', 'plugin_admin_required'))

    def test_readonly_has_no_authoring_or_sibling_grant_and_no_offline_access(self):
        with patch.object(grants, '_connect') as connect:
            cur = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            for key in sorted(SKILLS):
                # Each snapshot resolves bundled, connector and project grants in order.
                cur.fetchall.side_effect = [[], [{'plugin_key': 'builtin:' + key}], [], [], [], []]
                visible = grants.bundled_skills_for_workspace(STAFF[0], 'public')
                self.assertEqual(SKILLS.intersection(visible), {key})
                self.assertEqual(cur.execute.call_args.args[1][0], STAFF[0])
                revoked = grants.bundled_skills_for_workspace(STAFF[0], 'public')
                self.assertFalse(SKILLS.intersection(revoked))
            with self.assertRaises(HTTPException) as denied:
                grants.bundled_skills_for_workspace(STAFF[0], 'offline')
            self.assertEqual(denied.exception.status_code, 403)

    async def test_employee_check_matches_inventory_and_drops_unrelated_items(self):
        async def lookup_binding(owner, source):
            self.assertEqual(owner, STAFF[0])
            return 'synthetic-opaque-fixture' if source == 'material-selection' else None

        store = SimpleNamespace(ew_binding=AsyncMock(side_effect=lookup_binding))
        with patch.dict(os.environ, clear=True, MAIMI_DEPLOYMENT_MODE='production-ha',
                        MAIMI_EW_MATERIAL_ORIGIN='https://material.example.invalid',
                        MAIMI_EW_KB_ORIGIN='https://kb.example.invalid'), \
                patch.object(employee_self_check.cloud, 'actor_for', AsyncMock(return_value=SimpleNamespace(user_no=STAFF[0]))), \
                patch('app.enterprise_connectors.service', return_value=SimpleNamespace(store=store)), \
                patch.object(grants, 'granted_readonly_connectors', return_value=SKILLS | {'other'}) as lookup:
            response = await employee_self_check.employee_status(None, 'ew-skills')
        lookup.assert_called_once_with(STAFF[0])
        self.assertEqual(store.ew_binding.await_count, 2)
        payload = json.loads(response.body)
        self.assertEqual(payload['granted'], sorted(SKILLS))
        config = payload['configuration']
        self.assertEqual(config.keys(), SKILLS)
        self.assertEqual(config['material-selection']['status'], 'configured')
        self.assertEqual(config['technical-research']['status'], 'partial')
        self.assertEqual(config['technical-research']['sources'],
                         {'material-selection':'configured', 'enterprise-knowledge':'scope_required'})
        self.assertEqual(config['knowledge-authoring']['status'], 'not_configured')
        self.assertEqual(config['knowledge-authoring']['sources'], {'enterprise-knowledge':'binding_required'})
        self.assertNotIn(b'synthetic-opaque-fixture', response.body)
        self.assertNotIn(b'example.invalid', response.body)

    async def test_unassigned_skips_binding_and_errors_are_never_reflected(self):
        with patch('app.enterprise_connectors.service', side_effect=RuntimeError('internal-only')) as service:
            self.assertEqual(await employee_self_check.ew_configuration(STAFF[0], []), {})
            service.assert_not_called()
            result = await employee_self_check.ew_configuration(STAFF[0], ['bom-draft'])
        self.assertEqual(result, {'bom-draft': {'name': grants.READONLY_CONNECTORS['bom-draft'], 'status':'unknown'}})
