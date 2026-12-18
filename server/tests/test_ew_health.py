import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
from app import employee_self_check
from app.ew_origin import origin_for
from app.observability import ew_dependencies as deps
from app.observability.diagnostic_store import observations


class EwDiagnostics(unittest.IsolatedAsyncioTestCase):
    async def test_health_requests_use_no_credentials_or_redirect(self):
        calls = []
        def handle(request):
            self.assertNotIn("authorization", request.headers)
            self.assertNotIn("x-api-key", request.headers)
            calls.append(request.url.path)
            return httpx.Response(302, headers={"location": "https://elsewhere.invalid/"})

        with patch.dict(os.environ, MAIMI_EW_MATERIAL_ORIGIN="https://test.invalid"):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
                self.assertEqual(await deps.check(client, "material-selection"), "unavailable")
        self.assertEqual(calls, ["/api/health"])

    async def test_optional_integrations_and_two_distinct_incidents(self):
        with patch.dict(os.environ, MAIMI_EW_MATERIAL_ORIGIN="", MAIMI_EW_KB_ORIGIN=""):
            states = await deps.sample_dependencies()
        self.assertEqual(set(states.values()), {"not_configured"})
        view = {"coverage": {}, "alerts": []}
        deps.add_to_report(view, states)
        self.assertEqual(view["alerts"], [])
        deps.add_to_report(view, {})
        self.assertEqual(set(observations(view)), {("EW_HEALTH_UNAVAILABLE", "ew-material"),
                                                   ("EW_HEALTH_UNAVAILABLE", "ew-kb")})

    def test_only_site_managed_origins(self):
        for value in ("https://user@host", "https://host/api", "https://host/?q=x",
                      "https://host:0", "https://host#fragment", "file:///foo", "https://host:65536"):
            with self.subTest(value=value), patch.dict(os.environ, MAIMI_EW_KB_ORIGIN=value):
                with self.assertRaises(ValueError):
                    origin_for("enterprise-knowledge")

    async def test_self_check_projects_only_current_employee_grants(self):
        req = Request({"type": "http", "method": "GET", "query_string": b""})
        actor = SimpleNamespace(user_no="test-employee")
        store = SimpleNamespace(ew_binding=AsyncMock(return_value=None))
        with patch.dict(os.environ, clear=True, MAIMI_DEPLOYMENT_MODE="production-ha",
                        MAIMI_EW_MATERIAL_ORIGIN="https://material.example.invalid"), \
             patch.object(employee_self_check.cloud, "actor_for", AsyncMock(return_value=actor)), \
             patch("app.enterprise_connectors.service", return_value=SimpleNamespace(store=store)), \
             patch("app.builtin_skill_grants.granted_readonly_connectors",
                   return_value={"material-selection", "unrelated"}) as grants:
            response = await employee_self_check.employee_status(req, "ew-skills")
        grants.assert_called_once_with(actor.user_no)
        store.ew_binding.assert_awaited_once_with(actor.user_no, "material-selection")
        payload = json.loads(response.body)
        self.assertEqual(payload["granted"], ["material-selection"])
        self.assertEqual(payload["status"], "grants_checked")
        self.assertEqual(payload["configuration"]["material-selection"]["sources"],
                         {"material-selection": "binding_required"})
