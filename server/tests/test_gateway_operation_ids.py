"""The gateway must describe every admitted method once without changing dispatch."""
import sys
import unittest
import warnings
from pathlib import Path

import httpx
from fastapi import FastAPI, Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
from app.main import app
from app.method_routes import method_routes
from app.observability import cluster_monitor


class GatewayOperationIds(unittest.IsolatedAsyncioTestCase):
    def schema_paths(self, gateway):
        with warnings.catch_warnings():
            warnings.filterwarnings("error", message="Duplicate Operation ID")
            paths = gateway.openapi()["paths"]
        ids = [op["operationId"] for methods in paths.values() for op in methods.values()]
        self.assertEqual(len(ids), len(set(ids)))
        return paths

    def test_gateway_keeps_each_method_public_in_the_schema(self):
        paths = self.schema_paths(app)
        expected = {
            ("get", "head"): ("/maimi/web/cosmos/{name}", "/maimi/web/web-idle.js",
                              "/maimi/web/static/{name}", "/plugins/{path}", "/assets/{path}"),
            ("get", "post"): ("/v1/personal-cloud/web/activity", "/v1/iam/web-activity",
                              "/internal/personal-cloud/model/v1/{operation}",
                              "/internal/personal-cloud/connectors/{operation}",
                              "/__megmeet/desktop/models{suffix}", "/__megmeet/tools/{path}",
                              "/__megmeet/enterprise/{path}"),
            ("get", "post", "put", "patch", "delete", "head"): (
                "/api/{path}", "/ext/{path}", "/v1/personal-cloud/native/{path}"),
        }
        for methods, routes in expected.items():
            for route in routes:
                with self.subTest(path=route):
                    self.assertEqual(set(paths[route]), set(methods))
                    for method in methods:
                        self.assertTrue(paths[route][method]["operationId"].endswith("_" + method))

    def test_cluster_monitor_asset_can_be_documented_when_enabled(self):
        gateway = FastAPI()
        cluster_monitor.install(gateway, {"MAIMI_CLUSTER_MONITOR_ENABLED": "true"})
        paths = self.schema_paths(gateway)
        self.assertEqual(set(paths["/maimi/monitor/assets/{name}"]), {"get", "head"})

    async def test_dispatch_and_complete_allow_header_survive_router_inclusion(self):
        from fastapi import APIRouter
        router = APIRouter()
        methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"]
        called = []

        @method_routes(router, "/fixture/{path:path}", methods=methods)
        async def fixture(request: Request, path: str):
            called.append((request.method, path))
            return {"ok": True}

        gateway = FastAPI()
        gateway.include_router(router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gateway),
                                     base_url="https://fixture.invalid") as client:
            for method in methods:
                response = await client.request(method, "/fixture/demo/one")
                self.assertEqual(response.status_code, 200)
            rejected = await client.options("/fixture/demo/one")
            self.assertEqual(rejected.status_code, 405)
            self.assertEqual(set(rejected.headers["allow"].split(", ")), set(methods))
        self.assertEqual(called, [(method, "demo/one") for method in methods])
