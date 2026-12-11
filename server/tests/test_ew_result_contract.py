"""Read-only EW contracts using synthetic records shaped like the supplier's examples."""
import unittest
from pathlib import Path
import os
import sys
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
from app import ew_readonly as ew


class ResultContract(unittest.IsolatedAsyncioTestCase):
    async def invoke(self, plugin, action, args, *replies):
        with patch.object(ew, "_Reader") as make_reader:
            reader = make_reader.return_value
            reader.key = "synthetic-contract-fixture"
            self.fetch = reader.fetch = AsyncMock(side_effect=replies)
            with patch.dict(os.environ, {"MAIMI_EW_KB_PUBLIC_CODES": "fixture_kb"}):
                return await ew.invoke_ew(plugin, action, args)

    def kb(self, *rows):
        scope = {"public": [{"code": "fixture_kb", "name": "公开测试库"}]}
        return self.invoke(ew.KNOWLEDGE, "search_kb", {"code": "fixture_kb", "keyword": "qa"},
                           scope, {"items": list(rows), "total": len(rows), "debug": {"sql": "hidden"}}, scope)

    async def test_replacement_page_keeps_documented_list(self):
        row = {"item_code": "T-002", "part_number": "P2", "manufacturer": "Fixture", "level": "L2", "score": 0.92}
        args = {"item_code": "T-001", "direction": "in", "page": 2, "page_size": 1}
        result = await self.invoke(ew.MATERIAL, "search_replacements", args,
                                   {**args, "list": [{**row, "file_url": "drop"}], "total": 5})
        self.fetch.assert_awaited_once_with("POST", "search/replacements", body=args)
        self.assertEqual(result, {**args, "list": [row], "total": 5})

    async def test_empty_page_valid_missing_collection_invalid(self):
        args = {"item_code": "T-001", "page": 4}
        result = await self.invoke(ew.MATERIAL, "search_replacements", args, {"list": [], "total": 2})
        self.assertEqual(result["list"], [])
        for data in ({"total": 2}, {"list": {"item_code": "T-2"}}, {"list": [{"opaque": "unknown"}]}):
            with self.assertRaises(ew.EwFailure) as exc:
                await self.invoke(ew.MATERIAL, "search_replacements", args, data)
            self.assertEqual(exc.exception.code, "ew_invalid_response")

    async def test_modes_sorts_and_pagination_bounds(self):
        for mode, sort in zip(("auto", "exact", "prefix", "fuzzy"),
                              ("relevance", "m8_grade", "purchase_qty", "part_number")):
            await self.invoke(ew.MATERIAL, "search_materials", {"q": "T", "q_mode": mode, "sort": sort}, {"items": []})
            body = self.fetch.await_args.kwargs["body"]
            self.assertEqual((body["q_mode"], body["sort"]), (mode, sort))
        for action, args in (("search_materials", {"q": "T", "sort": "arbitrary"}),
                             ("search_materials", {"q": "T", "q_mode": "arbitrary"}),
                             ("search_replacements", {"item_code": "T-1", "page": 0}),
                             ("search_replacements", {"item_code": "T-1", "page_size": 1000})):
            with self.assertRaises(ew.EwFailure) as exc:
                await self.invoke(ew.MATERIAL, action, args)
            self.assertEqual(exc.exception.code, "ew_invalid_arguments")

    async def test_nested_component_parameter_groups(self):
        parameters = {"电气参数": {"额定电压": {"数值": 45, "单位": "V"}},
                      "机械参数": [{"外壳宽度": "8mm", "x-API-key": "drop", "fileUrl": "drop"}]}
        result = await self.invoke(ew.MATERIAL, "component_detail", {"id": 15},
                                   {"id": 15, "unpublished_notes": "drop"}, parameters)
        self.assertEqual(result, {"component": {"id": 15},
            "parameters": {"电气参数": {"额定电压": {"数值": 45, "单位": "V"}}, "机械参数": [{"外壳宽度": "8mm"}]}})

    async def test_structured_knowledge_columns_and_citations(self):
        result = await self.kb({"工序名称": "检验", "抽检比例": 0.2, "产品分类": ["A", "B"]},
            {"id": 17, "chunks": [{"chunk_index": 1, "page_no": 3, "text": "说明", "file_url": "drop"}],
             "file_type": "pdf", "remark": "已发布示例"})
        self.assertEqual(result["repository"]["code"], "fixture_kb")
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["items"][0], {"工序名称": "检验", "抽检比例": 0.2, "产品分类": ["A", "B"]})
        self.assertEqual(result["items"][1], {"id": 17, "file_type": "pdf", "remark": "已发布示例",
            "chunks": [{"chunk_index": 1, "page_no": 3, "text": "说明"}]})
        self.assertNotIn("debug", result)

    async def test_private_metadata_and_links_in_custom_knowledge_columns(self):
        result = await self.kb({"title": "示例", "URL": "drop", "x_api-key": "drop", "objectKey": "drop",
            "private_notes": "drop", "ownerId": "drop", "metadata": {"text": "drop"},
            "任意对象": {"text": "drop"}, "第三方位置": "https://storage.invalid/file?sig=internal"})
        self.assertEqual(result["items"][0], {"title": "示例", "第三方位置": "[链接已省略]"})
        for row in ({"title": "do not release", "visibility": "private"},
                    {"title": "do not release", "hidden_fields": ["title"]},
                    {"title": "do not release", "chunks": [{"text": "draft", "isPublished": False}]}):
            with self.assertRaises(ew.EwFailure) as exc:
                await self.kb(row)
            self.assertEqual(exc.exception.code, "ew_repo_denied")

    async def test_key_echo_and_total_cap_still_apply_to_custom_columns(self):
        for row, error in (({"自定义列": "synthetic-contract-fixture"}, "ew_invalid_response"),
                           ({"自定义列": ["X"*2300]*90}, "ew_result_too_large")):
            with self.assertRaises(ew.EwFailure) as exc:
                await self.kb(row)
            self.assertEqual(exc.exception.code, error)
