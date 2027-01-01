import json
import os
import ssl
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
from app import employee_self_check, ew_tls
from app.ew_origin import origin_for
from app.observability import ew_dependencies as deps
from app.observability.alert_catalog import enrich_snapshot
from app.observability.diagnostic_store import observations


class EwDiagnostics(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(ew_tls, "_login_issue", None))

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
        with patch.dict(os.environ, MAIMI_EW_MATERIAL_ORIGIN="", MAIMI_EW_KB_ORIGIN="",
                        MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN=""):
            states = await deps.sample_dependencies()
            self.assertEqual(set(states.values()), {"not_configured"})
            self.assertEqual(states[deps.LOGIN], "not_configured")
            view = {"coverage": {}, "alerts": []}
            deps.add_to_report(view, states)
            self.assertEqual(view["alerts"], [])
            deps.add_to_report(view, {})
        self.assertEqual(set(observations(view)), {("EW_HEALTH_UNAVAILABLE", "ew-material"),
                                                   ("EW_HEALTH_UNAVAILABLE", "ew-kb")})

    async def test_login_probes_separate_origin_strictly_and_anonymously(self):
        calls = []

        def handle(request):
            self.assertEqual(request.method, "GET")
            self.assertFalse({"cookie", "authorization", "x-api-key"} & set(request.headers))
            calls.append(str(request.url))
            return httpx.Response(200)

        client = httpx.AsyncClient(transport=httpx.MockTransport(handle), cookies={"test": "synthetic"},
                                   auth=("fixture", "fixture"), headers={"x-api-key": "synthetic"})
        with patch.dict(os.environ, MAIMI_EW_MATERIAL_ORIGIN="http://material.invalid:8001",
                        MAIMI_EW_KB_ORIGIN="https://knowledge.invalid",
                        MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN="https://login.invalid:443/",
                        IAM_IDENTITY_MODE="sso_tokenkey"), patch.object(httpx, "AsyncClient", return_value=client) as make:
            states = await deps.sample_dependencies()
        self.assertIs(make.call_args.kwargs["verify"], True)
        self.assertIs(make.call_args.kwargs["trust_env"], False)
        self.assertIs(make.call_args.kwargs["follow_redirects"], False)
        self.assertCountEqual(calls, ["http://material.invalid:8001/api/health",
                                      "https://knowledge.invalid/api/health", "https://login.invalid/api/health"])
        self.assertEqual(set(states.values()), {"available"})

    async def test_login_certificate_alert_survives_ledger_and_dashboard_projection(self):
        def handle(request):
            cert = ssl.SSLCertVerificationError(1, "private certificate text")
            cert.verify_code = verify_code
            cause = OSError("private transport text")
            cause.__cause__ = cert
            raise httpx.ConnectError("transport unavailable") from cause

        with patch.dict(os.environ, IAM_IDENTITY_MODE="sso_tokenkey",
                        MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN="https://login.invalid"):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
                for verify_code, code, label in ((10, "EW_LOGIN_CERT_EXPIRED", "TLS 证书已过期"),
                                                 (62, "EW_LOGIN_CERT_INVALID", "TLS 证书校验失败")):
                    with self.subTest(verify_code=verify_code):
                        state = await deps.check(client, deps.LOGIN)
                        view = {"coverage": {}, "alerts": []}
                        deps.add_to_report(view, {"material-selection": "available", "enterprise-knowledge": "available",
                                                  deps.LOGIN: state})
                        enrich_snapshot(view["alerts"])
                        self.assertEqual(view["coverage"]["物料选型接口"], "健康接口可达")
                        self.assertEqual(view["coverage"]["物料登录入口（HTTPS）"], label)
                        self.assertEqual(observations(view), {(code, "ew-material-login"): "WARN"})
                        self.assertIn("TLS", view["alerts"][0]["catalog_title"])
                        self.assertIn("证书", view["alerts"][0]["suggested_action"])
                        self.assertNotRegex(json.dumps(view, ensure_ascii=False), "private|login.invalid")

    async def test_unexpected_legacy_probe_failure_cannot_hide_login_expiry(self):
        async def probe(client, skill):
            if skill == "material-selection":
                raise RuntimeError("private upstream text")
            return "expired" if skill == deps.LOGIN else "available"

        with patch.object(deps, "check", probe):
            states = await deps.sample_dependencies()
        self.assertEqual(states, {"material-selection": "unavailable", "enterprise-knowledge": "available",
                                  deps.LOGIN: "expired"})

    async def test_login_failure_does_not_follow_redirects_or_guess_from_error_text(self):
        def handle(request):
            self.assertEqual(str(request.url), "https://login.invalid/api/health")
            if redirect:
                return httpx.Response(302, headers={"Location": "https://elsewhere.invalid/"})
            raise httpx.ConnectError("certificate has expired")

        with patch.dict(os.environ, IAM_IDENTITY_MODE="sso_tokenkey",
                        MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN="https://login.invalid"):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle), follow_redirects=True) as client:
                for redirect in (True, False):
                    self.assertEqual(await deps.check(client, deps.LOGIN), "unavailable")
            view = {"coverage": {}, "alerts": []}
            deps.add_to_report(view, {})
            self.assertEqual(set(observations(view)), {("EW_HEALTH_UNAVAILABLE", "ew-material"),
                                                       ("EW_HEALTH_UNAVAILABLE", "ew-kb"),
                                                       ("EW_LOGIN_HEALTH_UNAVAILABLE", "ew-material-login")})

    async def test_invalid_login_setting_never_falls_back_to_legacy_origin(self):
        def reject(request):
            self.fail("Invalid login configuration must not trigger a network request")

        async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
            for url, mode in (("http://login.invalid", "sso_tokenkey"), ("https://login.invalid", "directory")):
                with patch.dict(os.environ, IAM_IDENTITY_MODE=mode, MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN=url,
                                MAIMI_EW_MATERIAL_ORIGIN="http://material.invalid:8001"):
                    self.assertEqual(await deps.check(client, deps.LOGIN), "unavailable")

    async def test_production_report_keeps_login_incident_separate_from_legacy_health(self):
        from app.observability import cluster_monitor, owner_monitor

        states = {"material-selection": "available", "enterprise-knowledge": "available", deps.LOGIN: "expired"}
        with patch.dict(os.environ, MAIMI_MONITOR_ENVIRONMENT="PRODUCTION",
                        MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN="https://login.invalid"), \
                patch.object(cluster_monitor, "sample_view", return_value={"coverage": {}, "alerts": []}), \
                patch.object(cluster_monitor, "database_view", return_value={"status": "available"}), \
                patch.object(cluster_monitor, "storage_view", return_value={"status": "available"}), \
                patch.object(owner_monitor, "collect", return_value={"status": "available", "rows": []}), \
                patch.object(deps, "sample_dependencies", AsyncMock(return_value=states)):
            report = await cluster_monitor.report()
        self.assertEqual(observations(report), {("EW_LOGIN_CERT_EXPIRED", "ew-material-login"): "WARN"})
        self.assertEqual(report["coverage"]["企业知识库接口"], "健康接口可达")
        self.assertEqual(report["coverage"]["物料登录入口（HTTPS）"], "TLS 证书已过期")
        self.assertIn("证书", report["alerts"][0]["catalog_title"])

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
