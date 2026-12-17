"""Staff HTML is an IAM-bound projection. It must never mount an administrative panel."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'gateway'))
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app import admin_console as console, plugin_admin
from app.observability import cluster_monitor


class EmployeeViews(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, MAIMI_DEPLOYMENT_MODE='production-ha'))
        self.employee = 'M00000001'
        self.user = {'user_no': self.employee, 'auth_provider': 'iam_direct'}
        self.caps = {'cluster_monitor': False, 'plugin_admin': False}
        self.roles = self.enterContext(patch.object(console, 'capabilities', return_value=self.caps))
        self.bundled = self.enterContext(patch.object(console, 'bundled_skills_for_workspace', return_value=[]))
        self.releases = self.enterContext(patch.object(console, 'list_for_employee', return_value=[]))
        app = FastAPI()

        @app.middleware('http')
        async def identity(request, next_handler):
            request.state.user = self.user
            return await next_handler(request)

        app.include_router(console.router)
        app.include_router(plugin_admin.router)
        cluster_monitor.install(app, {'MAIMI_CLUSTER_MONITOR_ENABLED': 'true', 'MAIMI_MONITOR_READ_USERS': ''})
        self.client = await self.enterAsyncContext(AsyncClient(transport=ASGITransport(app=app),
            base_url='https://test.invalid', headers={'Accept': 'text/html,application/xhtml+xml,*/*;q=0.8'}))

    async def test_iam_and_browser_navigation_only(self):
        path = '/maimi/admin/?view=skills'
        with patch.dict(os.environ, MAIMI_DEPLOYMENT_MODE='test'):
            self.assertEqual((await self.client.get(path)).status_code, 404)
        for user in [None, {'user_no': self.employee, 'auth_provider': 'legacy'}]:
            self.user = user
            self.assertEqual((await self.client.get(path)).status_code, 401)
        self.roles.assert_not_called()
        self.user = {'user_no': self.employee, 'auth_provider': 'iam_direct'}
        for headers in [{'Accept': value} for value in ('application/json', '*/*', 'text/html;q=0')] + [
                {'Sec-Fetch-Mode': 'cors'}, {'Authorization': 'Bearer fixture'}]:
            result = await self.client.get(path, headers=headers)
            self.assertEqual(result.status_code, 403)
            self.assertEqual(result.json(), {'detail': 'admin_access_required'})
        self.bundled.assert_not_called()
        self.releases.assert_not_called()

    async def test_skills_use_current_grants_not_installation_or_admin_inventory(self):
        self.bundled.return_value = ['meeting-documents', 'enterprise-knowledge', 'private-unknown']
        shared = {'plugin_key': 'private-key', 'name': '工具 <A>', 'version': '1.0.0',
                  'sha256': 'private-digest', 'description': '<script>alert(1)</script>',
                  'instructions': 'private-instructions', 'package_url': '/private-download'}
        desktop = {**shared, 'name': '制图', 'plugin_key': 'private-other', 'description': '查看图纸'}
        self.releases.side_effect = [[shared], [shared, desktop]]
        with patch.object(plugin_admin, 'inventory') as inventory:
            result = await self.client.get('/maimi/admin/?view=skills&employee=M00000002')
            inventory.assert_not_called()
        self.assertEqual(result.status_code, 200)
        self.roles.assert_called_once_with(self.employee)
        self.bundled.assert_called_once_with(self.employee, 'public')
        self.assertEqual(self.releases.call_args_list, [call(self.employee, 'web'), call(self.employee, 'desktop')])
        self.assertEqual(result.text.count('工具 &lt;A&gt;'), 1)
        for expected in ['会议文档', '企业知识库检索', '制图', '网页版、Windows 版',
                         '&lt;script&gt;', '是否已安装或同步']:
            self.assertIn(expected, result.text)
        for forbidden in ['private-', 'M0000000', '<script>', '销售订单审核', '基础设施监控',
                          '/v1/plugin-admin', '/maimi/plugins/assets/', 'admin.js']:
            self.assertNotIn(forbidden, result.text)

    async def test_empty_partial_and_unavailable_are_distinct(self):
        path = '/maimi/admin/?view=skills'
        self.assertIn('还没有获授权', (await self.client.get(path)).text)
        self.bundled.return_value = ['company-ppt-template']
        self.releases.side_effect = TimeoutError('private-error')
        result = await self.client.get(path)
        self.assertIn('公司演示文稿模板', result.text)
        self.assertIn('暂时无法读取', result.text)
        self.assertNotIn('还没有获授权', result.text)
        self.assertNotIn('private-error', result.text)
        self.roles.side_effect = RuntimeError('private-error')
        result = await self.client.get(path)
        self.assertEqual(result.status_code, 503)
        self.assertIn('暂时无法核对权限', result.text)
        self.assertNotIn('private-error', result.text)
        self.assertNotIn('admin.js', result.text)

    async def test_browser_pages_preserve_headers_and_admin_gates(self):
        for query, code in (('?view=monitor', 200), ('?view=skills', 200), ('', 403),
                            ('?view=logs', 403), ('?view=system', 403)):
            url = '/maimi/admin/' + query
            result = await self.client.get(url)
            head = await self.client.head(url)
            self.assertEqual(result.status_code, code)
            self.assertEqual(head.status_code, code)
            self.assertFalse(head.content)
            self.assertEqual(int(head.headers['content-length']), len(result.content))
            self.assertIn('private, no-store', result.headers['cache-control'])
            self.assertIn('Cookie', result.headers['vary'])
            self.assertIn("frame-ancestors 'none'", result.headers['content-security-policy'])
            self.assertIn('href="/maimi/"', result.text)
            self.assertIn('/maimi/admin/assets/admin.css?v=', result.text)
            self.assertNotIn('admin.js', result.text)
            self.assertNotIn('/maimi/monitor/assets/', result.text)
            self.assertNotIn('data-monitor=', result.text)
            if code == 403:
                self.assertIn('仅向管理员开放', result.text)

    async def test_partial_admin_keeps_existing_privileged_panel_only(self):
        for view, cap in (('monitor', 'cluster_monitor'), ('skills', 'plugin_admin')):
            self.caps.update(cluster_monitor=cap == 'cluster_monitor', plugin_admin=cap == 'plugin_admin')
            admin = await self.client.get('/maimi/admin/?view=' + view)
            self.assertIn('/maimi/admin/assets/admin.js?v=', admin.text)
            other = 'skills' if view == 'monitor' else 'monitor'
            url = '/maimi/admin/?view=' + other
            staff = await self.client.get(url)
            self.assertEqual(staff.status_code, 200)
            self.assertIn('class="employee-view"', staff.text)
            self.assertNotIn('admin.js', staff.text)
            self.assertEqual((await self.client.get(url, headers={'Accept': 'application/json'})).status_code, 403)

    async def test_monitor_reads_only_overview_and_self_checks(self):
        page = await self.client.get('/maimi/admin/?view=monitor')
        self.assertIn('id="service-overview"', page.text)
        self.assertIn('/maimi/download?view=check-js', page.text)
        self.bundled.assert_not_called()
        self.releases.assert_not_called()
        js = (console.DIR.parent / 'employee_help_assets' / 'check.js').read_text('utf-8')
        self.assertIn('/v1/developer-monitor/overview', js)
        self.assertIn('/v1/personal-cloud/self-check/', js)
        for forbidden in ('/developer-monitor/cluster', '/developer-monitor/history', '/plugin-admin/', '/personal-cloud/open'):
            self.assertNotIn(forbidden, js + page.text)
        with patch.object(cluster_monitor, 'actual_iam', AsyncMock(return_value=self.employee)), \
             patch.object(cluster_monitor, 'report', AsyncMock()) as report, \
             patch.object(plugin_admin, 'lookup_role', return_value={'role': 'reader'}):
            for path in ('/v1/developer-monitor/cluster', '/v1/developer-monitor/history/day',
                         '/v1/plugin-admin/catalog?employee=M00000002'):
                self.assertEqual((await self.client.get(path)).status_code, 403)
            report.assert_not_awaited()
