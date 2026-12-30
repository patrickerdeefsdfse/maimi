"""Application directory and IAM-scoped HR delivery. Synthetic bytes only."""
from hashlib import sha256
import gzip
import json
import tempfile
import os
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from starlette.requests import Request
from app import cosmic_entry, ai_hr, iam_oauth


def request(path, method="GET", query=b""):
    return Request(dict(type="http",method=method,scheme="https",path=path,
                        query_string=query,headers=[],root_path=""))


class AIPlatform(IsolatedAsyncioTestCase):
    def test_home_entry(self):
        self.assertIn('href="/maimi/ai/">AI 平台</a>',cosmic_entry.LANDING_HTML)
        self.assertIn('href="/maimi/web/"',cosmic_entry.LANDING_HTML)

    def test_directory(self):
        body, mime = cosmic_entry.ASSETS["/maimi/ai/"]
        html = body.decode()
        self.assertEqual("text/html",mime)
        for text in ("HR","供应链","CE",ai_hr.REPORT_PATH):
            self.assertIn(text,html)
        self.assertNotIn("{{",html)
        self.assertNotIn('type="password"',html)
        self.assertNotIn('xlsx',html.lower())
        for name,url in cosmic_entry.AI_URLS.items():
            self.assertIn(url,html)
            self.assertIn(sha256(cosmic_entry.ASSETS[url][0]).hexdigest()[:20],url)

    def test_catalog_iam_and_mcp_agree(self):
        from app import ai_platform, mcp_platform
        self.assertEqual(set(ai_platform.CATALOG), set(mcp_platform.PLATFORMS))
        self.assertTrue({"hr", "materials", "ce", "heatsink"} <= set(ai_platform.CATALOG))
        directory = cosmic_entry.ASSETS["/maimi/ai/"][0].decode()
        for key, assets in ai_platform.CATALOG.items():
            url = f"/maimi/ai/{key}/"
            self.assertEqual(directory.count(f'href="{url}"'), 1)
            self.assertIn(url, iam_oauth.FIXED_RETURNS)
            if assets:
                self.assertIn(url, cosmic_entry.ASSETS)
                html = cosmic_entry.ASSETS[url][0].decode()
                self.assertNotIn("{{", html)
                for filename in assets:
                    self.assertIn("-" + filename, html)
        self.assertNotIn("/maimi/ai/hr/", cosmic_entry.ASSETS)

    def test_inconsistent_catalog_fails_at_initialization(self):
        from app import ai_platform
        template = "".join("{{entry." + key + "}}" for key in ai_platform.CATALOG)
        for invalid in (template * 2, template + "{{entry.unknown}}", ""):
            with self.assertRaises(ValueError):
                ai_platform.render_directory(invalid, iam_oauth.FIXED_RETURNS)
        with self.assertRaises(ValueError):
            ai_platform.render_directory(template, {})

    async def test_public_head(self):
        route=next(r for r in cosmic_entry.router.routes if r.path=="/maimi/ai/")
        get=await route.endpoint(request(route.path))
        head=await route.endpoint(request(route.path,"HEAD"))
        self.assertEqual(get.body,cosmic_entry.ASSETS[route.path][0])
        self.assertEqual(head.body,b"")
        self.assertEqual(int(head.headers['content-length']),len(get.body))
        self.assertIn("no-store",get.headers["cache-control"])
        self.assertIn("connect-src 'none'",get.headers['content-security-policy'])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        root.chmod(0o700)
        grants = {}
        for index in (1, 2):
            payload = gzip.compress(("scope-%d" % index).encode())
            digest = sha256(payload).hexdigest()
            name = root / (digest + ".html.gz")
            name.write_bytes(payload)
            name.chmod(0o400)
            grants["M%08d" % index] = digest
        self.grants = grants
        self.manifest = root / "active.json"
        self.manifest.write_text(json.dumps(dict(version=1, grants=grants)))
        self.manifest.chmod(0o400)
        for ctx in [patch.object(ai_hr, "ROOT", root),
                    patch.dict(os.environ, AUTH_MODE="iam_direct",
                               IAM_IDENTITY_MODE="sso_tokenkey", MAIMI_DEPLOYMENT_MODE="production-ha")]:
            ctx.start()
            self.addCleanup(ctx.stop)

    def signed(self, user="M00000001", method="GET", **options):
        req = request(ai_hr.REPORT_PATH, method)
        req.state.user = dict(user_no=user, account_no=user, auth_provider="iam_direct")
        req.state.user.update(options)
        return req

    def test_hr_route(self):
        self.assertNotIn(ai_hr.REPORT_PATH, cosmic_entry.ASSETS)
        self.assertEqual(iam_oauth.FIXED_RETURNS[ai_hr.REPORT_PATH], "hr.")
        self.assertEqual(len(ai_hr.router.routes), 1)
        self.assertEqual(set(ai_hr.router.routes[0].methods), {"GET", "HEAD"})
        self.assertFalse(ai_hr.router.routes[0].include_in_schema)

    async def test_browser_sign_in_and_machine_access(self):
        from fastapi import FastAPI
        import httpx
        from app import auth_middleware as middleware
        app = FastAPI()
        app.include_router(cosmic_entry.router)
        app.add_middleware(middleware.PlatformAuthMiddleware)
        path = ai_hr.REPORT_PATH
        headers = {"Accept": "text/html", "Sec-Fetch-Mode": "navigate"}
        with patch.object(middleware, "authenticate_request", return_value=None):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="https://example.invalid") as client:
                nav = await client.get(path, headers=headers)
                self.assertEqual(nav.status_code, 303)
                self.assertEqual(nav.headers["location"], "/v1/iam/login?return_to=%2Fmaimi%2Fai%2Fhr%2F")
                self.assertEqual((await client.head(path, headers=headers)).status_code, 401)
                self.assertEqual((await client.get(path)).status_code, 401)
                self.assertEqual((await client.post(path)).status_code, 401)

    def test_employee_receives_single_scope(self):
        for n in (1, 2):
            response = ai_hr.dashboard(self.signed("M%08d" % n))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.body, ("scope-%d" % n).encode())
            self.assertIn("no-store", response.headers["cache-control"])
            self.assertNotIn("set-cookie", response.headers)
            self.assertNotIn("allow-same-origin", response.headers["content-security-policy"])
            self.assertIn("connect-src 'none'", response.headers["content-security-policy"])

    def test_no_grant_or_non_browser(self):
        for req in (self.signed("M91000003"), self.signed("M00000001".lower()),
                    self.signed(account_no="M00000002"), self.signed(auth_provider="other")):
            result = ai_hr.dashboard(req)
            self.assertEqual(result.status_code, 403)
            self.assertNotIn(b"scope-", result.body)
        self.assertEqual(ai_hr.dashboard(request(ai_hr.REPORT_PATH)).status_code, 401)
        tagged = self.signed()
        tagged.state.trusted_actor = {}
        self.assertEqual(ai_hr.dashboard(tagged).status_code, 403)

    def test_no_query_or_local_serving(self):
        req = self.signed()
        req.scope["query_string"] = b"scope=demo"
        self.assertEqual(ai_hr.dashboard(req).status_code, 404)
        with patch.dict(os.environ, MAIMI_DEPLOYMENT_MODE="local"):
            self.assertEqual(ai_hr.dashboard(self.signed()).status_code, 404)

    def test_gzip_and_head(self):
        req = self.signed()
        req.scope["headers"] = [(b"accept-encoding",b"gzip")]
        result = ai_hr.dashboard(req)
        self.assertEqual(result.headers["content-encoding"], "gzip")
        self.assertEqual(gzip.decompress(result.body), b"scope-1")
        req.scope["method"] = "HEAD"
        head = ai_hr.dashboard(req)
        self.assertEqual(head.body, b"")
        self.assertEqual(int(head.headers["content-length"]), len(result.body))

    def test_missing_and_invalid_manifest(self):
        self.manifest.chmod(0o600)
        self.manifest.unlink()
        self.assertEqual(ai_hr.dashboard(self.signed()).status_code, 503)
        self.manifest.write_bytes(b'{"version":1,"grants":{},"grants":{}}')
        self.manifest.chmod(0o400)
        self.assertEqual(ai_hr.dashboard(self.signed()).status_code, 503)

    def test_report_integrity(self):
        filename = ai_hr.ROOT / (self.grants["M00000001"] + ".html.gz")
        filename.chmod(0o600)
        filename.write_bytes(gzip.compress(b"scope-2"))
        filename.chmod(0o400)
        result = ai_hr.dashboard(self.signed())
        self.assertEqual(result.status_code, 503)
        self.assertNotIn(b"scope-2", result.body)
