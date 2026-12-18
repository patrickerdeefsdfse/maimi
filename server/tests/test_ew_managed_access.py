"""Synthetic IAM actors, secret volumes and EW responses. Never contact a live EW host."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app import enterprise_connectors as api, ew_access as access, ew_credentials, ew_readonly as ew
from app.desktop_auth import TrustedActor


class ManagedAccess(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.actor = TrustedActor("employee-fixture", "fixture", "fixture", (), "session")
        self.service = api.ConnectorService.__new__(api.ConnectorService)
        self.service.store = AsyncMock()
        self.service.cipher = Fernet(Fernet.generate_key())
        self.bound = {}
        self.service.store.ew_binding.side_effect = lambda owner, source: self.bound.get((owner, source))
        self.grants = set(access.SCOPES)
        for mod in (api, ew_credentials):
            self.enterContext(patch.object(mod, "granted_readonly_connectors", lambda owner: set(self.grants)))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = {
            "MAIMI_EW_MATERIAL_ORIGIN": "https://material.invalid",
            "MAIMI_EW_KB_ORIGIN": "https://knowledge.invalid",
            "MAIMI_EW_SERVICE_READ_SKILLS": ",".join(sorted(self.grants - {access.AUTHORING})),
            "MAIMI_EW_KB_PUBLIC_CODES": "tech,case,other,private,draft,restricted",
            "MAIMI_EW_CASE_CODES": "case,other_org",
            "MAIMI_EW_TECHNICAL_CODES": "tech",
        }
        for source, variable in ew.KEY_FILES.items():
            path = root / source
            path.write_text("synthetic-" + source, encoding="ascii")
            settings[variable] = str(path)
        self.enterContext(patch.dict(os.environ, settings))
        self.sent = []
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))
        self.addAsyncCleanup(self.client.aclose)
        self.enterContext(patch.object(ew, "_pool", return_value=self.client))

    def handle(self, request):
        self.sent.append(request)
        self.assertNotIn("cookie", request.headers)
        self.assertNotIn("authorization", request.headers)
        key = request.headers["x-api-key"]
        if key == "synthetic-expired":
            return httpx.Response(401)
        path = request.url.path
        source = ew.KNOWLEDGE if path.startswith("/api/v1/kb/") else ew.MATERIAL
        self.assertEqual(request.url.host, "knowledge.invalid" if source == ew.KNOWLEDGE else "material.invalid")
        self.assertIn(key, {"synthetic-" + source, "synthetic-personal"})
        if path.endswith("/metadata"):
            data = {"categories": []}
        elif path.endswith("/my-repos"):
            data = {"public": [{"code": code} for code in ("tech", "case", "other", "other_org")]
                    + [{"code": "draft", "status": "draft"}, {"code": "restricted", "is_private": True}],
                    "mine": [{"code": "private"}]}
        elif path.endswith("/search"):
            data = {"items": [{"title": "example", "snippet": "public"}]}
        else:
            data = {"items": []}
        return httpx.Response(200, json={"code": 0, "data": data})

    def call(self, skill, action, **kwargs):
        body = api.InvokeRequest(connector=skill, action=action, arguments=kwargs, request_id=uuid4())
        return self.service.invoke(self.actor, body)

    async def denied(self, status, task):
        with self.assertRaises(api.ConnectorFailure) as exc:
            await task
        self.assertEqual(exc.exception.status, status)

    def bind(self, source, key):
        owner = self.actor.user_no
        self.bound[owner, source] = self.service.seal(owner, {"purpose": "ew-api-key",
                                                             "connector": source, "key": key})

    async def test_personal_review_is_independent_of_public_search_scope(self):
        self.grants = {access.AUTHORING, ew.KNOWLEDGE}
        self.bind(ew.KNOWLEDGE, "synthetic-personal")
        os.environ["MAIMI_EW_KB_PUBLIC_CODES"] = "invalid?"
        os.environ["IAM_PUBLIC_ORIGIN"] = "https://company.invalid"
        async def catalog():
            return {r["plugin_key"]:r for r in (await self.service.catalog(self.actor))["items"]}
        items = await catalog()
        self.assertEqual(items[access.AUTHORING]["status"], "ready")
        self.assertEqual(items[ew.KNOWLEDGE]["status"], "not_configured")
        os.environ["MAIMI_EW_KB_PUBLIC_CODES"] = "case"
        del os.environ["IAM_PUBLIC_ORIGIN"]
        items = await catalog()
        self.assertEqual(items[ew.KNOWLEDGE]["status"], "ready")
        self.assertEqual(items[access.AUTHORING]["status"], "not_configured")
        self.assertIn("复核入口", items[access.AUTHORING]["reason"])
        self.assertFalse(self.sent)

    async def test_one_failed_source_cannot_enable_site_fallback_or_hide_working_source(self):
        async def lookup(owner, source):
            if source == ew.MATERIAL:
                raise RuntimeError("internal-fixture")
            return None
        self.service.store.ew_binding.side_effect = lookup
        items = {r["plugin_key"]:r for r in (await self.service.catalog(self.actor))["items"]}
        self.assertEqual(items[ew.MATERIAL]["status"], "not_configured")
        self.assertEqual(items[ew.KNOWLEDGE]["status"], "ready")
        self.assertIn("web-search", items)
        self.assertNotIn("internal-fixture", str(items))
        combo = items["technical-research"]
        self.assertEqual({tool["name"] for tool in combo["tools"]}, set(access.PUBLIC_READS))
        self.assertIn("绑定状态",combo["unavailable_sources"][ew.MATERIAL])
        settings = (await ew_credentials.page(self.actor, self.service)).body.decode()
        self.assertNotIn("internal-fixture", settings)
        self.assertIn("公司只读查询免绑定", settings)
        self.assertIn("写入知识库仍需", settings)
        self.assertFalse(self.sent)

    async def test_ten_independent_grants_two_platform_bindings(self):
        self.assertEqual(set(api.READONLY_CONNECTORS), set(access.SCOPES))
        self.assertEqual(len(access.SCOPES), 10)
        with patch.object(ew, "_configuration", wraps=ew._configuration) as config:
            catalog = await self.service.catalog(self.actor)
            self.assertEqual(config.call_count, 2)
        self.assertEqual(self.service.store.ew_binding.await_count, 2)
        self.assertNotIn("synthetic-", json.dumps(catalog))
        items = {i["plugin_key"]: i for i in catalog["items"]}
        self.assertEqual(set(items), self.grants | {"web-search"})
        for skill in self.grants:
            item = items[skill]
            self.assertEqual(item["status"], "not_configured" if skill == access.AUTHORING else "ready")
            self.assertEqual({t["name"] for t in item["tools"]},
                             {name for names in access.SCOPES[skill].values() for name in names})
        self.assertFalse(self.sent)

    async def test_catalog_http_matches_service_and_reloads_grants_after_removal(self):
        app = FastAPI()
        app.include_router(api.router)
        self.enterContext(patch.object(api, "service", return_value=self.service))
        self.enterContext(patch.object(api.cloud, "_actor", AsyncMock(return_value=self.actor)))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="https://fixture.invalid") as client:
            for grants in (set(access.SCOPES), set(), {"ew-case-search"}):
                self.grants = grants
                expected = await self.service.catalog(self.actor)
                response = await client.get("/v1/connectors/catalog")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(response.headers["pragma"], "no-cache")
                self.assertEqual(response.json(), expected)
                self.assertEqual({item["plugin_key"] for item in expected["items"]}, grants | {"web-search"})
                self.assertNotIn("synthetic-", response.text)
        self.assertFalse(self.sent)

    async def test_web_worker_and_desktop_routes_share_same_iam_grant_and_upstream_scope(self):
        from app import personal_cloud
        self.grants = {"ew-case-search"}
        app = FastAPI()
        app.include_router(api.router)
        app.add_api_route("/internal/personal-cloud/connectors/{operation}", personal_cloud.worker_connector,
                          methods=["GET", "POST"])
        self.enterContext(patch.object(api, "service", return_value=self.service))
        for module, method in ((personal_cloud, "lease_actor"), (api.cloud, "_actor"), (api.cloud, "_fresh_actor")):
            self.enterContext(patch.object(module, method, AsyncMock(return_value=self.actor)))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://fixture.invalid") as browser:
            for prefix in ("/v1/connectors/", "/internal/personal-cloud/connectors/"):
                self.grants = {"ew-case-search"}
                catalog = (await browser.get(prefix + "catalog")).json()
                self.assertEqual([item["plugin_key"] for item in catalog["items"]], ["web-search", "ew-case-search"])
                query = {"connector":"ew-case-search", "action":"search_kb",
                         "arguments":{"code":"case", "keyword":"synthetic"}, "request_id":str(uuid4())}
                answer = await browser.post(prefix + "invoke", json=query)
                self.assertEqual(answer.status_code, 200)
                self.assertEqual(answer.json()["result"]["repository"]["code"], "case")
                self.assertNotIn("synthetic-", answer.text)
                self.grants.clear()
                self.assertEqual((await browser.post(prefix + "invoke", json=query)).status_code, 403)
        self.assertEqual(len(self.sent), 6)  # Two catalog checks and a search per route.

    async def test_worker_draft_chinese_limit_and_error_contract(self):
        from app import personal_cloud
        app = FastAPI()
        app.add_api_route("/internal/personal-cloud/connectors/{operation}", personal_cloud.worker_connector,
                          methods=["GET", "POST"])
        @app.exception_handler(personal_cloud.IAMFailure)
        async def denied(request, error):
            return JSONResponse({"detail":error.code},status_code=error.status)
        self.enterContext(patch.object(api, "service", return_value=self.service))
        self.enterContext(patch.object(personal_cloud,"lease_actor",AsyncMock(return_value=self.actor)))
        self.bind(ew.KNOWLEDGE, "synthetic-personal")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="https://fixture.invalid") as client:
            async def invoke(key, action, **arguments):
                payload = {"connector":key,"action":action,"request_id":str(uuid4()),"arguments":arguments}
                # Match the worker's JSON.stringify, not httpx 0.27's ASCII-escaped JSON.
                wire = json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode("utf8")
                return await client.post("/internal/personal-cloud/connectors/invoke",content=wire,
                                         headers={"Content-Type":"application/json"})
            with patch.object(api.ew_kb_actions,"call",new_callable=AsyncMock,
                              return_value={"status":"needs_confirmation"}) as draft:
                async def send(text):
                    return await invoke(access.AUTHORING,"prepare_basic_document",code="mine",doc_title="示例",content=text)
                text = "示" * 23000
                self.assertEqual((await send(text)).status_code,200)
                self.assertEqual(draft.await_args.args[3]["content"], text)
                for too_long in ("A"*24001,"示"*24001,"🟢"*12001,"示"*30000):
                    self.assertEqual((await send(too_long)).status_code,413)
                draft.assert_awaited_once()
            too_big = await invoke(ew.MATERIAL,"search_materials",q="示"*12000)
            self.assertEqual(too_big.status_code,413)
            self.assertNotIn("X-Maimi-EW-Error", too_big.headers)
            for code in ("ew_result_changed","ew_result_too_large","ew_repo_denied",
                         "ew_user_key_invalid","ew_invalid_response"):
                failure = ew.EwFailure(code)
                with patch.object(ew,"invoke_ew",side_effect=failure):
                    res = await invoke(ew.KNOWLEDGE,"list_repos")
                self.assertEqual(res.status_code,failure.status)
                self.assertEqual(res.headers.get("X-Maimi-EW-Error"),None if code=="ew_invalid_response" else code)
            self.bound.clear()
            res = await invoke(access.AUTHORING,"list_write_targets")
            self.assertEqual(res.headers.get("X-Maimi-EW-Error"),"ew_user_key_missing")
        self.assertFalse(self.sent)

    async def test_no_implicit_service_no_broad_default(self):
        for value in ("", "*", "material-selection,typo", "material-selection,knowledge-authoring", "bom-draft"):
            os.environ["MAIMI_EW_SERVICE_READ_SKILLS"] = value
            await self.denied(409, self.call(ew.MATERIAL, "categories"))
        self.assertFalse(self.sent)

    async def test_missing_secret_does_not_make_unauthenticated_requests(self):
        Path(os.environ[ew.KEY_FILES[ew.MATERIAL]]).write_text("bad", encoding="ascii")
        await self.denied(503, self.call("bom-draft", "categories"))
        del os.environ[ew.KEY_FILES[ew.MATERIAL]]
        await self.denied(503, self.call("bom-draft", "categories"))
        self.assertFalse(self.sent)

    async def test_site_policy_declares_only_optional_names_no_keys_in_configmap(self):
        root = Path(__file__).resolve().parents[2]
        gateway = json.loads((root / "deploy/kustomize/base/maimi-production/Deployment/gateway.json").read_text(encoding="utf8"))
        spec = gateway["spec"]["template"]["spec"]
        env = {item["name"]:item for c in spec["containers"] for item in c.get("env", [])}
        for variable, name in (("MAIMI_EW_SERVICE_READ_SKILLS", "service-read-skills"),
                               ("MAIMI_EW_CASE_CODES", "case-codes"),
                               ("MAIMI_EW_TECHNICAL_CODES", "technical-codes")):
            self.assertEqual(env[variable]["valueFrom"], {"configMapKeyRef":
                             {"name": "maimi-ew-access", "key": name, "optional": True}})
        for variable in ew.KEY_FILES.values():
            self.assertTrue(env[variable]["value"].startswith("/run/maimi-ew/"))

    async def test_authenticated_reads_only_for_assigned_actions(self):
        self.grants = {"datasheet-assistant"}
        await self.denied(403, self.call(ew.MATERIAL, "categories"))
        await self.denied(404, self.call("datasheet-assistant", "search_materials", q="abc"))
        await self.denied(400, self.call("datasheet-assistant", "search_datasheets", q="abc", user_no="other"))
        self.assertFalse(self.sent)
        result = await self.call("datasheet-assistant", "search_datasheets", q="abc")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(self.sent[0].headers["x-api-key"], "synthetic-" + ew.MATERIAL)
        await self.service.require_ew_source(self.actor, ew.MATERIAL)
        await self.denied(403, self.service.require_ew_source(self.actor, ew.KNOWLEDGE))
        page = (await ew_credentials.page(self.actor, self.service)).body.decode()
        self.assertIn("公司只读查询免绑定", page)
        self.assertEqual(page.count('name="key"'), 1)
        self.assertNotIn("synthetic-", page)

    async def test_material_filters_are_typed_and_return_only_requested_counts(self):
        for kwargs in ({"facets": ["unlisted"]}, {"facets": ["category", "category"]},
                       {"scope": "unknown"}):
            await self.denied(400, self.call("bom-draft", "search_materials", q="capacitor", **kwargs))
        self.assertFalse(self.sent)
        async def report(method, path, *, body):
            self.assertEqual((method, path), ("POST", "search/materials"))
            self.assertEqual(body["facets"], ["manufacturer_name"])
            self.assertEqual(body["scope"], "datasheet_only")
            self.assertNotIn("result_offset", body)
            return {"items": [], "facets": {"category": [{"key": "extra", "count": 1}],
                     "manufacturer_name": [{"key": "supplier", "count": 2, "debug": "internal"},
                                            {"key": "invalid", "count": True}]},
                    "suggestions": ["try a smaller range", {"debug": "internal"}]}
        with patch.object(ew._Reader, "fetch", side_effect=report):
            answer = await self.call("bom-draft", "search_materials", q="capacitor",
                                     scope="datasheet_only", facets=["manufacturer_name"])
        self.assertEqual(answer["result"]["facets"], {"manufacturer_name": [{"key": "supplier", "count": 2}]})
        self.assertEqual(answer["result"]["suggestions"], ["try a smaller range"])

    async def test_expired_personal_key_never_switches_to_another_identity(self):
        self.bind(ew.MATERIAL, "synthetic-personal")
        await self.call("component-compare", "categories")
        self.assertEqual(self.sent[-1].headers["x-api-key"], "synthetic-personal")
        self.bind(ew.MATERIAL, "synthetic-expired")
        await self.denied(409, self.call("technical-research", "categories"))
        self.assertEqual(len(self.sent), 2)
        self.bound[self.actor.user_no, ew.MATERIAL] = ""
        await self.denied(403, self.call("bom-draft", "categories"))
        self.assertEqual(len(self.sent), 2)

    async def test_repository_intersection_even_with_other_skills_and_personal_key(self):
        for skill, expected in (("ew-case-search", ["case"]), ("technical-research", ["tech"]),
                                (ew.KNOWLEDGE, ["tech", "case", "other"])):
            response = await self.call(skill, "list_repos")
            self.assertEqual([row["code"] for row in response["result"]["items"]], expected)
        self.bind(ew.KNOWLEDGE, "synthetic-personal")
        for code in ("private", "draft", "other", "other_org", "tech"):
            await self.denied(403, self.call("ew-case-search", "search_kb", code=code, keyword="fixture"))
        self.assertFalse(any(req.method == "POST" for req in self.sent))
        response = await self.call("ew-case-search", "search_kb", code="case", keyword="fixture")
        self.assertEqual(response["result"]["repository"]["code"], "case")
        self.assertEqual(self.sent[-1].headers["x-api-key"], "synthetic-personal")

    async def test_unconfigured_specialists_never_expand_to_all_public(self):
        for value in ("", "*", "tech,", "nonexistent"):
            os.environ["MAIMI_EW_TECHNICAL_CODES"] = value
            os.environ["MAIMI_EW_CASE_CODES"] = value
            await self.denied(503, self.call("ew-case-search", "list_repos"))
            await self.denied(503, self.call("technical-research", "list_repos"))
        self.assertFalse(self.sent)
        self.grants = {"technical-research"}
        item = (await self.service.catalog(self.actor))["items"][-1]
        self.assertEqual(item["status"], "ready")
        self.assertEqual({t["name"] for t in item["tools"]}, set(access.ALL_MATERIAL))
        await self.call("technical-research", "categories")

    async def test_grants_binding_and_site_withdrawal_during_request(self):
        async def revoked(*args, **kwargs):
            self.grants.clear()
        async def disabled(*args, **kwargs):
            os.environ.pop("MAIMI_EW_SERVICE_READ_SKILLS")
        async def rebound(*args, **kwargs):
            self.bind(ew.MATERIAL, "synthetic-personal")
        for change, status in ((revoked, 403), (rebound, 409), (disabled, 403)):
            self.bound.clear()
            self.grants = {"bom-draft"}
            with patch.object(ew, "invoke_ew", side_effect=change):
                await self.denied(status, self.call("bom-draft", "categories"))

    async def test_authoring_requires_independent_grant_and_personal_identity(self):
        await self.denied(404, self.call(ew.KNOWLEDGE, "list_write_targets"))
        await self.denied(409, self.call(access.AUTHORING, "list_write_targets"))
        self.bind(ew.KNOWLEDGE, "synthetic-personal")
        self.grants = {ew.KNOWLEDGE}
        await self.denied(403, self.call(access.AUTHORING, "list_write_targets"))
        self.grants = {access.AUTHORING}
        await self.denied(403, self.call(ew.KNOWLEDGE, "list_repos"))
        await self.denied(404, self.call(access.AUTHORING, "confirm"))
        with patch.object(api.ew_kb_actions, "call", new_callable=AsyncMock,
                          return_value={"status": "needs_confirmation"}) as prepare:
            response = await self.call(access.AUTHORING, "prepare_basic_document",
                                       code="mine", doc_title="example", content="fixture")
            self.assertEqual(response["result"]["status"], "needs_confirmation")
            prepare.assert_awaited_once()
        self.assertFalse(self.sent)
