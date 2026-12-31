"""Ensure navigation, authorization and MCP choose the same published HR snapshot."""
import os
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

from app import ai_hr, hr_permissions, mcp_hr


class MultiScopedBI(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AUTH_MODE="iam_direct", IAM_IDENTITY_MODE="sso_tokenkey",
                                     MAIMI_DEPLOYMENT_MODE="production-ha", IAM_PUBLIC_ORIGIN="https://example.org"))
        self.user = "M" + str(90_000_101)
        self.pins = ("a" * 64, "b" * 64)
        self.views = {"s02": ("Department <East>", self.pins[0]), "d" + "1"*16: ("West", self.pins[1])}
        self.grants = {self.user: self.pins}
        self.enterContext(patch.object(ai_hr, "_grants", return_value=self.grants))
        self.enterContext(patch.object(hr_permissions, "choices", return_value=self.views))
        self.reader = self.enterContext(patch.object(ai_hr, "_report", side_effect=lambda pin, _: pin.encode()))

    def page(self, query=""):
        req = Request(dict(type="http", method="GET", scheme="https", headers=[], path=ai_hr.REPORT_PATH,
                           query_string=query.encode(), root_path=""))
        req.state.user = dict(user_no=self.user, account_no=self.user, auth_provider="iam_direct")
        return ai_hr.dashboard(req)

    def test_only_selected_when_authorized_and_current(self):
        menu = self.page()
        self.assertEqual(menu.status_code, 200)
        self.assertIn(b"Department &lt;East&gt;", menu.body)
        self.assertNotIn(self.pins[0].encode(), menu.body)
        self.assertEqual(self.page("view=s03").status_code, 403)
        self.assertEqual(self.page("view=s02&view=s03").status_code, 404)
        self.reader.assert_not_called()
        for key, (_, pin) in self.views.items():
            self.assertEqual(self.page("view="+key).body, pin.encode())
        self.grants.clear()
        self.assertEqual(self.page("view=s02").status_code, 403)

    def test_mcp_prompts_before_disjoint_or_overlapping_reports(self):
        with patch.object(mcp_hr, "_aggregate", return_value=(["2026-01"], [(11, 1, 0)])) as read:
            for tool in ("hr_open", "hr_summary", "hr_trend"):
                out = mcp_hr.call(self.user, tool, {})
                self.assertEqual([r["view_id"] for r in out["views"]], list(self.views))
                self.assertNotIn("months", out)
                self.assertNotIn(self.pins[1], str(out))
            with self.assertRaises(HTTPException) as err:
                mcp_hr.call(self.user, "hr_summary", {"view_id": "s01"})
            self.assertEqual(err.exception.status_code, 403)
            read.assert_not_called()
            result = mcp_hr.call(self.user, "hr_summary", {"view_id": "s02"})
            read.assert_called_once_with(self.pins[0])
            self.assertEqual(result["months"][0]["active"], 11)
            self.assertTrue(result["url"].endswith("?view=s02"))

    def test_changed_publication_prevents_stale_selection(self):
        self.grants[self.user] = self.pins[::-1]
        self.assertEqual(self.page("view=s02").status_code, 503)
        self.reader.assert_not_called()
        with self.assertRaises(HTTPException) as error:
            mcp_hr.call(self.user, "hr_summary", {"view_id": "s02"})
        self.assertEqual(error.exception.status_code, 503)
