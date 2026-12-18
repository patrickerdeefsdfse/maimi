"""Offline contract tests for EW result integrity, using only synthetic pages."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
from app import ew_readonly as ew


class ContinuationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stub = patch.object(ew, "_Reader")
        self.reader = stub.start().return_value
        self.addCleanup(stub.stop)
        self.reader.key = "test-response-only-credential"
        self.reader.personal = True
        self.reader.fetch = AsyncMock()
        self.scope = {"public": [{"code": "qa", "visibility": "public", "status": "published"}]}
        self.kbargs = {"code": "qa", "keyword": "sample", "page": 7, "page_size": 50}

    def knowledge(self, response, **extra):
        self.reader.fetch.side_effect = [self.scope, response, self.scope]
        return ew.invoke_ew(ew.KNOWLEDGE, "search_kb", {**self.kbargs, **extra}, repo_codes={"qa"})

    def material(self, response, **extra):
        self.reader.fetch.return_value = response
        return ew.invoke_ew(ew.MATERIAL, "search_materials", {"q": "sample", "page_size": 50, **extra})

    def assert_fits_clients(self, value):
        envelope = json.dumps({"status": "completed", "result": value}, ensure_ascii=False)
        self.assertLess(len(envelope.encode("utf-16-le")) // 2, 90000)
        self.assertLess(len(envelope.encode()), 192 * 1024 + 100)

    async def test_degraded_empty_and_partial_results_do_not_expose_debug(self):
        for data in ({"items": [], "debug": {"degraded": True, "sql": "do-not-return"}},
                     {"items": [{"title": "sample"}], "degraded": True, "trace": "do-not-return"}):
            result = await self.knowledge(data)
            self.assertIs(result["degraded"], True)
            self.assertIn("降级", result["warning"])
            self.assertEqual(result["items"], data["items"])
            self.assertNotIn("debug", result)
            self.assertNotIn("do-not-return", str(result))
        ordinary = await self.knowledge({"items": [], "debug": {"degraded": False}})
        self.assertNotIn("warning", ordinary)
        self.assertNotIn("degraded", ordinary)
        self.assertNotIn("continuation", ordinary)

    async def test_both_material_degradation_shapes_have_same_safe_warning(self):
        for flags in ({"debug": {"degraded": True, "reason": "do-not-return"}},
                      {"degraded": True, "warning": "do-not-return"}):
            result = await self.material({"items": [], **flags})
            self.assertIs(result["degraded"], True)
            self.assertIn("降级", result["warning"])
            self.assertNotIn("do-not-return", str(result))
        self.assertEqual(await self.material({"items": [], "debug": {"status": "do-not-return"}}), {"items": []})
        healthy = {"items": [], "degraded": False}
        self.assertEqual(await self.material(healthy), healthy)
        self.reader.fetch.side_effect = [{"id": 17, "degraded": False}, {"debug": {"degraded": True}}]
        detail = await ew.invoke_ew(ew.MATERIAL, "component_detail", {"id": 17})
        self.assertIs(detail["degraded"], True)

    async def test_kb_same_page_round_trip_respects_both_size_limits(self):
        for glyph in ("x", "文", "🟢"):
            rows = [{"id": i, "title": f"Row {i}", "text": glyph * 2100} for i in range(50)]
            data = {"items": rows, "debug": {"degraded": True}, "total": 550, "has_more": True}
            out, resume, portions = [], {}, 0
            while True:
                value = await self.knowledge(data, **resume)
                portions += 1
                self.assert_fits_clients(value)
                self.assertTrue(value["degraded"])
                self.assertEqual((value["page"], value["total"], value["has_more"]), (7, 550, True))
                self.assertEqual(value["window"], {"field": "items", "offset": len(out),
                                                   "count": len(value["items"]), "page_rows": len(rows)})
                self.assertEqual(self.reader.fetch.await_args_list[-2].kwargs["body"],
                                 {"keyword": "sample", "page": 7, "page_size": 50})
                self.assertGreater(len(value["items"]), 0)
                out.extend(value["items"])
                if "continuation" not in value:
                    break
                resume = value["continuation"]
                self.assertEqual(resume["result_offset"], len(out))
                self.assertLess(len(out), len(rows))
            self.assertGreaterEqual(portions, 2)
            self.assertEqual(out, rows)

    async def test_replacement_list_round_trip_does_not_send_extra_arguments(self):
        args = {"item_code": "SAMPLE", "direction": "out"}
        rows = [{"item_code": f"I{i}", "description": "X" * 2000} for i in range(50)]
        self.reader.fetch.return_value = {"list": rows, "total": len(rows)}
        first = await ew.invoke_ew(ew.MATERIAL, "search_replacements", args)
        second = await ew.invoke_ew(ew.MATERIAL, "search_replacements", {**args, **first["continuation"]})
        self.assertEqual(first["list"] + second["list"], rows)
        self.assertNotIn("continuation", second)
        for call in self.reader.fetch.await_args_list:
            self.assertEqual(call.kwargs["body"], args)

    async def test_large_category_list_continues_after_previous_500_row_cutoff(self):
        rows = [{"name": f"Category {i}"} for i in range(530)]
        self.reader.fetch.return_value = {"categories": rows}
        first = await ew.invoke_ew(ew.MATERIAL, "categories", {})
        self.assertEqual(first["continuation"]["result_offset"], 500)
        last = await ew.invoke_ew(ew.MATERIAL, "categories", first["continuation"])
        self.assertEqual(first["categories"] + last["categories"], rows)
        self.assertNotIn("continuation", last)
        self.assertEqual(self.reader.fetch.await_args.kwargs["params"], {})

    async def test_repo_list_continuation_repeats_same_scoped_list_request(self):
        self.scope["public"] = [{"code": f"repo_{i}", "description": "x"*500} for i in range(210)]
        self.reader.fetch.return_value = self.scope
        codes = {repo["code"] for repo in self.scope["public"]}
        with patch.object(ew, "_public_codes", return_value=codes):
            first = await ew.invoke_ew(ew.KNOWLEDGE, "list_repos", {})
            last = await ew.invoke_ew(ew.KNOWLEDGE, "list_repos", first["continuation"])
        self.assertEqual(first["items"] + last["items"], self.scope["public"])
        self.reader.fetch.assert_awaited_with("GET", "kb/my-repos")

    async def test_changed_data_query_or_index_never_stitch_inconsistent_results(self):
        rows = [{"id": i, "description": "X" * 2000} for i in range(50)]
        data = {"items": rows}
        resume = (await self.material(data))["continuation"]
        for response, args in ((data, {**resume, "q": "changed"}),
                               (data, {**resume, "result_offset": 1}),
                               ({"items": rows[::-1]}, resume),
                               ({"items": []}, resume)):
            with self.assertRaises(ew.EwFailure) as exc:
                await self.material(response, **args)
            self.assertEqual((exc.exception.code, exc.exception.status), ("ew_result_changed", 409))

    async def test_continuation_rechecks_publication_before_showing_rows(self):
        data = {"items": [{"id": i, "text": "A" * 2000} for i in range(50)]}
        resume = (await self.knowledge(data))["continuation"]
        self.scope = {"public": []}
        with self.assertRaises(ew.EwFailure) as exc:
            await self.knowledge(data, **resume)
        self.assertEqual(exc.exception.code, "ew_repo_denied")

    async def test_reject_incomplete_or_invalid_cursors_before_fetch(self):
        for fields in ({"result_offset": 1}, {"result_snapshot": "a"*24},
                       {"result_offset": 1, "result_snapshot": "not-a-snapshot"},
                       {"result_offset": True, "result_snapshot": "a"*24}):
            with self.assertRaises(ew.EwFailure) as exc:
                await self.material({}, **fields)
            self.assertEqual(exc.exception.code, "ew_invalid_arguments")
        self.reader.fetch.assert_not_awaited()

    async def test_unrenderable_row_and_late_key_echo_do_not_appear_as_successful_pages(self):
        with self.assertRaises(ew.EwFailure) as exc:
            await self.knowledge({"items": [{"column": ["X" * 2300] * 45}]})
        self.assertEqual(exc.exception.code, "ew_result_too_large")
        rows = [{"text": "x" * 2000} for _ in range(49)] + [{"text": self.reader.key}]
        with self.assertRaises(ew.EwFailure) as exc:
            await self.knowledge({"items": rows})
        self.assertEqual(exc.exception.code, "ew_invalid_response")
