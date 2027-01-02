"""Two synthetic gateway instances, temporary shared assets, no real accounts."""
import asyncio
from contextlib import ExitStack
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
import threading
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
import httpx

from app import ai_hr, cosmic_entry, hr_permissions as access, hr_refresh, iam_oauth


ORIGIN = "https://unit.invalid"
HEADER = {"Origin": ORIGIN, "X-Maimi-HR": "1"}
A, B, READER, WRITER, OTHER = (f"M{i:08d}" for i in range(1,6))
IDS = [f"M{100+i:08d}" for i in range(200)]
SCOPES = {f"s{i:02d}": f"Group {i}" for i in range(1,36)}


def actor(key):
    return dict(user_no=key, account_no=key, auth_provider="iam_direct")


def write(path, doc):
    data = doc if isinstance(doc,bytes) else json.dumps(doc).encode()
    if path.exists():
        path.chmod(0o600)
    path.write_bytes(data)
    if os.name == "posix":
        path.chmod(0o400)


def publish_departments(case, labels):
    children = {"d" + sha256(s.encode()).hexdigest()[:16]: s for s in labels}
    write(case.acl / "departments.json", children)
    active = json.loads((case.report / "active.json").read_bytes())
    for key in children:
        blob = gzip.compress(("child-" + key).encode())
        digest = sha256(blob).hexdigest()
        write(case.report / (digest + ".html.gz"), blob)
        active["scopes"][key] = digest
    write(case.report / "active.json", active)
    return list(children)


