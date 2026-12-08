import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import NAMESPACE_URL, uuid5

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
from app import personal_cloud as cloud, personal_cloud_web as web, personal_model_proxy as models
from app.desktop_auth import TrustedActor
from app.iam_oauth import IAMFailure
from app.main import app


class WorkspacePolicyTests(unittest.IsolatedAsyncioTestCase):
    employee = TrustedActor("QA", "QA", "QA", (), "session")

    def test_employee_workspace_keeps_its_storage_namespace(self):
        expected = uuid5(NAMESPACE_URL, "megmeet:personal-cloud:v1:QA")
        self.assertEqual(cloud.personal_workspace_id(self.employee), str(expected))
        self.assertEqual(cloud.owner_key(self.employee), expected.hex)
        with self.assertRaises(IAMFailure):
            cloud.owner_key(replace(self.employee, network_mode="confidential"))

    def test_retired_bookmark_leads_to_same_employee_login(self):
        response = web.previous_workspace_bookmark()
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/maimi/web/")
        self.assertIn("/maimi/confidential", web.PUBLIC_WEB_PATHS)
        self.assertNotIn("/v1/plugin-admin/skill-network", app.openapi()["paths"])

    async def test_stale_model_leases_rejected_before_credential_lookup(self):
        broker = models.PersonalModelBroker.__new__(models.PersonalModelBroker)
        broker.base_url = "https://model.example.invalid/v1"
        broker.actor_validator = AsyncMock(side_effect=AssertionError("lookup"))
        for field in ("network_mode", "task_network_mode"):
            with self.subTest(field=field), self.assertRaises(IAMFailure) as error:
                await broker.models(replace(self.employee, **{field: "confidential"}))
            self.assertEqual(error.exception.code, "workspace_network_mode_invalid")
        broker.actor_validator.assert_not_awaited()

    async def test_stale_native_lease_rejected_before_consuming_upload(self):
        actor = replace(self.employee, network_mode="confidential")
        receive = AsyncMock(side_effect=AssertionError("consumed body"))
        scope = {"type": "http", "method": "POST", "path": "/api/session/uploadFileBinary",
                 "query_string": b"", "headers": []}
        with patch.object(cloud, "actor_for", AsyncMock(return_value=actor)):
            with self.assertRaises(IAMFailure) as error:
                await cloud.native_http(Request(scope, receive=receive), "api/session/uploadFileBinary")
        self.assertEqual(error.exception.code, "confidential_offline_runtime_required")
        receive.assert_not_awaited()
