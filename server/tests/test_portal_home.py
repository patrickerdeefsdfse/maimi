"""Keep the public portal independent from the signed-in DSH workspace."""
import hashlib
import os
import re
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'gateway'))
from app import auth_middleware, cosmic_entry, production_landing


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.targets = set()
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.targets.add(dict(attrs).get('href'))


class PortalHome(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        config = patch.dict(os.environ, {
            'AUTH_MODE': 'iam_direct',
            'MAIMI_DEPLOYMENT_MODE': 'production-ha',
            'MAIMI_EW_KB_ORIGIN': 'http://internal-service.invalid:8002',
        })
        config.start()
        self.addCleanup(config.stop)
        os.environ.pop('MAIMI_EW_PORTAL_URL', None)
        auth = patch.object(auth_middleware, 'authenticate_request', AsyncMock(return_value=None))
        self.auth = auth.start()
        self.addCleanup(auth.stop)
        app = FastAPI()
        app.add_middleware(auth_middleware.PlatformAuthMiddleware)
        app.include_router(cosmic_entry.router)
        app.include_router(production_landing.router)
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url='https://portal.invalid',
                                  headers={'accept': 'text/html', 'accept-encoding': 'identity'})
        self.addAsyncCleanup(self.client.aclose)

    async def test_anonymous_home_preserves_explicit_workspace_entry(self):
        for path in ('/', '/maimi', '/maimi/'):
            with self.subTest(path=path):
                get = await self.client.get(path)
                head = await self.client.head(path)
                self.assertEqual(get.status_code, 200)
                self.assertEqual(head.status_code, 200)
                self.assertFalse(head.content)
                self.assertEqual(head.headers['content-length'], str(len(get.content)))
                self.assertIn('text/html', get.headers['content-type'])
                self.assertNotIn('set-cookie', get.headers)
                self.assertIn('知识库', get.text)
                self.assertIn('未配置', get.text)
                self.assertNotIn('internal-service.invalid', get.text)
                links = Links(get.text).targets
                self.assertTrue({'/maimi/web/', '/maimi/download', '/maimi/download?view=check',
                                 '/maimi/admin/?view=skills'} <= links)
                self.assertFalse({'/maimi/admin/', '/maimi/admin/?view=monitor'} & links)
        self.auth.assert_not_awaited()

    async def test_knowledge_link_uses_only_the_configured_browser_url(self):
        portal = 'https://knowledge.example.org'
        os.environ['MAIMI_EW_PORTAL_URL'] = portal
        get = await self.client.get('/')
        self.assertIn(portal, {link.rstrip('/') for link in Links(get.text).targets if link})
        self.assertEqual(get.text.count(f'href="{portal}" target="_blank" rel="noopener noreferrer"'), 2)
        for bad in ('http://knowledge.invalid', 'https://knowledge.invalid?x=1', 'javascript:void(0)'):
            os.environ['MAIMI_EW_PORTAL_URL'] = bad
            disabled = await self.client.get('/')
            picker = disabled.text.split('<dialog id="finder"', 1)[1]
            self.assertIn('aria-disabled="true"', picker)
            self.assertIn('知识库入口尚未配置', picker)
            self.assertNotIn(bad, picker)
        self.assertNotIn('internal-service.invalid', get.text)
        self.auth.assert_not_awaited()

    async def test_portal_assets_are_local_versioned_and_cacheable(self):
        html = (await self.client.get('/')).text
        seen = set()
        for url in cosmic_entry.ASSETS:
            match = re.fullmatch(r'/maimi/web/cosmos/([a-f0-9]{20})-home[\w.-]*\.(\w+)', url)
            if not match:
                continue
            digest, ext = match.groups()
            with self.subTest(asset=url):
                get = await self.client.get(url)
                self.assertEqual(get.status_code, 200)
                self.assertEqual(hashlib.sha256(get.content).hexdigest()[:20], digest)
                self.assertIn('immutable', get.headers['cache-control'])
                head = await self.client.head(url)
                self.assertEqual(head.status_code, 200)
                self.assertFalse(head.content)
                self.assertEqual(head.headers['content-length'], str(len(get.content)))
                cached = await self.client.get(url, headers={'if-none-match': get.headers['etag']})
                self.assertEqual(cached.status_code, 304)
                if ext == 'mp4':
                    chunk = await self.client.get(url, headers={'range': 'bytes=0-1'})
                    self.assertEqual(chunk.status_code, 206)
                    self.assertEqual(chunk.content, get.content[:2])
                    self.assertEqual(chunk.headers['content-range'], f'bytes 0-1/{len(get.content)}')
                if ext in ('css', 'js'):
                    # During a rolling upgrade immutable URLs from the adjacent
                    # release remain readable, but only one pair may execute.
                    current = cosmic_entry.HOME_URLS['home.' + ext]
                    self.assertIn(current, html)
                    if url != current:
                        self.assertNotIn(url, html)
                seen.add(ext)
        self.assertTrue({'js', 'css', 'webp', 'mp4'} <= seen, seen)
        self.auth.assert_not_awaited()

    async def test_only_one_fixed_admin_view_survives_login(self):
        base = '/maimi/admin/'
        cases = {f'?view={v}': base + '?view=' + v for v in ('skills', 'monitor', 'system', 'logs')}
        cases.update({q: base for q in ('', '?view=other', '?view=skills&view=logs',
                                       '?view=monitor&extra=1', '?view=skills&view=skills')})
        for query, expected in cases.items():
            with self.subTest(query=query):
                response = await self.client.get(base + query)
                self.assertEqual(response.status_code, 303)
                target = urlsplit(response.headers['location'])
                self.assertFalse(target.netloc)
                self.assertEqual(target.path, '/v1/iam/login')
                self.assertEqual(parse_qs(target.query), {'return_to': [expected]})
        api = await self.client.get(base + '?view=monitor', headers={'accept': 'application/json'})
        self.assertEqual(api.status_code, 401)