class Grants(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        ctx = ExitStack()
        self.addCleanup(ctx.close)
        base = Path(ctx.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.acl = base / "policy"
        self.report = base / "report"
        self.update = base / "updates"
        self.performance = base / "performance"
        for path in (self.acl, self.acl / "history", self.report, self.update, self.performance):
            path.mkdir(mode=0o700)
        self.path = self.acl / "access.json"
        self.catalog = self.acl / "catalog.json"
        write(self.catalog, dict(managers=[A,B], scopes=SCOPES))
        write(self.path, dict(serial=1, grants={READER:"s01"}))
        write(self.acl / "permissions.html", b"Viewer grants")
        write(self.update / "admin.json", dict(admin=WRITER))
        write(self.update / "admin.html", b"Upload")
        self.publish("first")
        ctx.enter_context(patch.object(access, "ROOT", self.acl))
        ctx.enter_context(patch.object(ai_hr, "ROOT", self.report))
        ctx.enter_context(patch.object(hr_refresh, "ROOT", self.update))
        ctx.enter_context(patch.object(access.performance_publish, "ROOT", self.performance))
        # Stand-in for both replicas using the same transaction-scoped advisory lock.
        gate = threading.Lock()
        ctx.enter_context(patch.object(access,"locked",lambda:gate))
        ctx.enter_context(patch.dict(os.environ, AUTH_MODE="iam_direct", IAM_IDENTITY_MODE="sso_tokenkey",
                                     IAM_PUBLIC_ORIGIN=ORIGIN, MAIMI_DEPLOYMENT_MODE="production-ha"))
        self.live = ctx.enter_context(patch.object(
            iam_oauth, "authenticate_request", AsyncMock(side_effect=lambda req: actor(req.headers["fixture"]))))
        self.clients=[]
        for _ in range(2):
            app=FastAPI()
            app.include_router(cosmic_entry.router)

            @app.middleware("http")
            async def synthetic(request, call_next):
                user=request.headers.get("fixture")
                if user:
                    request.state.user=actor(user)
                return await call_next(request)

            client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url=ORIGIN,
                                     cookies={iam_oauth.SESSION_COOKIE:"test"})
            self.clients.append(client)
            self.addAsyncCleanup(client.aclose)

    def publish(self, month):
        scopes={}
        for key in SCOPES:
            blob=gzip.compress((month+"-"+key).encode())
            tag=sha256(blob).hexdigest()
            write(self.report/(tag+".html.gz"),blob)
            scopes[key]=tag
        write(self.report/"active.json",dict(version=2,scopes=scopes))

    async def state(self, user=A, replica=0, expect=200):
        response=await self.clients[replica].get(access.PREFIX+"state", headers={**HEADER,"fixture":user})
        self.assertEqual(response.status_code,expect)
        self.assertIn("no-store",response.headers["cache-control"])
        return response.json()

    async def edit(self, revision, action, employees, scope="", *, user=A, replica=0, expect=200, **extra):
        body=dict(revision=revision,action=action,employees=employees,**extra)
        if "scopes" not in body or scope != "":
            body["scope"] = scope
        response=await self.clients[replica].post(access.PREFIX+"apply",json=body,headers={**HEADER,"fixture":user})
        self.assertIn("no-store",response.headers["cache-control"])
        if expect is None:
            return response.status_code
        self.assertEqual(response.status_code,expect)
        return response.json()

    async def view(self, user, expect=200, replica=1):
        response=await self.clients[replica].get(ai_hr.REPORT_PATH, headers={"fixture":user,"accept-encoding":"identity"})
        self.assertEqual(response.status_code,expect)
        self.assertIn("no-store",response.headers["cache-control"])
        return response.text

    async def test_designated_managers_and_decoupled_reader_and_upload(self):
        c=self.clients[0]
        self.assertEqual((await c.get(access.PREFIX)).status_code,401)
        for user in (A,B):
            page=await c.get(access.PREFIX,headers={"fixture":user})
            csp=page.headers["content-security-policy"]
            self.assertNotIn("unsafe-inline", csp)
            self.assertIn("script-src 'nonce-", csp)
            self.assertEqual(re.sub(r' nonce="[A-Za-z0-9_-]+"', "", page.text).encode("utf-8"), access.PAGE.read_bytes())
            self.assertIn('id="export"', page.text)
            self.assertEqual((await c.get(hr_refresh.PREFIX,headers={"fixture":user})).status_code,403)
            await self.view(user,403)
            state=await self.state(user)
            self.assertEqual([s["id"] for s in state["scopes"]],list(SCOPES))
            self.assertEqual(set(state),{"grants","scopes","revision","multiEnabled","nameWarning"})
            self.assertTrue(state["nameWarning"])
            self.assertIn('id="name-warning"', page.text)
            self.assertFalse(state["multiEnabled"])
        for user in (READER,WRITER,OTHER):
            await self.state(user,expect=403)
            await self.edit(state["revision"],"add",[OTHER],"s03",user=user,expect=403)
        self.assertEqual((await c.get(hr_refresh.PREFIX,headers={"fixture":WRITER})).status_code,200)

    async def test_manager_link_and_session_checks(self):
        c=self.clients[0]
        for who in (A,B,READER,WRITER):
            with patch.object(iam_oauth,"authenticate_request",AsyncMock(return_value=actor(who))) as auth:
                body=(await c.get("/maimi/ai/")).text
                auth.assert_awaited_once()
                self.assertEqual(access.PREFIX in body,who in (A,B))
                self.assertEqual(hr_refresh.PREFIX in body,who==WRITER)
        c.cookies.clear()
        await self.state(expect=403)

    async def test_add_change_and_revoke_between_replicas(self):
        rev=(await self.state())["revision"]
        await self.view(OTHER,403)
        granted=await self.edit(rev,"add",[OTHER],"s35")
        self.assertEqual(await self.view(OTHER),"first-s35")
        self.assertEqual(await self.state(B,1),granted)
        changed=await self.edit(granted["revision"],"change",[OTHER],"s13",user=B,replica=1)
        self.assertEqual(await self.view(OTHER,replica=0),"first-s13")
        await self.edit(changed["revision"],"remove",[OTHER])
        await self.view(OTHER,403)
        await self.view(OTHER,403,replica=0)
        self.assertEqual(await self.view(READER),"first-s01")
        self.assertEqual(len(list((self.acl/'history').glob("*.json"))),3)

    async def test_month_switch_does_not_restore_revoked_or_change_grants(self):
        old=await self.state()
        new=await self.edit(old["revision"],"add",[OTHER],"s04")
        removed=await self.edit(new["revision"],"remove",[READER])
        self.publish("second")
        self.assertEqual(await self.state(B,1),removed)
        self.assertEqual(await self.view(OTHER),"second-s04")
        await self.view(READER,403)

    async def test_200_grants_batch_lifecycle(self):
        before=await self.state()
        after=await self.edit(before["revision"],"add",IDS,"s01")
        self.assertEqual(len(after["grants"]),201)
        changed=await self.edit(after["revision"],"change",IDS,"s35",user=B,replica=1)
        self.assertEqual([g["scope"] for g in changed["grants"] if g["employee"]!=READER],["s35"]*200)
        self.assertEqual(await self.view(IDS[-1],replica=0),"first-s35")
        last=await self.edit(changed["revision"],"remove",IDS)
        self.assertEqual(last["grants"],before["grants"])
        self.assertNotEqual(last["revision"],before["revision"])
        await self.view(IDS[-1],403)

    async def test_stale_revision_and_invalid_batch_are_atomic(self):
        rev=(await self.state())["revision"]
        fresh=await self.edit(rev,"change",[READER],"s03")
        baseline=self.path.read_bytes()
        await self.edit(rev,"add",IDS,"s08",expect=409,user=B,replica=1)
        rev=fresh['revision']
        await self.edit(rev,"add",IDS[:199]+[READER],"s02",expect=409)
        await self.edit(rev,"change",[READER,OTHER],"s01",expect=409)
        await self.edit(rev,"remove",[READER,OTHER],expect=409)
        for bad in (IDS+[OTHER],[],[OTHER,OTHER],[OTHER,"unknown"]):
            await self.edit(rev,"add",bad,"s02",expect=400)
        self.assertEqual(self.path.read_bytes(),baseline)
        self.assertEqual(await self.state(),fresh)

    async def test_only_viewer_grants_can_be_changed(self):
        rev=(await self.state())["revision"]
        original=self.catalog.read_bytes()
        for action,scope in (("add","manager"),("add","s36"),("manager","s01"),("add","s00")):
            await self.edit(rev,action,[OTHER],scope,expect=400)
        await self.edit(rev,"add",[OTHER],"s01",managers=[A,OTHER],expect=400)
        await self.edit(rev,"add",[OTHER],"s01")
        self.assertEqual(self.catalog.read_bytes(),original)
        await self.state(OTHER,expect=403)

    async def test_same_revision_concurrent_updates_have_one_winner(self):
        rev=(await self.state())["revision"]
        outcomes=await asyncio.gather(self.edit(rev,"add",IDS[:100],"s02",expect=None),
                    self.edit(rev,"add",IDS[100:],"s03",expect=None,user=B,replica=1))
        self.assertEqual(sorted(outcomes),[200,409])
        state=await self.state(B,1)
        self.assertEqual(len(state["grants"]),101)
        self.assertEqual(await self.state(),state)
        self.assertEqual(len(list((self.acl/'history').glob("*.json"))),1)

    async def test_scope_map_must_be_complete_unique_and_known(self):
        full=json.loads((self.report/'active.json').read_bytes())
        write(self.report/'active.json',dict(version=2,scopes={"s01":full["scopes"]["s01"]}))
        await self.view(READER,503)
        full['scopes']['s35']=full['scopes']['s01']
        write(self.report/'active.json',full)
        await self.view(READER,503)
        self.publish("third")
        write(self.path,dict(serial=1,grants={READER:"s36"}))
        await self.view(READER,503)

    async def test_admin_names_project_only_granted_people_and_never_grant_access(self):
        write(self.acl/"names.json", {READER:"示例甲", OTHER:"示例乙"})
        state = await self.state()
        self.assertEqual(state["grants"], [dict(employee=READER, scope="s01", scopes=["s01"], name="示例甲")])
        await self.view(OTHER, 403)
        await self.state(READER, expect=403)
        await self.edit(state["revision"], "add", [OTHER], "s02", name="伪造", expect=400)
        after = await self.edit(state["revision"], "add", [OTHER,WRITER], "s02")
        self.assertEqual({g["employee"]:g["name"] for g in after["grants"]},
                         {READER:"示例甲", OTHER:"示例乙", WRITER:""})
        self.assertNotIn("name", self.path.read_text())
        self.assertEqual(after, await self.state(B,1))
        write(self.acl/"names.json", {READER:READER})
        degraded = await self.state()
        self.assertTrue(degraded["nameWarning"])
        self.assertTrue(all(not g["name"] for g in degraded["grants"]))
        self.assertEqual(await self.view(READER), "first-s01")

    async def test_optional_performance_names_are_private_fallback_only(self):
        write(self.performance / "names.json", {READER:"备用甲", OTHER:"备用乙", B:"备用丙"})
        write(self.performance / "policy.json", {"grants": {OTHER: {"admin": True}}})
        state = await self.state()
        self.assertEqual([g["name"] for g in state["grants"]], ["备用甲"])
        self.assertNotIn("备用乙", str(state))
        self.assertEqual(access.choices(OTHER), {})
        await self.state(OTHER, expect=403)
        await self.view(OTHER, 403)
        write(self.acl / "names.json", {READER:"原甲"})
        granted = await self.edit(state["revision"], "add", [OTHER, WRITER], "s02")
        self.assertEqual({g["employee"]:g["name"] for g in granted["grants"]},
                         {READER:"原甲", OTHER:"备用乙", WRITER:""})
        self.assertEqual(granted, await self.state(user=B, replica=1))
        self.assertNotIn("name", self.path.read_text())
        write(self.performance / "names.json", {OTHER: OTHER})
        degraded = await self.state()
        self.assertTrue(degraded["nameWarning"])
        self.assertEqual({g["employee"]:g["name"] for g in degraded["grants"]},
                         {READER:"原甲", OTHER:"", WRITER:""})
        self.assertEqual(await self.view(OTHER), "first-s02")

    async def test_invalid_names_are_isolated_from_each_other_and_from_authority(self):
        write(self.performance / "names.json", {READER:"备用甲", OTHER:"备用乙"})
        for malformed in (b"\xff", b"[]", b"{", b'{"x":1,"x":2}', {READER:"丢弃", OTHER:" "},
                          b"[" * 1500 + b"]" * 1500):
            write(self.acl / "names.json", malformed)
            before = await self.state()
            self.assertEqual(before["grants"][0]["name"], "备用甲")
            self.assertNotIn("备用乙", str(before))
        write(self.performance / "names.json", b"{")
        after = await self.edit(before["revision"], "add", [OTHER], "s02")
        self.assertTrue(after["nameWarning"])
        self.assertEqual([g["name"] for g in after["grants"]], ["", ""])
        self.assertEqual(await self.view(OTHER), "first-s02")
        write(self.acl / "names.json", {READER:"恢复甲", OTHER:"恢复乙"})
        with patch.object(access.performance_publish, "read", side_effect=PermissionError):
            recovered = await self.state()
            self.assertNotIn("nameWarning", recovered)
            self.assertEqual([g["name"] for g in recovered["grants"]], ["恢复甲", "恢复乙"])
        write(self.path, b"{")
        await self.state(expect=503)
        await self.edit(after["revision"], "remove", [OTHER], expect=503)
        self.assertEqual(self.path.read_bytes(), b"{")

    async def test_multi_rollout_accepts_exact_marker_only_and_preserves_legacy_strings(self):
        marker = self.acl / "multi-v1.enabled"
        revision = (await self.state())["revision"]
        await self.edit(revision, "add", [OTHER], scopes=["s01", "s02"], expect=409)
        for invalid in (b"", b"1\n", b"0", b"true", b" 1"):
            write(marker, invalid)
            self.assertFalse((await self.state())["multiEnabled"])
            await self.edit(revision, "change", [READER], scopes=["s02", "s03"], expect=409)
        added = await self.edit(revision, "add", [OTHER], scopes=["s02"])
        self.assertEqual(json.loads(self.path.read_bytes())["grants"], {READER:"s01", OTHER:"s02"})
        write(marker, b"1")
        self.assertTrue((await self.state())["multiEnabled"])
        prior = self.path.read_bytes()
        with patch.object(access, "_multi_enabled", side_effect=[True, False]):
            await self.edit(added["revision"], "change", [READER], scopes=["s03","s04"], expect=409)
        self.assertEqual(self.path.read_bytes(), prior)

    async def test_multi_person_batch_lifecycle_preserves_scope_order_and_current_pins(self):
        marker = self.acl / "multi-v1.enabled"
        write(marker, b"1")
        child_label = "Group 2 / Unit"
        child, = publish_departments(self, [child_label])
        baseline = await self.state()
        scopes = [child, "s04", "s01"]
        fresh = await self.edit(baseline["revision"], "add", IDS, scopes=scopes)
        self.assertEqual(fresh, await self.state(B, 1))
        self.assertEqual(fresh["grants"][-1]["scopes"], scopes)
        self.assertEqual(json.loads(self.path.read_bytes())["grants"][IDS[0]], scopes)
        pins = ai_hr._manifest()["scopes"]
        self.assertEqual(access.resolve(pins)[READER], pins["s01"])
        self.assertEqual(access.resolve(pins)[IDS[-1]], tuple(pins[key] for key in scopes))
        self.assertEqual(access.choices(READER), {"s01": (SCOPES["s01"], pins["s01"])})
        self.assertEqual(access.choices(IDS[-1]), {
            child: (child_label, pins[child]), "s04": (SCOPES["s04"], pins["s04"]),
            "s01": (SCOPES["s01"], pins["s01"])})
        self.assertEqual(access.choices(OTHER), {})
        self.assertEqual(access.choices(None), {})
        self.assertEqual(await self.edit(fresh["revision"], "change", IDS, scopes=scopes), fresh)
        changed = await self.edit(fresh["revision"], "change", IDS, scopes=["s03","s04"], user=B, replica=1)
        self.publish("new")
        new_pins = ai_hr._manifest()["scopes"]
        self.assertEqual(access.resolve(new_pins)[IDS[0]], (new_pins["s03"], new_pins["s04"]))
        write(marker, b"0")
        self.assertEqual(list(access.choices(IDS[0])), ["s03", "s04"])
        single = await self.edit(changed["revision"], "change", [IDS[0]], "s35")
        self.assertEqual(access.resolve(new_pins)[IDS[0]], new_pins["s35"])
        removed = await self.edit(single["revision"], "remove", IDS, scopes=[])
        self.assertEqual(removed["grants"], baseline["grants"])
        self.assertEqual(access.choices(IDS[0]), {})

    async def test_multi_rejects_duplicates_malformed_and_cross_scope_batches(self):
        write(self.acl / "multi-v1.enabled", b"1")
        before = self.path.read_bytes()
        revision = (await self.state())["revision"]
        for bad in (None, [], "s02", [True], [None], [["s02"]], ["s01","s01"], ["s01","manager"]):
            await self.edit(revision, "add", [OTHER], scopes=bad, expect=400)
        await self.edit(revision, "add", [OTHER], "s01", scopes=["s02"], expect=400)
        await self.edit(revision, "add", [OTHER], ["s02"], expect=400)
        await self.edit(revision, "remove", [READER], scopes=["s01"], expect=400)
        await self.edit(revision, "add", [READER,OTHER], scopes=["s01","s02"], expect=409)
        await self.edit(revision, "change", [READER,OTHER], scopes=["s01","s02"], expect=409)
        self.assertEqual(self.path.read_bytes(), before)
        for bad in ([], ["s01"], ["s01","s01"], ["s01","missing"], ["s01",["s02"]]):
            write(self.path, dict(serial=2, grants={READER:bad}))
            await self.state(expect=503)
            with self.assertRaises(ValueError):
                access.choices(READER)

    async def test_child_requires_matching_published_generation_and_preserves_original_grants(self):
        labels = ["Group 1 / 测试组", "Group 2 / 测试组"]
        key = "d" + sha256(labels[0].encode()).hexdigest()[:16]
        before = await self.state()
        write(self.acl/"departments.json", {key:labels[0]})
        self.assertEqual(before, await self.state())
        await self.edit(before["revision"], "add", [OTHER], key, expect=400)
        children = publish_departments(self, labels)
        ready = await self.state()
        self.assertEqual(ready["grants"], before["grants"])
        self.assertEqual([g["name"] for g in ready["scopes"][-2:]], labels)
        granted = await self.edit(ready["revision"], "add", [OTHER,WRITER], children[0])
        self.assertEqual(await self.view(READER), "first-s01")
        self.assertEqual(await self.view(OTHER), "child-" + children[0])
        changed = await self.edit(granted["revision"], "change", [OTHER], children[1], user=B, replica=1)
        self.assertEqual(await self.view(OTHER,replica=0), "child-" + children[1])
        self.assertEqual(await self.view(WRITER), "child-" + children[0])
        await self.edit(changed["revision"], "remove", [OTHER])
        await self.view(OTHER,403)
        self.publish("old")
        await self.view(WRITER,503)
        await self.state(expect=503)

    async def test_mismatched_labels_missing_or_duplicate_publication_keep_children_closed(self):
        labels = ["Group 1 / A","Group 2 / A"]
        a,b = publish_departments(self, labels)
        for catalog in ({a:labels[0]}, {a:labels[1], b:labels[0]}, {a:labels[0], b:labels[1], "s01":"A"}):
            write(self.acl/"departments.json", catalog)
            await self.state(expect=503)
            await self.view(READER,503)
        write(self.acl/"departments.json", {a:labels[0], b:labels[1]})
        active = json.loads((self.report/"active.json").read_bytes())
        active["scopes"][a] = active["scopes"]["s01"]
        write(self.report/"active.json", active)
        await self.state(expect=503)
        await self.view(READER,503)
        write(self.report/"active.json", {"version":1, "scopes":active["scopes"]})
        await self.state(expect=503)

    async def test_audit_link_and_noop(self):
        before=await self.state()
        noop=await self.edit(before["revision"],"change",[READER],"s01")
        self.assertEqual(before,noop)
        self.assertFalse(list((self.acl/'history').iterdir()))
        changed=await self.edit(before["revision"],"change",[READER],"s02")
        log,=(self.acl/'history').glob("*.json")
        audit=json.loads(log.read_bytes())
        self.assertEqual(audit["actor"],A)
        self.assertEqual(audit["previous"],before["revision"])
        self.assertEqual(audit["next"],changed["revision"])
        self.assertEqual(audit["state"],dict(serial=1,grants={READER:"s01"}))

    async def test_apply_requires_same_live_manager_after_receiving_body(self):
        revision = (await self.state())["revision"]
        body = json.dumps(dict(revision=revision, action="add", employees=[OTHER], scope="s02")).encode()
        headers = {**HEADER, "fixture": A, "content-type": "application/json"}
        for code, changed in ((401, lambda _: None), (403, lambda _: actor(B)),
                              (503, iam_oauth.IAMFailure(503, "offline_failure"))):
            with self.subTest(code=code):
                self.live.side_effect = lambda _: actor(A)
                self.live.reset_mock()

                async def incoming():
                    yield body
                    self.live.side_effect = changed

                with patch.object(access, "_edit") as edit:
                    result = await self.clients[0].post(access.PREFIX + "apply", headers=headers, content=incoming())
                self.assertEqual(result.status_code, code)
                self.live.assert_awaited_once()
                edit.assert_not_called()
                self.assertEqual((await self.state())["revision"], revision)
                self.assertEqual(list((self.acl / "history").iterdir()), [])
        self.live.side_effect = lambda _: actor(A)
        await self.edit(revision, "add", [OTHER], "s02")

    async def test_origin_and_payload_validation(self):
        c=self.clients[0]
        for headers in ({"fixture":A}, {**HEADER,"fixture":A,"Origin":"https://other.invalid"},
                        {**HEADER,"fixture":A,"Sec-Fetch-Site":"cross-site"}):
            self.assertEqual((await c.post(access.PREFIX+"apply",headers=headers,json={})).status_code,403)
        headers={**HEADER,"fixture":A}
        self.assertEqual((await c.post(access.PREFIX+"apply",headers=headers,content=b"{}")).status_code,415)
        self.assertEqual((await c.post(access.PREFIX+"apply",headers=headers,json={"large":"x"*16384})).status_code,413)
