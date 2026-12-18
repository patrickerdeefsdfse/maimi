"""Exercise EW projection and continuation using only synthetic upstream replies."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
from app import ew_readonly as ew


class CompleteRows(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stub = patch.object(ew, "_Reader")
        self.reader = stub.start().return_value
        self.addCleanup(stub.stop)
        self.reader.key = "synthetic-only-marker"
        self.reader.fetch = AsyncMock()
        scope = patch.object(ew, "_public_codes", return_value={"demo"})
        scope.start()
        self.addCleanup(scope.stop)
        self.repo = {"code": "demo", "description": "公开资料" * 150}

    def knowledge(self, rows, **resume):
        scope = {"public": [self.repo]}
        self.reader.fetch.side_effect = [scope, {"items": rows}, scope]
        return ew.invoke_ew(ew.KNOWLEDGE, "search_kb", {"code": "demo", "keyword": "sample", **resume})

    def categories(self, data, **resume):
        self.reader.fetch.side_effect = None
        self.reader.fetch.return_value = data
        return ew.invoke_ew(ew.MATERIAL, "categories", resume)

    async def test_incomplete_public_catalog_or_recheck_cannot_look_complete(self):
        healthy = {"public": [self.repo]}
        degraded = {**healthy, "debug": {"degraded": True, "detail": "hidden-detail"}}
        self.reader.fetch.side_effect = [{**degraded, "public": []}]
        catalog = await ew.invoke_ew(ew.KNOWLEDGE, "list_repos", {})
        self.assertTrue(catalog["degraded"])
        self.assertEqual(catalog["items"], [])
        self.assertNotIn("hidden-detail", str(catalog))
        for first, last in ((degraded, healthy), (healthy, degraded)):
            self.reader.fetch.side_effect = [first, {"items":[], "degraded":False}, last]
            result = await ew.invoke_ew(ew.KNOWLEDGE, "search_kb", {"code":"demo","keyword":"sample"})
            self.assertTrue(result["degraded"])
            self.assertNotIn("hidden-detail", str(result))
        self.reader.fetch.side_effect = [healthy, {"items":[]}, {**degraded, "public":[]}]
        with self.assertRaises(ew.EwFailure) as error:
            await ew.invoke_ew(ew.KNOWLEDGE, "search_kb", {"code":"demo","keyword":"sample"})
        self.assertEqual(error.exception.code,"ew_repo_denied")

    async def test_long_fields_and_late_references(self):
        text = "条款" * 2200
        row = {"text": text, "自定义列": text + " https://example.invalid/item 结尾",
               "chunks": [{"text": text, "private_notes": "drop"}], "owner": "drop"}
        result = await self.knowledge([row])
        self.assertEqual(result["repository"], self.repo)
        self.assertEqual(result["items"], [{"text": text, "自定义列": text + " [链接已省略] 结尾",
                                           "chunks": [{"text": text}]}])
        self.assertNotIn("continuation", result)
        with self.assertRaises(ew.EwFailure) as error:
            await self.knowledge([{"text": text + self.reader.key}])
        self.assertEqual(error.exception.code, "ew_invalid_response")

    async def test_complete_oversized_strings_fail_instead_of_returning_partial_rows(self):
        for text in ("a" * 87000, "测" * 66000, "🟢" * 44000):
            with self.subTest(glyph=text[0]), self.assertRaises(ew.EwFailure) as error:
                await self.knowledge([{"text": text}])
            self.assertEqual((error.exception.code, error.exception.status), ("ew_result_too_large", 413))

    async def test_projected_field_and_depth_limits_are_explicit(self):
        columns = {f"field{i}": i for i in range(96)}
        result = await self.knowledge([{**columns, "private_notes": "drop", "opaque": {"value": "drop"}}])
        self.assertEqual(result["items"], [columns])
        with self.assertRaises(ew.EwFailure) as error:
            await self.knowledge([{**columns, "title": "one more"}])
        self.assertEqual(error.exception.code, "ew_result_too_large")
        nested = {"value": 1}
        for _ in range(8):
            nested = {"children": nested}
        for row in ({"params": {**columns, "one_more": 97}}, nested):
            with self.assertRaises(ew.EwFailure) as error:
                await self.categories({"categories": [row]})
            self.assertEqual(error.exception.code, "ew_result_too_large")

    async def test_summary_limits_do_not_create_shorter_filter_keys(self):
        valid = {"key": "X" * 160, "count": 1}
        self.reader.fetch.return_value = {
            "items": [{"description": "Y" * 3000}],
            "facets": {"manufacturer_name": [valid, {"key": valid["key"] + "Z", "count": 3}]},
            "suggestions": ["X" * 200, "X" * 201],
        }
        reply = await ew.invoke_ew(ew.MATERIAL, "search_materials", {"q": "X", "facets": ["manufacturer_name"]})
        self.assertEqual(reply["items"], [{"description": "Y" * 3000}])
        self.assertEqual(reply["facets"]["manufacturer_name"], [valid])
        self.assertEqual(reply["suggestions"], ["X" * 200])
        self.assertTrue(reply["facets_partial"])
        self.assertTrue(reply["suggestions_partial"])

    async def test_multiple_collections_resume_without_repeating_or_losing_rows(self):
        data = {"parameters": [{"name": str(i), "value": "🟢" * 180} for i in range(510)],
                "categories": [{"name": str(i), "description": "文" * 200} for i in range(500)],
                "total": 1010, "debug": {"degraded": True}}
        output = {"categories": [], "parameters": []}
        resume = {}
        for _ in range(20):
            reply = await self.categories(data, **resume)
            self.assertEqual(self.reader.fetch.await_args.kwargs["params"], {})
            self.assertTrue(reply["degraded"])
            self.assertEqual(reply["total"], 1010)
            encoded = json.dumps(reply, ensure_ascii=False)
            self.assertLessEqual(len(encoded.encode()), 192 * 1024)
            self.assertLessEqual(len(encoded.encode("utf-16-le")), 86000 * 2)
            field = reply["window"]["field"]
            self.assertEqual(output.keys() & reply.keys(), {field})
            self.assertEqual(reply["window"], {"field": field, "offset": len(output[field]),
                                               "count": len(reply[field]), "page_rows": len(data[field])})
            self.assertTrue(0 < len(reply[field]) <= 500)
            output[field].extend(reply[field])
            if "continuation" not in reply:
                break
            resume = reply["continuation"]
            self.assertEqual(set(resume), {"result_offset", "result_snapshot"})
            self.assertEqual(resume["result_offset"], sum(map(len, output.values())))
        else:
            self.fail("continuation did not terminate")
        self.assertEqual(output, {key: data[key] for key in output})

    async def test_whole_collection_transition_and_changed_tail(self):
        data = {"categories": [{"name": "only"}], "parameters": [{"value": "x" * 3000}] * 32}
        first = await self.categories(data)
        self.assertEqual(first["categories"], data["categories"])
        resume = first["continuation"]
        self.assertEqual(resume["result_offset"], 1)
        second = await self.categories(data, **resume)
        self.assertEqual(second["window"]["field"], "parameters")
        self.assertEqual(second["window"]["offset"], 0)
        data["parameters"][-1] = {"value": "x" * 2999 + "y"}
        with self.assertRaises(ew.EwFailure) as error:
            await self.categories(data, **resume)
        self.assertEqual(error.exception.code, "ew_result_changed")
