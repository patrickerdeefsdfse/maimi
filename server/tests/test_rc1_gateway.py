"""Exercise both DSH loaders, authenticated revalidation and uncacheable fallbacks."""
import hashlib
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
from app import native_program_assets as assets, personal_cloud as cloud
from app.iam_oauth import IAMFailure
from app.task_network_scope import request_session, prompt_skill_names


class Response:
    status_code = 200
    headers = {"content-type": "text/javascript; charset=utf-8"}

    def __init__(self, body):
        self.body = body

    async def aiter_raw(self):
        yield self.body[:8]
        yield self.body[8:]


class DshBrowserTests(unittest.IsolatedAsyncioTestCase):
    files = assets.COMPANY_FILE + "," + assets.SETTINGS_FILE
    programs = (b"worker A\n;\n", b"worker B\n;\n")

    def setUp(self):
        key = hashlib.sha256(self.files.encode()).hexdigest()
        pins = {(len(v), hashlib.sha256(v).hexdigest()) for v in self.programs}
        active = patch.dict(assets.BATCHES, {key: pins})
        active.start()
        self.addCleanup(active.stop)

    def combo(self, revision="123456789abc", files=None):
        files = files or self.files
        query = "?" + files + "&rev=" + revision
        trailer = "//# sourceMappingURL=??" + files.replace(".js", ".js.map") + "&rev=" + revision + "\n"
        return assets.native_program_plan("GET", "/plugins/", query, {}), trailer.encode()

    async def test_two_worker_releases_and_independent_metadata_revisions(self):
        observed = set()
        for revision in ("123456789abc", "000000000000"):
            plan, suffix = self.combo(revision)
            for program in self.programs:
                body = program + suffix
                tag = 'W/"' + hashlib.sha256(body).hexdigest() + '"'
                validate = AsyncMock()
                result = await cloud.native_program_response(Response(body), validate, plan, dict(cloud.HEADERS), {})
                self.assertEqual(result.body, body)
                self.assertEqual(result.headers["etag"], tag)
                self.assertEqual(result.headers["cache-control"], "private, no-cache, must-revalidate")
                cached = await cloud.native_program_response(Response(body), validate, plan, dict(cloud.HEADERS),
                                                             {"if-none-match": tag})
                self.assertEqual(cached.status_code, 304)
                self.assertEqual(cached.body, b"")
                self.assertEqual(validate.await_count, 2)
                observed.add(tag)
        self.assertEqual(len(observed), 4)

    async def test_changed_bytes_or_unknown_order_never_return_a_cached_body(self):
        plan, suffix = self.combo()
        reordered, _ = self.combo(files=assets.SETTINGS_FILE + "," + assets.COMPANY_FILE)
        body = self.programs[0] + suffix
        for selected, data in ((plan, b"!" + body[1:]), (plan, body[:-2] + b"f\n"),
                               (plan, body + b"employee"), (reordered, body)):
            result = await cloud.native_program_response(Response(data), AsyncMock(), selected,
                                                         dict(cloud.HEADERS), {"if-none-match": "*"})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers["cache-control"], "no-store")
            self.assertNotIn("etag", result.headers)

    async def test_revoked_login_cannot_revalidate(self):
        plan, suffix = self.combo()
        expired = AsyncMock(side_effect=IAMFailure(401, "authentication_required"))
        with self.assertRaises(IAMFailure):
            await cloud.native_program_response(Response(self.programs[0] + suffix), expired, plan,
                                                dict(cloud.HEADERS), {"if-none-match": "*"})

    def test_absent_or_invalid_pins_leave_combos_uncached(self):
        from unittest.mock import Mock
        missing = Mock()
        missing.read_bytes.side_effect = FileNotFoundError()
        self.assertEqual(assets._batch_pins(missing), {})
        for raw in (b"", b"{}", b"[]", b'{"v":{"short":[-1,"bad"]}}'):
            source = Mock()
            source.read_bytes.return_value = raw
            self.assertEqual(assets._batch_pins(source), {})

    def test_only_complete_bounded_scripts(self):
        for files, headers in ((self.files, {"range": "bytes=0-10"}), (self.files + "," + assets.COMPANY_FILE, {})):
            with self.assertRaises(IAMFailure):
                assets.native_program_plan("GET", "/plugins/", "?" + files + "&rev=000000000000", headers)
        self.assertFalse(assets.native_program_plan("POST", "/plugins/", "?" + self.files + "&rev=000000000000", {}))

    async def test_install_icons_use_authenticated_worker_route(self):
        for path in ("/apple-touch-icon.png", "/favicon-dark.svg", "/icon-192.png", "/icon-512.png", "/icon-maskable-512.png"):
            self.assertTrue(any(route.path == path for route in cloud.router.routes))
            request = Request({"type": "http", "path": path, "method": "GET", "headers": [], "query_string": b""})
            with patch.object(cloud, "actor_for", AsyncMock(side_effect=IAMFailure(401, "authentication_required"))):
                with self.assertRaises(IAMFailure):
                    await cloud.native_install_icon(request)

    def test_session_prompt_still_scopes_skills_to_the_conversation(self):
        sid = "session-12345678-abcd-4000-9000-111111111111"
        request = {"sessionId": sid, "content": [{"type": "text", "text": "/sales-orders demo"}]}
        body = {"type": "client-request", "method": "session/prompt", "payload": {"args": {"request": request}}}
        self.assertEqual(request_session("/api/session/prompt", {}, body), sid)
        self.assertEqual(prompt_skill_names(request), {"sales-orders"})
