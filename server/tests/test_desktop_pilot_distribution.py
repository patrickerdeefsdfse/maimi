"""Local fixtures for Windows-only skill delivery. No real plugin code or accounts."""
import json
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, HTTPException, Request
from httpx import ASGITransport, AsyncClient

from app import personal_cloud, plugin_admin as admin, plugin_batches as batches, plugin_distribution as dist
from app import plugin_release_routes as routes, web_plugin_delivery as web


STAFF = "M" + "1" * 8
MANAGER = "M" + "2" * 8
PILOT = "maimi-desktop-pilot"
APPROVED = "4c5c3d918cbab721c2621cd3ea8fa3f9ddf061fb4b88ae5d28aef181cd1618c8"
NORMAL = "example-other-skill"


def release(key=PILOT, version="1.1.0", kind="skill"):
    return dict(plugin_key=key, version=version, kind=kind, name="Fixture", description="test",
                state="published", sha256=APPROVED if key == PILOT and version == "1.1.0" else "a" * 64)


def publication(key=PILOT):
    return {field: release(key)[field] for field in web.PUBLICATION}


def cursor(connect):
    return connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value


class DesktopPilotDistribution(unittest.IsolatedAsyncioTestCase):
    async def test_http_legacy_desktop_cannot_install_pilot_but_can_remove_it(self):
        app = FastAPI()
        app.include_router(routes.router)
        base = "/v1/plugins/distribution"
        url = base + "/" + PILOT + "/1.1.0/"
        auth = [("Authorization", "Bearer synthetic")]
        policy = ("X-Maimi-Pilot-Policy", "local-task-v2")
        pin = dict(publication(), sha256=APPROVED)
        receipt = dict(pin, client="desktop", status="installed")
        actor = {"user_no":STAFF, "organization_codes":[]}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test.invalid") as http:
            with patch.object(routes.enterprise_tasks, "_actor", AsyncMock(return_value=actor)), \
                    patch.object(dist, "_connect") as db:
                cur = cursor(db)
                for extra in ([], [(policy[0], "local-each-v1")], [policy, policy]):
                    headers = auth + extra
                    cur.fetchall.side_effect = [[dict(release(), **pin), release(NORMAL)], [pin]]
                    rows = (await http.get(base+"?client=desktop", headers=headers)).json()
                    self.assertEqual([row["plugin_key"] for row in rows["items"]], [NORMAL])
                    self.assertEqual(rows["remove"], [pin])
                    for path in ("package?client=desktop", "skill?client=desktop&sha256="+APPROVED):
                        self.assertEqual((await http.get(url+path, headers=headers)).status_code, 404)
                    self.assertEqual((await http.post(base+"/receipt", json=receipt, headers=headers)).status_code, 403)
                cur.fetchone.assert_not_called()
                cur.fetchone.side_effect = [{"kind":"skill"}, {"prior":True}, {"status":"removed"}]
                removed = await http.post(base+"/receipt", json=dict(receipt, status="removed"), headers=auth)
                self.assertEqual(removed.json(), {"saved":True,"status":"removed"})
                cur.fetchall.side_effect = [[release(NORMAL)]]
                cur.fetchone.side_effect = [{"content":b"normal"}]
                normal = await http.get(base+"/"+NORMAL+"/1.1.0/package?client=desktop",headers=auth)
                self.assertEqual(normal.content, b"normal")

    async def test_http_current_policy_never_substitutes_for_identity_or_grants(self):
        app = FastAPI()
        app.include_router(routes.router)
        base = "/v1/plugins/distribution"
        url = base + "/" + PILOT + "/1.1.0/"
        marker = {"X-Maimi-Pilot-Policy":"local-task-v2"}
        headers = {**marker, "Authorization":"Bearer synthetic"}
        pin = dict(publication(), sha256=APPROVED)
        row = dict(release(), **pin)
        receipt = dict(pin, client="desktop", status="installed")
        actor = {"user_no":STAFF, "organization_codes":[]}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test.invalid") as http:
            with patch.object(routes.enterprise_tasks, "_actor", AsyncMock(return_value=actor)), \
                    patch.object(dist, "_connect") as db:
                cur = cursor(db)
                self.assertEqual((await http.get(base+"?client=desktop",headers=marker)).status_code,403)
                self.assertEqual((await http.get(url+"package?client=web",headers=marker)).status_code,404)
                db.assert_not_called()
                cur.fetchall.side_effect = [[row], [pin], [row], [row], [row], [], []]
                cur.fetchone.side_effect = [{"content":b"archive"}, {"content":"fixture"},
                                            {"kind":"skill"}, {"status":"installed"}, {"kind":"skill"}]
                rows = (await http.get(base+"?client=desktop", headers=headers)).json()
                self.assertEqual(rows["remove"], [])
                self.assertEqual(rows["items"][0]["sha256"], APPROVED)
                package = await http.get(url+"package?client=desktop",headers=headers)
                self.assertEqual(package.content,b"archive")
                skill = await http.get(url+"skill?client=desktop&sha256="+APPROVED,headers=headers)
                self.assertEqual(skill.json()["instructions"],"fixture")
                self.assertEqual((await http.post(base+"/receipt", json=receipt, headers=headers)).status_code,200)
                # The employee grant is now gone, although the client is current.
                self.assertEqual((await http.get(url+"package?client=desktop",headers=headers)).status_code,404)
                self.assertEqual((await http.post(base+"/receipt", json=receipt, headers=headers)).status_code,403)

    def test_preflight_discloses_audience_mode_only_for_reviewed_zip(self):
        for state in ("draft", "withdrawn"):
            row = dict(release(), state=state, sha256=APPROVED)
            with patch.dict("os.environ", {"MAIMI_PILOT_DEFAULT_GRANT": "false"}, clear=False):
                report = dist._checks(row)
                self.assertTrue(report["ok"])
                notice, = [i for i in report["checks"] if i["id"] == "pilot_audience"]
                self.assertIn("试点白名单模式", notice["message"])
            with patch.dict("os.environ", {"MAIMI_PILOT_DEFAULT_GRANT": "true"}, clear=False):
                report = dist._checks(row)
                self.assertTrue(report["ok"])
                notice, = [i for i in report["checks"] if i["id"] == "pilot_audience"]
                self.assertIn("所有已登录员工", notice["message"])
                self.assertIn("本机确认", notice["message"])
            for other in (dict(row, version="2.0.0"), dict(row, sha256="b" * 64), dict(row, plugin_key=NORMAL)):
                self.assertNotIn("pilot_audience", [i["id"] for i in dist._checks(other)["checks"]])

    def test_safe_opt_in_default_and_env_gated_all_staff_rollout(self):
        # Evaluate the actual boolean predicate with SQL NULL, FALSE and TRUE.
        # Only parameter syntax differs here from PostgreSQL.
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        pinned = (PILOT, "1.1.0", "skill", APPROVED)
        self.assertEqual(dist.PILOT_RELEASE, pinned)
        # Safe rollout default (unset / false): requires explicit employee grant even for pinned ZIP.
        with patch.dict("os.environ", {}, clear=False):
            self.assertFalse(dist.pilot_default_grant_enabled())
            self.assertFalse(dist.default_pilot_grant(*pinned, "published", True))
            predicate, params = dist._effective_grant("desktop")
            self.assertEqual(predicate, "COALESCE(g.enabled, FALSE)")
            self.assertEqual(params, ())
        # All-staff mode (MAIMI_PILOT_DEFAULT_GRANT=true): pinned ZIP defaults on for desktop only.
        with patch.dict("os.environ", {"MAIMI_PILOT_DEFAULT_GRANT": "true"}, clear=False):
            for row in (pinned, (NORMAL, *pinned[1:]), (PILOT, "1.2.0", *pinned[2:]),
                        (PILOT, "1.1.0", "native", APPROVED), (*pinned[:3], "a" * 64)):
                for state, enabled in (("published", True), ("published", False),
                                       ("draft", True), ("withdrawn", False)):
                    live = state == "published" and enabled
                    self.assertEqual(dist.default_pilot_grant(*row, state, enabled), row == pinned and live)
                    for client in ("web", "desktop"):
                        predicate, params = dist._effective_grant(client)
                        sql = """SELECT r.state='published' AND p.enabled AND """ + predicate.replace("%s", "?") + """
                            FROM (SELECT ? AS plugin_key, ? AS version, ? AS kind, ? AS sha256, ? AS state) r,
                                 (SELECT ? AS enabled) p, (SELECT ? AS enabled) g"""
                        for override in (None, False, True):
                            with self.subTest(row=row, state=state, enabled=enabled, client=client, override=override):
                                value = db.execute(sql, (*params, *row, state, enabled, override)).fetchone()[0]
                                allowed = override if override is not None else row == pinned
                                self.assertEqual(bool(value), live and allowed and
                                                 (client == "desktop" or row[0] != PILOT))

    def test_default_inventory_and_bulk_preview_respect_explicit_denials(self):
        pinned = dict(release(), catalog_enabled=True, release_digest=APPROVED)
        with patch.dict("os.environ", {"MAIMI_PILOT_DEFAULT_GRANT": "true"}, clear=False):
            for override in (None, False, True):
                with patch.object(admin, "_connect") as db:
                    cur = cursor(db)
                    cur.fetchall.side_effect = [[dict(pinned, enabled=override)], [], [],
                                                [] if override is False else [pinned]]
                    row = next(r for r in admin.inventory(STAFF) if r["plugin_key"] == PILOT)
                    self.assertEqual(row["effective"], override is not False)
                    self.assertEqual(row["authorization"], "revoked" if override is False else "granted")
                    self.assertNotIn("release_digest", row)
                    self.assertEqual(row["client_states"]["web"]["sync"], "not_applicable")
            with patch.object(admin, "_connect") as db:
                cur = cursor(db)
                cur.fetchall.return_value = [dict(pinned, enabled=None, explicit_revokes=1),
                                             dict(pinned, enabled=None, version="2.0.0", explicit_grants=0)]
                rows = {r["version"]:r for r in admin.inventory("", [STAFF, MANAGER]) if r["plugin_key"] == PILOT}
                self.assertEqual(rows["1.1.0"]["grant_totals"], {"on":1, "off":1, "retained":0})
                self.assertEqual(rows["2.0.0"]["grant_totals"], {"on":0, "off":2, "retained":0})

    def test_release_metadata_is_key_scoped_and_all_versions_are_desktop_only(self):
        self.assertNotIn(PILOT, admin.DEFAULT_GRANTS)
        self.assertNotIn(PILOT, admin.BUILTINS)
        with patch.dict("os.environ", {"MAIMI_PILOT_DEFAULT_GRANT": "true"}, clear=False), \
                patch.object(dist, "_connect") as db:
            cur = cursor(db)
            cur.fetchall.return_value = [release(version="2.0.0"), release(), release(NORMAL),
                                         release("example-native", kind="native")]
            self.assertEqual([row["clients"] for row in dist.releases()],
                             [["desktop"], ["desktop"], ["web", "desktop"], ["desktop"]])
            self.assertEqual([row["plugin_key"] for row in dist.list_for_employee(STAFF, "web")], [NORMAL])
            desktop = dist.list_for_employee(STAFF, "desktop")
            self.assertEqual([row["plugin_key"] for row in desktop], [PILOT, NORMAL])
            self.assertEqual(desktop[0]["version"], "1.1.0")
            self.assertTrue(desktop[0]["package_url"].endswith("package?client=desktop"))
            self.assertIn(dist._effective_grant("desktop")[0], cur.execute.call_args.args[0])
            self.assertEqual(cur.execute.call_args.args[1][1:5], dist.PILOT_RELEASE)
            self.assertEqual(cur.execute.call_args.args[1][0], STAFF)

    def test_desktop_selects_only_compatible_authorized_pilot_before_version_order(self):
        newer = release(version="2.0.0")
        old = release(version="1.0.0")
        incompatible = [newer, old, dict(release(), sha256="b" * 64), release(kind="native")]
        with patch.object(dist, "_connect") as db, patch.object(dist, "_native_trusted", return_value=True):
            cur = cursor(db)
            cur.fetchall.return_value = [newer, release(), old, release(NORMAL, "2.0.0"), release(NORMAL)]
            rows = dist.list_for_employee(STAFF, "desktop")
            self.assertEqual([(r["plugin_key"], r["version"]) for r in rows], [(PILOT, "1.1.0"), (NORMAL, "2.0.0")])
            cur.fetchone.return_value = {"content":b"approved"}
            self.assertEqual(dist.archive_for_employee(STAFF, PILOT, "1.1.0", "desktop"), (b"approved", APPROVED))
            # A revoked or withdrawn pin is absent from the SQL result. Explicit
            # grants for other versions must not re-enable an incompatible ZIP.
            cur.fetchall.return_value = incompatible
            self.assertEqual(dist.list_for_employee(STAFF, "desktop"), [])
            for item in incompatible:
                with self.assertRaises(HTTPException) as denied:
                    dist.archive_for_employee(STAFF, PILOT, item["version"], "desktop")
                self.assertEqual(denied.exception.status_code, 404)
            cur.fetchone.return_value = {"kind":"skill"}
            with self.assertRaises(HTTPException) as denied:
                dist.record_receipt(STAFF, "desktop", PILOT, "2.0.0", newer["sha256"], "installed")
            self.assertEqual(denied.exception.status_code, 403)
            self.assertTrue(dist.record_receipt(STAFF, "desktop", PILOT, "2.0.0", newer["sha256"], "removed")["saved"])

    def test_web_cannot_read_skill_instructions_or_archive_with_a_known_digest(self):
        with patch.dict("os.environ", {"MAIMI_PILOT_DEFAULT_GRANT": "true"}, clear=False), \
                patch.object(dist, "_connect") as db:
            cur = cursor(db)
            cur.fetchall.return_value = [release()]
            with self.assertRaises(HTTPException) as denied:
                dist.skill_for_employee(STAFF, PILOT, "1.1.0", APPROVED, "web")
            self.assertEqual(denied.exception.status_code, 404)
            with self.assertRaises(HTTPException) as denied:
                dist.archive_for_employee(STAFF, PILOT, "1.1.0", "web")
            self.assertEqual(denied.exception.status_code, 404)
            cur.fetchone.assert_not_called()
            cur.fetchone.side_effect = [{"content": "fixture"}, {"content": b"archive"}, None]
            row = dist.skill_for_employee(STAFF, PILOT, "1.1.0", APPROVED, "desktop")
            self.assertEqual(row["instructions"], "fixture")
            self.assertEqual(dist.archive_for_employee(STAFF, PILOT, "1.1.0", "desktop")[0], b"archive")
            # The grant can disappear between selecting the version and returning its body.
            with self.assertRaises(HTTPException) as revoked:
                dist.archive_for_employee(STAFF, PILOT, "1.1.0", "desktop")
            self.assertEqual(revoked.exception.status_code, 404)
            self.assertIn(dist._effective_grant("desktop")[0], cur.execute.call_args.args[0])
            self.assertEqual(cur.execute.call_args.args[1][1:5], dist.PILOT_RELEASE)

    def test_web_receipts_and_stale_web_removals_are_not_advertised(self):
        with patch.object(dist, "_connect") as db:
            cur = cursor(db)
            cur.fetchone.return_value = {"kind": "skill"}
            for status in ("installed", "removed", "failed"):
                with self.assertRaises(HTTPException) as denied:
                    dist.record_receipt(STAFF, "web", PILOT, "1.1.0", "a" * 64, status)
                self.assertEqual(denied.exception.status_code, 404)
            self.assertFalse(any("INSERT INTO" in c.args[0] for c in cur.execute.call_args_list))
            old = [publication(), publication(NORMAL)]
            cur.fetchall.side_effect = [[], old, [], old]
            self.assertEqual(dist.distribution_for_employee(STAFF, "web"),
                             {"items": [], "remove": [publication(NORMAL)]})
            self.assertEqual(dist.distribution_for_employee(STAFF, "desktop"),
                             {"items": [], "remove": old})
            cur.fetchall.side_effect = None
            cur.fetchall.return_value = []
            with self.assertRaises(HTTPException) as revoked:
                dist.record_receipt(STAFF, "desktop", PILOT, "1.1.0", "a" * 64, "installed")
            self.assertEqual(revoked.exception.status_code, 403)
            saved = dist.record_receipt(STAFF, "desktop", PILOT, "1.1.0", "a" * 64, "removed")
            self.assertEqual(saved, {"saved": True, "status": "removed"})

    def test_manager_inventory_and_individual_grant_and_revoke(self):
        with patch.dict("os.environ", {"MAIMI_PILOT_DEFAULT_GRANT": "true"}, clear=False):
            for enabled in (False, True):
                with patch.object(admin, "_connect") as db:
                    cur = cursor(db)
                    cur.fetchall.side_effect = [[dict(release(), enabled=enabled, catalog_enabled=True)], [],
                                                [release()], [release()] if enabled else []]
                    row = next(r for r in admin.inventory(STAFF) if r["plugin_key"] == PILOT)
                    self.assertEqual(row["clients"], ["desktop"])
                    self.assertEqual(row["effective"], enabled)
                    self.assertEqual(row["client_states"]["web"]["sync"], "not_applicable")
                    self.assertEqual(row["client_states"]["desktop"]["sync"], "pending")
                cur = MagicMock()
                # Revoke a default (missing row), then regrant a stored denial.
                cur.fetchone.side_effect = [dict(enabled=True, state="published", kind="skill", release_digest=APPROVED),
                                            dict(enabled=False, decision_at=None) if enabled else None]
                change = admin.Change(employee=STAFF, plugin=PILOT, version="1.1.0", enabled=enabled,
                                      expected_enabled=not enabled)
                with patch.object(dist, "event") as event:
                    self.assertTrue(admin.change_in_transaction(cur, change, MANAGER))
                    event.assert_called_once_with(cur, MANAGER, PILOT, "1.1.0",
                                                  "grant" if enabled else "revoke", employee=STAFF)
                self.assertEqual(cur.execute.call_args.args[1][:4], (PILOT, "1.1.0", STAFF, enabled))

    def test_batch_revoke_and_restore_default_record_exact_changes(self):
        catalog = dict(enabled=True, state="published", kind="skill", release_digest=APPROVED)
        item = dict(employee=STAFF, plugin=PILOT, version="1.1.0")
        previous = None
        with patch.dict("os.environ", {"MAIMI_PILOT_DEFAULT_GRANT": "true"}, clear=False):
            for index, (enabled, expected) in enumerate(((True, False), (False, True), (False, False),
                                                         (True, True), (True, False)), 1):
                conn = MagicMock()
                cur = conn.cursor.return_value.__enter__.return_value
                job = dict(id=index, actor=MANAGER, enabled=enabled, intent_at=index)
                cur.fetchone.side_effect = [job, item, catalog, previous]
                with patch.object(admin, "lock_role"), patch.object(admin, "role_in_transaction",
                        return_value={"role":"manager"}), patch.object(dist, "event") as event:
                    self.assertTrue(batches.run_one(conn))
                statements = [call.args for call in cur.execute.call_args_list if len(call.args) == 2]
                grant = next(args for sql, args in statements if "INSERT INTO platform.enterprise_plugin_grants" in sql)
                self.assertEqual(grant, (PILOT, "1.1.0", STAFF, enabled, index, expected))
                self.assertEqual(cur.execute.call_args.args[1], (int(expected), int(not expected), 0, index))
                if expected:
                    event.assert_called_once_with(cur, MANAGER, PILOT, "1.1.0",
                                                  "grant" if enabled else "revoke", employee=STAFF)
                else:
                    event.assert_not_called()
                previous = dict(enabled=enabled, decision_at=index)

    def test_newer_denial_and_withdrawal_cannot_be_undone_by_stale_assignment(self):
        change = admin.Change(employee=STAFF, plugin=PILOT, version="1.1.0", enabled=True)
        for live, code in ((True, 409), (False, 404)):
            cur = MagicMock()
            cur.fetchone.side_effect = [dict(enabled=live, state="published" if live else "withdrawn",
                                             kind="skill", release_digest=APPROVED),
                                        dict(enabled=False, decision_at=3)]
            with self.assertRaises(HTTPException) as denied:
                admin.change_in_transaction(cur, change, MANAGER, decision_at=2)
            self.assertEqual(denied.exception.status_code, code)
            self.assertFalse(any("INSERT INTO" in c.args[0] for c in cur.execute.call_args_list))

    async def test_reader_catalog_hides_pilot_but_manager_can_assign_it(self):
        req = Request({"type": "http", "method": "GET"})
        req.state.user = {"auth_provider": "iam_direct", "user_no": STAFF}
        with patch.object(admin, "OWNER", None), patch.object(admin, "inventory", return_value=[
                release(), release(NORMAL)]), patch.object(admin, "lookup_role") as role:
            role.return_value = {"role": "reader"}
            self.assertEqual([r["plugin_key"] for r in (await admin.catalog(req))["items"]], [NORMAL])
            role.return_value = {"role": "manager"}
            self.assertEqual([r["plugin_key"] for r in (await admin.catalog(req))["items"]], [PILOT, NORMAL])

    async def test_cookie_cannot_claim_desktop_delivery_and_web_worker_stays_empty(self):
        req = Request({"type": "http", "method": "GET", "headers": []})
        with patch.object(routes.enterprise_tasks, "_actor", AsyncMock(return_value={
                "user_no": STAFF, "organization_codes": []})), patch.object(dist, "_connect") as db:
            with self.assertRaises(HTTPException) as denied:
                await routes.catalog(req, "desktop")
            self.assertEqual(denied.exception.status_code, 403)
            db.assert_not_called()

        async def request(operation, body):
            async def receive():
                return {"type": "http.request", "body": json.dumps(body).encode()}
            return await web.handle(Request({"type": "http", "method": "POST", "path": web.PREFIX + operation,
                                             "headers": [(b"x-maimi-owner", b"fixture")]}, receive), operation)

        actor = SimpleNamespace(user_no=STAFF)
        with patch.object(personal_cloud, "lease_actor", AsyncMock(return_value=actor)), \
                patch.object(personal_cloud, "owner_key", return_value="fixture"), patch.object(dist, "_connect") as db:
            cur = cursor(db)
            cur.fetchall.side_effect = [[release()], [], [release()]]
            result = await request("list", {})
            self.assertEqual(json.loads(result.body), {"items": [], "remove": []})
            with self.assertRaises(HTTPException) as denied:
                await request("get", publication())
            self.assertEqual(denied.exception.status_code, 404)
