"""Local-only checks for project ports, order provisioning and browser writes."""
import asyncio
from contextlib import nullcontext
import json
import os
import threading
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from starlette.requests import Request
from app import auth_middleware, builtin_skill_grants, db_pool, desktop_auth, iam_oauth, plugin_admin
from app import project_platform as platform
from maimi_projects import meeting_flow, sales_orders
from maimi_projects.service import ACTIVE_KEYS, Context, ProjectSkillService, ProjectFailure, TOOLS


class GatewayReleaseTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.employee = "M90000001"
        self.scope = SimpleNamespace(owner="qa", session_id=str(uuid4()), epoch="qa",
                                     actor=SimpleNamespace(user_no=self.employee), fence=None)
        self.scope.identity = (self.scope.owner, self.scope.session_id)
        self.ctx = Context(self.employee, self.scope.session_id, "cloud", tuple(ACTIVE_KEYS), "fixture")

    async def test_project_lock_meeting_invocation_uses_default_ports(self):
        self.assertEqual(set(ACTIVE_KEYS), set(TOOLS).intersection(ACTIVE_KEYS))
        self.assertEqual(set(ACTIVE_KEYS), set(builtin_skill_grants.PROJECT_NAMES))
        self.assertEqual(meeting_flow.DOCX_MEDIA, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        db = platform.ProjectRuntime(None).db
        guard, tx = MagicMock(), MagicMock()
        guard.closed = False
        guard.cursor.return_value.__enter__.return_value.fetchone.return_value = {"locked": True}
        tx.cursor.return_value.__enter__.return_value.fetchone.side_effect = [
            {"epoch": self.scope.epoch, "fence": 1}, {"fence": 2}]
        def write(ctx, key, value):
            self.assertTrue(guard.autocommit)
            self.assertEqual(self.scope.fence, 2)
            self.assertEqual(key, "results")
            self.assertEqual(value[0]["id"], "meeting-requirements")
        state = SimpleNamespace(get=AsyncMock(return_value=[]), put=AsyncMock(side_effect=write),
                                lock=lambda ctx: db.lock(self.scope, AsyncMock()))
        svc = ProjectSkillService(authorize=AsyncMock(), state=state, files=None)
        with patch.object(db_pool, "dedicated", return_value=guard) as private, \
             patch.object(db_pool, "transaction", return_value=nullcontext(tx)) as pooled, \
             patch.object(platform.retention, "enabled", return_value=True), \
             patch.object(platform.retention, "access_in_transaction"), \
             patch.object(plugin_admin, "project_granted", return_value=True):
            result = await svc.invoke(self.ctx, "meeting", "requirements", {})
        self.assertEqual(result["project_result"]["connector"], "meeting")
        self.assertIsNone(self.scope.fence)
        private.assert_called_once_with()
        pooled.assert_called_once_with()
        guard.close.assert_called_once_with()
        state.put.assert_awaited_once()
        self.assertIn("pg_advisory_unlock", guard.cursor.return_value.__enter__.return_value.execute.call_args.args[0])

    async def test_cancel_during_connection_open_closes_session(self):
        db = platform.ProjectRuntime(None).db
        guard = MagicMock()
        entered, proceed = threading.Event(), threading.Event()
        def start():
            entered.set()
            proceed.wait(3)
            return guard
        async def run():
            async with db.lock(self.scope, AsyncMock()):
                self.fail("must not enter the cancelled project")
        with patch.object(db_pool, "dedicated", side_effect=start):
            job = asyncio.create_task(run())
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            job.cancel()
            proceed.set()
            with self.assertRaises(asyncio.CancelledError):
                await job
        guard.close.assert_called_once_with()
        self.assertIsNone(self.scope.fence)

    def test_both_order_skills_can_be_assigned_from_empty_catalog_and_revoked(self):
        self.assertEqual(builtin_skill_grants.EXPLICIT_PROJECTS, {"sales-orders", "sales-order-approval"})
        for key in builtin_skill_grants.EXPLICIT_PROJECTS:
            for current, desired in [(None, True), (True, False), (False, True)]:
                cursor = MagicMock()
                cursor.fetchone.side_effect = [
                    {"enabled":True, "state":None, "kind":None},
                    None if current is None else {"enabled":current, "decision_at":None}]
                body = plugin_admin.Change(plugin=key, version=plugin_admin.VERSION,
                                           employee=self.employee, enabled=desired,
                                           expected_enabled=bool(current))
                with patch("app.plugin_distribution.event") as event:
                    self.assertTrue(plugin_admin.change_in_transaction(cursor, body, "qa-admin"))
                self.assertEqual(cursor.execute.call_args_list[0].args[1][-1], "maimi-project")
                self.assertEqual(cursor.execute.call_args.args[1][:4], (key, body.version, self.employee, desired))
                self.assertEqual(event.call_args.args[4], "grant" if desired else "revoke")

    def test_bundled_order_catalog_tracks_each_current_grant(self):
        for key in [None, "sales-orders", "sales-order-approval"]:
            cursor = MagicMock()
            cursor.fetchall.side_effect = [[], [], [{"plugin_key":key, "enabled":True}] if key else []]
            visible = builtin_skill_grants._visible_bundled(cursor, self.employee)
            self.assertEqual(visible & builtin_skill_grants.EXPLICIT_PROJECTS, {key} if key else set())
            self.assertIn("meeting-documents", visible)
            self.assertIn("company-ppt-template", visible)

    async def test_after_revocation_results_and_pending_jobs_hide_project_data(self):
        stored = [{"connector": key} for key in ("meeting", "sales-orders", "sales-order-approval")]
        state = SimpleNamespace(get=AsyncMock(return_value=stored))
        svc = ProjectSkillService(authorize=AsyncMock(), state=state, files=None)
        runtime = platform.ProjectRuntime(None)
        with patch.object(plugin_admin, "project_granted", return_value=False):
            self.assertEqual(await svc.results(self.ctx), [])
            for item in stored:
                row = dict(item, job_id=uuid4(), status="completed", encrypted_result="discard")
                val = await runtime.job_value(self.scope, row)
                self.assertEqual(val["detail"], "project_not_authorized")
            for key in builtin_skill_grants.EXPLICIT_PROJECTS:
                with self.assertRaisesRegex(ProjectFailure, 'project_not_authorized'):
                    await svc.invoke(self.ctx, key, TOOLS[key][0][0], {})

    async def test_sales_status_preserves_environment_only(self):
        status = dict(oracle=dict(environment="test", target_matches=True, write_ready=True,
                                  multi_line_confirmed=True, expected_target={"host":"fixture.invalid"},
                                  missing_configuration=[]), recognition={}, approval_configured=False,
                      archive_configured=False, approval_procedure="qa-only-procedure")
        svc = SimpleNamespace(sales_orders=AsyncMock(return_value=status), _authorize=AsyncMock(),
                              _save_result=AsyncMock(side_effect=lambda ctx, card: {"project_result":card}))
        response = await sales_orders.invoke(svc, self.ctx, "status", {})
        data = json.dumps(response, ensure_ascii=False)
        self.assertIn("测试环境", data)
        self.assertNotIn("fixture.invalid", data)
        self.assertNotIn("qa-only-procedure", data)
        self.assertEqual(response["order_result"]["oracle"]["environment"], "test")

    def test_cookie_origin_and_bearer_only_compatibility(self):
        origin = "https://gateway.example"
        cookie = (b"cookie", (iam_oauth.SESSION_COOKIE+"=fixture").encode())
        same = (b"origin", origin.encode())
        def allowed(headers, method="POST"):
            return auth_middleware.browser_write_allowed(Request({"type":"http","method":method,"headers":headers}))
        with patch.dict(os.environ, IAM_PUBLIC_ORIGIN=origin):
            self.assertTrue(allowed([cookie, same]))
            self.assertTrue(allowed([cookie], "GET"))
            self.assertTrue(allowed([]))
            self.assertFalse(allowed([cookie]))
            self.assertFalse(allowed([cookie, same, (b"sec-fetch-site", b"cross-site")]))
            self.assertFalse(allowed([cookie, (b"origin", b"https://other.example")]))

    async def test_login_start_capacity_and_redis_failure(self):
        redis = AsyncMock()
        redis.eval.side_effect = [1, -1, 0, ConnectionError("fixture unavailable")]
        store = desktop_auth.RedisDesktopStore(redis)
        args = ("fixture", "example", "test")
        await store.create(*args)
        self.assertGreaterEqual(store.PEER_LIMIT, 600)
        self.assertEqual(redis.eval.call_args.args[1], 4)
        for expected in (429, 503):
            with self.assertRaises(iam_oauth.IAMFailure) as caught:
                await store.create(*args)
            self.assertEqual(caught.exception.status, expected)
        with patch.object(iam_oauth.IAMConfig, "from_env", return_value=MagicMock()), \
             patch.object(iam_oauth, "_acquire_store", new=AsyncMock(return_value=("fixture", 0, MagicMock()))), \
             patch.object(iam_oauth, "_close_store", new=AsyncMock()):
            with self.assertRaises(iam_oauth.IAMFailure) as caught:
                await iam_oauth._with_service(lambda service: store.create(*args))
            self.assertEqual(caught.exception.status, 503)
            self.assertEqual(caught.exception.code, "iam_session_store_unavailable")
