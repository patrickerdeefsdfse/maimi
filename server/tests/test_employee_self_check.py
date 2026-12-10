"""Checks project only the current employee's state; running a check never opens a host."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'gateway'))
from app import employee_self_check as service
from app.iam_oauth import IAMFailure
from starlette.requests import Request


class EmployeeDiagnostics(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.request = Request({"type":"http","method":"GET","query_string":b""})
        self.actor = object()
        self.enterContext(patch.dict(os.environ, MAIMI_DEPLOYMENT_MODE="production-ha"))
        self.enterContext(patch.object(service.cloud, "actor_for", AsyncMock(return_value=self.actor)))

    async def test_workspace_ready_drops_internal_fields(self):
        manager = AsyncMock(return_value={"route_token":"private", "origin":"private"})
        with patch.object(service.cloud, "manager", manager), patch.object(service.cloud, "owner_key", return_value="owner"):
            result = await service.employee_status(self.request, "workspace")
        manager.assert_awaited_once_with("GET", "/v1/hosts/owner")
        self.assertEqual(json.loads(result.body), {"check":"workspace","status":"ready"})

    async def test_released_workspace_and_unknown_outage_are_distinct(self):
        with patch.object(service.cloud, "owner_key", return_value="owner"):
            for error, expected, code in [(IAMFailure(409,"personal_cloud_open_required"), "inactive", 200),
                                          (TimeoutError(), "unavailable", 503)]:
                with patch.object(service.cloud,"manager",AsyncMock(side_effect=error)):
                    result = await service.employee_status(self.request, "workspace")
                self.assertEqual(json.loads(result.body)["status"], expected)
                self.assertEqual(result.status_code, code)

    async def test_account_model_catalog_is_projected(self):
        for rows, expected in [([], "empty"),([{"id":"not-exported"}], "ready")]:
            broker = Mock(models=AsyncMock(return_value={"data":rows}))
            with patch.object(service.models, "get_broker", return_value=broker):
                result = await service.employee_status(self.request, "models")
            self.assertEqual(json.loads(result.body), {"check":"models","status":expected})
            broker.models.assert_awaited_once_with(self.actor)

    def test_static_page_head_and_guide(self):
        for view in ["guide","check","check-js","help-css"]:
            page = service.help_page(self.request, view)
            head = service.help_page(Request({"type":"http","method":"HEAD"}),view)
            self.assertGreater(len(page.body),50)
            self.assertEqual(head.body,b"")
            self.assertEqual(int(head.headers["content-length"]),len(page.body))
        self.assertNotIn("<script>", service.guide_html("# Guide\n<script>"))

if __name__ == "__main__":
    unittest.main()
