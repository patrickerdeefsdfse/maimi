"""Synthetic EW responses exercise actual documented envelopes; no employee data or keys."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
from app import ew_readonly as ew


def envelope(data, *, code=0):
    return httpx.Response(200, json={"code": code, "message": "ignored", "data": data, "trace_id": "upstream"})


class EWReadOnly(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.key = "synthetic-fixture-key"
        path = Path(temp.name) / "credential"
        path.write_text(self.key, encoding="ascii")
        env = patch.dict(os.environ, {
            "MAIMI_EW_MATERIAL_ORIGIN": "http://ew-material.test:8001",
            "MAIMI_EW_KB_ORIGIN": "http://ew-kb.test:8002",
            "MAIMI_EW_MATERIAL_API_KEY_FILE": str(path),
            "MAIMI_EW_KB_API_KEY_FILE": str(path),
            "MAIMI_EW_KB_PUBLIC_CODES": "kb_allowed",
        })
        env.start()
        self.addCleanup(env.stop)
        self.requests = []
        self.handler = lambda r: envelope({"items": []})

        def respond(request):
            self.requests.append(request)
            self.assertEqual(request.headers.get("X-API-Key"), self.key)
            self.assertNotIn("Authorization", request.headers)
            self.assertNotIn("cookie", request.headers)
            return self.handler(request)

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        pool = patch.object(ew, "_pool", return_value=self.client)
        pool.start()
        self.addCleanup(pool.stop)
        self.addAsyncCleanup(self.client.aclose)

    def material(self, action, **kwargs):
        return ew.invoke_ew(ew.MATERIAL, action, kwargs, trace_id="a"*32)

    def knowledge(self, action, **kwargs):
        return ew.invoke_ew(ew.KNOWLEDGE, action, kwargs, trace_id="a"*32)

    async def assert_failure(self, code, task):
        with self.assertRaises(ew.EwFailure) as error:
            await task
        self.assertEqual(error.exception.code, code)
        self.assertNotIn(self.key, str(error.exception))

    async def test_material_search_metadata_and_nested_filters(self):
        def search(request):
            if request.url.path.endswith("/metadata"):
                self.assertEqual(request.url.params["category"], "Semiconductors")
                return envelope({"parameters": [{"param": "voltage", "label": "V", "samples": ["60"]}]})
            self.assertEqual(request.url.path, "/api/v1/search/materials")
            self.assertEqual(request.headers["X-Trace-Id"], request.headers["X-Maimi-Trace-Id"])
            body = json.loads(request.content)
            self.assertEqual(body["param_filters"], [{"param": "voltage", "op": "between", "value": 60, "value2": 80}])
            return envelope({"total": 1, "items": [{"component_basics_id": 1, "item_code": "SYN-1",
                "params": {"voltage": "60V"}, "file_url": "untrusted", "private_detail": "ignored"}]})

        self.handler = search
        metadata = await self.material("categories", category="Semiconductors")
        self.assertEqual(metadata["parameters"][0]["samples"], ["60"])
        data = await self.material("search_materials", category="Semiconductors", page_size=3,
            param_filters=[{"param": "voltage", "op": "between", "value": 60, "value2": 80}])
        self.assertEqual(data["items"][0], {"component_basics_id": 1, "item_code": "SYN-1", "params": {"voltage": "60V"}})

    async def test_exact_component_and_source(self):
        self.handler = lambda req: (envelope({"id": 12, "part_number": "FAKE-12"})
            if req.url.path.endswith("/12") else envelope({"parameters": [{"param": "voltage", "value": 45}]}))
        data = await self.material("component_detail", id=12)
        self.assertEqual(data["component"]["part_number"], "FAKE-12")
        self.assertEqual(data["parameters"]["parameters"][0]["value"], 45)
        self.assertEqual(sorted(r.url.path for r in self.requests), ["/api/v1/components/12", "/api/v1/components/12/parameters"])

    async def test_datasheet_lookup_and_pages(self):
        def handle(req):
            if req.url.path.endswith("/search/datasheets"):
                self.assertEqual(json.loads(req.content)["q"], "SOT-23")
                return envelope({"items": [{"item_code": "SYN-1", "snippet": "SOT-23 design"}]})
            self.assertEqual(req.url.params["part_number"], "TR1")
            return envelope({"item_code": "SYN-1", "file_name": "synthetic.pdf", "md_text": "规格说明SOT-23。", "source": "es"})
        self.handler = handle
        data = await self.material("search_datasheets", q="SOT-23")
        self.assertIn("SOT-23", data["items"][0]["snippet"])
        result = await self.material("read_datasheet", item_code="SYN-1", part_number="TR1", offset=4, limit=6)
        self.assertEqual(result["md_text"], "SOT-23")
        self.assertEqual(result["next_offset"], 10)
        self.assertEqual(result["source"], "es")

    async def test_replacement_levels(self):
        def handle(req):
            self.assertEqual(json.loads(req.content), {"item_code": "SYN-1", "direction": "out"})
            return envelope({"items": [{"item_code": f"SYN-{level}", "replace_level": level, "data_source": "fixture"} for level in ["L1", "L2", "L3"]]})
        self.handler = handle
        rows = (await self.material("search_replacements", item_code="SYN-1"))["items"]
        self.assertEqual([r["replace_level"] for r in rows], ["L1", "L2", "L3"])

    def _public(self):
        return {"mine": [{"code": "mine"}], "shared": [{"code": "shared"}],
                "public": [{"code": "kb_allowed", "name": "QA", "description": "Synthetic", "owner_id": 34},
                           {"code": "public_unlisted"}]}

    async def test_kb_intersection_and_source_projection(self):
        def handle(req):
            if req.url.path.endswith("my-repos"):
                return envelope(self._public())
            self.assertEqual(req.url.path, "/api/v1/kb/kb_allowed/search")
            self.assertEqual(json.loads(req.content), {"page": 1, "page_size": 10, "keyword": "fixture"})
            return envelope({"items": [{"title": "Fixture", "snippet": "Text", "page_no": 1, "private": "hidden"}],
                             "debug": {"query": "internal"}})
        self.handler = handle
        self.assertEqual((await self.knowledge("list_repos"))["items"], [{"code": "kb_allowed", "name": "QA", "description": "Synthetic"}])
        result = await self.knowledge("search_kb", code="kb_allowed", keyword="fixture")
        self.assertEqual(result["items"], [{"title": "Fixture", "snippet": "Text", "page_no": 1}])
        self.assertEqual(self.requests[-1].url.path, "/api/v1/kb/my-repos")

    async def test_kb_unapproved_and_draft_rejected_before_search(self):
        for code in ("mine","shared","public_unlisted","kb_allowed"):
            with self.subTest(code=code):
                scope = self._public()
                scope["public"][0]["status"] = "draft"
                self.handler = lambda req: envelope(scope)
                await self.assert_failure("ew_repo_denied", self.knowledge("search_kb", code=code, keyword="A"))
        self.assertTrue(all(req.method == "GET" for req in self.requests))

    async def test_kb_unpublished_midsearch(self):
        events = iter([self._public(), {"items": [{"title": "Should never return"}]}, {"public": []}])
        self.handler = lambda req: envelope(next(events))
        await self.assert_failure("ew_repo_denied", self.knowledge("search_kb", code="kb_allowed", keyword="A"))

    async def test_kb_unconfigured_allowlist(self):
        with patch.dict(os.environ, {"MAIMI_EW_KB_PUBLIC_CODES": ""}):
            await self.assert_failure("ew_public_scope_missing", self.knowledge("list_repos"))
        self.assertFalse(self.requests)

    async def test_no_credentials_no_request(self):
        with patch.dict(os.environ, {"MAIMI_EW_MATERIAL_API_KEY_FILE": ""}):
            await self.assert_failure("ew_configuration_missing", self.material("categories"))
        self.assertFalse(self.requests)

    async def test_reject_unsupported_or_unbounded_arguments(self):
        await self.assert_failure("ew_unknown_action", self.material("bom_manage"))
        await self.assert_failure("ew_invalid_arguments", self.material("search_materials", q="x", page_size=51))
        await self.assert_failure("ew_invalid_arguments", self.material("read_datasheet", item_code="../other"))
        await self.assert_failure("ew_invalid_arguments", self.material("search_materials", url="https://elsewhere.invalid"))
        await self.assert_failure("ew_invalid_arguments", self.material("search_materials", q=" "))
        await self.assert_failure("ew_invalid_arguments", self.material("search_materials", param_filters=[{"op": "between", "param": "p", "value": 1}]))
        self.assertFalse(self.requests)

    async def test_failure_status_message_and_timeout(self):
        for result, code in [(envelope(None, code=40100), "ew_auth_failed"),
                             (httpx.Response(403, text="private stack"), "ew_access_denied"),
                             (httpx.Response(302, headers={"location": "http://not-contacted.invalid"}), "ew_unavailable"),
                             (httpx.Response(200, text="non-json"), "ew_invalid_response"),
                             (envelope({"categories": [{"label": self.key}]}), "ew_invalid_response")]:
            with self.subTest(code=code):
                self.handler = lambda req: result
                await self.assert_failure(code, self.material("categories"))

        def timeout(req):
            raise httpx.ReadTimeout("private-details", request=req)
        self.handler = timeout
        await self.assert_failure("ew_timed_out", self.material("categories"))

    async def test_large_response_and_cookie_isolation(self):
        with patch.object(ew, "MAX_BODY", 64):
            self.handler = lambda req: envelope({"items": ["x"*120]})
            await self.assert_failure("ew_result_too_large", self.material("categories"))
        self.handler = lambda req: httpx.Response(200, headers={"set-cookie": "private=abc"},
                                                  json={"code": 0, "data": {"categories": []}})
        await self.material("categories")
        await self.material("categories")

    async def test_only_json_and_no_route_switch_or_opaque_rows(self):
        for response in (
            httpx.Response(200, content=b'{"code":0,"data":{"items":[]}}', headers={"Content-Type":"text/html"}),
            envelope({"total": 0}),
            envelope({"items":[{"unsupported": "no citation"}]}),
        ):
            self.handler = lambda req: response
            await self.assert_failure("ew_invalid_response", self.material("search_materials", q="SOT"))
        self.handler = lambda req: envelope({"item_code": "SYN-2", "md_text": "wrong part"})
        await self.assert_failure("ew_invalid_response", self.material("read_datasheet", item_code="SYN-1"))
        self.handler = lambda req: envelope({"md_text": "    "})
        await self.assert_failure("ew_not_found", self.material("read_datasheet", item_code="SYN-1"))

    async def test_api_code_and_transport_classification(self):
        for code, message in [(40300,"ew_access_denied"), (40404,"ew_not_found"), (42900,"ew_busy"),
                              (40001,"ew_invalid_arguments"), (50001,"ew_unavailable"), (40103,"ew_auth_failed")]:
            with self.subTest(code=code):
                self.handler = lambda req: envelope(None, code=code)
                await self.assert_failure(message, self.material("categories"))

    async def test_metadata_returns_all_documented_category_range(self):
        self.handler = lambda req: envelope({"categories":[{"category": f"category-{i}"} for i in range(183)]})
        self.assertEqual(len((await self.material("categories"))["categories"]), 183)
