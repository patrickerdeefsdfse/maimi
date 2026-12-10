"""Exercise both DSH preview RPC versions through the company's browser entry."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
from app import personal_cloud_preview as api


class Request:
    headers = {}

    def __init__(self, method):
        self.method = method

    async def stream(self):
        yield json.dumps({"type": "client-request", "method": self.method, "rpcId": "example",
                          "payload": {"args": {"path": "example.xlsx",
                          "workspaceFileScopeId": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}}}).encode()


class NativeOffice(IsolatedAsyncioTestCase):
    actor = SimpleNamespace(user_no="user", account_no="example", auth_session_id="session")

    async def test_both_clients_use_the_current_owner_and_native_generation(self):
        for prefix in ("officeKit", "officeToPdf"):
            with self.subTest(prefix=prefix):
                request = Request(prefix + "/render")
                with patch.object(api.cloud, "actor_for", AsyncMock(return_value=self.actor)), \
                     patch.object(api.cloud, "touch_host", AsyncMock()), \
                     patch("app.workspace_office_preview.convert", AsyncMock(return_value={"bytes": 120})) as convert:
                    stream = await api.render(request)
                    result = json.loads(b"".join([chunk async for chunk in stream.body_iterator]))
                self.assertEqual(result["result"], {"ok": True, "value": {"bytes": 120}})
                self.assertEqual(convert.await_args.kwargs["generation_method"], prefix + "/generation")
                self.assertEqual(api._pending, 0)

    async def test_changed_login_returns_no_preview_bytes(self):
        changed = SimpleNamespace(user_no="other", account_no="example", auth_session_id="different")
        with patch.object(api.cloud, "actor_for", AsyncMock(side_effect=[self.actor, changed])), \
             patch("app.workspace_office_preview.convert", AsyncMock(return_value={"data": "private"})):
            result = await api.render(Request("officeKit/render"))
            entry = json.loads(b"".join([chunk async for chunk in result.body_iterator]))
        self.assertFalse(entry["result"]["ok"])
        self.assertNotIn("value", entry["result"])
        self.assertEqual(api._pending, 0)
