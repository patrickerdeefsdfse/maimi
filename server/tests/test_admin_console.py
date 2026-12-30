"""Unified console must gate direct links as strictly as its sidebar."""
import os
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'gateway'))
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from app import admin_console, plugin_admin
from app.observability import cluster_monitor


def fixture_employee(number):
    return f'M{number:08d}'


class Sidebar(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tabs = set()

    def handle_starttag(self, tag, attrs):
        if tag == 'a' and 'data-tab' in dict(attrs):
            self.tabs.add(dict(attrs)['data-tab'])


class AdminViews(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = patch.dict(os.environ, {'MAIMI_DEPLOYMENT_MODE':'production-ha'})
        self.config.start()
        self.addCleanup(self.config.stop)
        self.app = FastAPI()
        self.identity = fixture_employee(1)
        self.caps = {'plugin_admin': False, 'cluster_monitor': False}
        self.role = patch.object(admin_console, 'capabilities', side_effect=lambda _: self.caps)
        self.role.start()
        self.addCleanup(self.role.stop)
        @self.app.middleware('http')
        async def iam(request, next_handler):
            if self.identity:
                request.state.user = {'user_no':self.identity, 'auth_provider':'iam_direct'}
            return await next_handler(request)
        self.app.include_router(admin_console.router)
        self.app.include_router(plugin_admin.router)
        cluster_monitor.install(self.app, {'MAIMI_CLUSTER_MONITOR_ENABLED':'true'})

    async def fetch(self, path, method='GET'):
        async with AsyncClient(transport=ASGITransport(app=self.app), base_url='https://test.invalid') as client:
            return await client.request(method, path)

    async def test_old_bookmarks_redirect_without_query_forwarding(self):
        for old, view in (('plugins','skills'), ('monitor','monitor')):
            result = await self.fetch(f'/maimi/{old}/?value=discard')
            self.assertEqual(result.status_code, 307)
            self.assertEqual(result.headers['location'], '/maimi/admin/?view=' + view)

    async def test_only_current_roles_get_their_tabs_and_log_streams(self):
        for skills, monitor in ((False,False), (True,False), (False,True), (True,True)):
            with self.subTest(skills=skills, monitor=monitor):
                self.caps.update(plugin_admin=skills, cluster_monitor=monitor)
                result = await self.fetch('/maimi/admin/?view=logs')
                if not any(self.caps.values()):
                    self.assertEqual(result.status_code, 403)
                    continue
                self.assertEqual(result.status_code, 200)
                sidebar = Sidebar()
                sidebar.feed(result.text)
                expected = {'logs','system','mcp'} | ({'skills'} if skills else set()) | ({'monitor'} if monitor else set())
                self.assertEqual(sidebar.tabs, expected)
                self.assertEqual('value="audit"' in result.text, skills)
                self.assertEqual('value="events"' in result.text, monitor)
                for name in ('skills','monitor'):
                    direct = await self.fetch('/maimi/admin/?view=' + name)
                    self.assertEqual(direct.status_code, 200 if name in expected else 403)
                    if direct.status_code == 200:
                        self.assertIn('no-store', direct.headers['cache-control'])
                        self.assertNotIn('<iframe', direct.text)

    async def test_role_directory_is_owner_only_and_rejects_invalid_cursors(self):
        with patch.object(plugin_admin, 'OWNER', fixture_employee(2)), patch.object(plugin_admin, '_connect') as db:
            for user, expected in ((None,401), (fixture_employee(1),403)):
                self.identity = user
                self.assertEqual((await self.fetch('/v1/plugin-admin/roles')).status_code, expected)
            self.identity = fixture_employee(2)
            for suffix in ('?limit=0','?limit=101','?after=other'):
                self.assertEqual((await self.fetch('/v1/plugin-admin/roles'+suffix)).status_code, 422)
            db.assert_not_called()
            cur = db.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            cur.fetchall.return_value = [{'employee':self.identity,'id':None,'status':None},
                                         {'employee':fixture_employee(3),'id':3,'status':'granted'}]
            result = await self.fetch('/v1/plugin-admin/roles?limit=1')
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()['items'],[{'employee':self.identity,'role':'owner','revision':0,'source':'owner'}])
            self.assertEqual(result.json()['next_after'], self.identity)

    async def test_session_and_head(self):
        self.caps.update(plugin_admin=True)
        full = await self.fetch('/maimi/admin/')
        head = await self.fetch('/maimi/admin/', 'HEAD')
        self.assertEqual(full.status_code, 200)
        self.assertEqual(head.status_code, 200)
        self.assertEqual(head.headers['content-length'], str(len(full.content)))
        self.assertFalse(head.content)
        for asset in ('/maimi/admin/assets/admin.css','/maimi/admin/assets/admin.js',
                      '/maimi/plugins/assets/workbench.css','/maimi/monitor/assets/app.js'):
            get = await self.fetch(asset)
            head_asset = await self.fetch(asset, 'HEAD')
            self.assertEqual(head_asset.status_code, 200)
            self.assertEqual(get.headers['content-length'], head_asset.headers['content-length'])
            self.assertEqual(get.headers['etag'], head_asset.headers['etag'])
            self.assertEqual(get.headers.get('content-encoding'), head_asset.headers.get('content-encoding'))
            self.assertEqual(get.headers['vary'], head_asset.headers['vary'])
            self.assertFalse(head_asset.content)
        self.identity = None
        self.assertEqual((await self.fetch('/maimi/admin/?view=skills')).status_code, 401)

