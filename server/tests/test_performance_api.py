"""Offline IAM, scoped HTML and atomic publication tests using synthetic records."""
import asyncio
import base64
from contextlib import contextmanager, ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
import zlib

from fastapi import FastAPI
import httpx

from app import db_pool, performance as api, performance_publish as pub


ORIGIN = "https://example.invalid"
ADMIN, SECOND, EAST, SAME, EMPTY, OTHER = (f"M{n:08d}" for n in range(6))
INITIAL = "a" * 32
TEMPLATE = (b'<!doctype html><!--HR_ADMIN_LINK--><script nonce="__HR_NONCE__">\n'
            b'/*__HR_PRIVATE_DATA__*/\n</script>')
UPLOAD_HEADERS = {"origin": ORIGIN, "x-maimi-hr": "1", "content-type": "application/octet-stream"}


def encoded(obj):
    return base64.b64encode(zlib.compress(json.dumps(obj).encode())).decode("ascii")


def fixture():
    names = ["East", "EastTwo", "West"]
    paths = ["MEGMEET-Team-" + n for n in names]
    people = ["Member" + n for n in names]
    bp = [{"id": "BP" + n, "name": "Contact" + n, "scopes": [n], "count": 1} for n in names]
    matrix = [{"key": n, "topDept": "Team", "subDept": n, "label": n, "total": 1} for n in names]
    flows = [
        dict(id=n, topDept="Team", subDept=n, deptPath=paths[i], matrixRowKey=n, period="period",
             employeeId=people[i], employeeName=people[i], hrbps=[bp[i]["id"]],
             hrbpNames=[bp[i]["name"]], eipUrl="", eipFdId="")
        for i, n in enumerate(names)
    ]
    history = {"d": dict(ei=people, nm=people, p=[p.replace("Team-", "Legacy-") for p in paths],
                         pos=["job"], pr=["period"], g=["C"], sp=["Lead"],
                         c=["Comment" + n for n in names], s=[]),
               "r": ";".join(f"{i},{i},{i},0,0,0,0,{i},-1" for i in range(len(names)))}
    return {
        "INLINE_DATA": dict(periods=["period"], stageOrder=["task"], stageLabels={"task": "Task"},
                            yearStages=["task"], topOrder=["Team"], splitTopDepts=["Team"],
                            matrixRows=matrix, flows=flows, hrbps=bp),
        "HRBP_SCOPES": {p["id"]: {"name": p["name"], "role": "private-role", "scopes": p["scopes"]}
                        for p in bp},
        "HIST_ALL_B64": encoded(history),
        "PROC_DATA": dict(ps=["period"], gs=["C"], tops=["Team"], paths=paths, pos=["job"],
                          sts=["ok"], sups=["Lead"], cmts=["Note" + n for n in names],
                          r=[[person, person, "Team", i, 0, 0, 0, 0, 0, i] for i, person in enumerate(people)]),
        "AI_C_D_VERDICTS": {person + "|period": dict(mismatch=True, reason="Reason" + person)
                            for person in people},
    }


def upload(data):
    lines = ["const " + k + " = " + json.dumps(v, ensure_ascii=False) + ";" for k, v in data.items()]
    return ("<script>\n" + "\n".join(lines) + "\n</script>").encode()


def decoded(text):
    items = dict(re.findall(r"^const (\w+) = (.+);$", text, re.M))
    result = {k: json.loads(items[k]) for k in pub.NAMES}
    result["HIST_ALL_B64"] = json.loads(zlib.decompress(base64.b64decode(result["HIST_ALL_B64"])))
    return result


class PerformanceApiTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory())).resolve()
        self.root.chmod(0o700)
        stack.enter_context(patch.object(pub, "ROOT", self.root))
        stack.enter_context(patch.object(pub.shutil, "disk_usage", return_value=SimpleNamespace(free=2**31)))
        stack.enter_context(patch.dict(os.environ, AUTH_MODE="iam_direct", IAM_IDENTITY_MODE="sso_tokenkey",
                                       IAM_PUBLIC_ORIGIN=ORIGIN))
        # Exercise the service's transaction boundary without any database connection.
        self.sql = []
        mutex = threading.Lock()

        @contextmanager
        def offline_transaction():
            with mutex:
                yield SimpleNamespace(execute=self.sql.append)

        stack.enter_context(patch.object(db_pool, "transaction", offline_transaction))
        grants = {ADMIN: dict(admin=True, paths=[]), SECOND: dict(admin=True, paths=[]),
                  EAST: dict(admin=False, paths=["Team-East"]), SAME: dict(admin=False, paths=["Team-East"]),
                  EMPTY: dict(admin=False, paths=["Another-East"])}
        self.cfg = dict(format=1, template=sha256(TEMPLATE).hexdigest(), aliases={"Legacy": "Team"}, grants=grants)
        pub.write(self.root / "policy.json", self.cfg)
        pub.write(self.root / "template.html", TEMPLATE)
        self.raw = upload(fixture())
        self.current = pub.generate(self.raw, INITIAL)
        pub.write(self.root / "current.json", self.current)
        self.login(ADMIN)
        self.delegate = None
        app = FastAPI()
        app.include_router(api.router)

        @app.middleware("http")
        async def actor(request, call_next):
            request.state.user = self.user
            request.state.trusted_actor = self.delegate
            return await call_next(request)

        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN)
        self.addAsyncCleanup(self.client.aclose)

    def login(self, employee):
        self.user = {"user_no": employee, "account_no": employee, "auth_provider": "iam_direct"}

    async def post(self, task, content=b"", job=None, index=None, **override):
        headers = dict(UPLOAD_HEADERS)
        if job is not None:
            headers["x-hr-upload"] = job
        if index is not None:
            headers["x-hr-index"] = str(index)
        headers.update(override)
        return await self.client.post(api.ADMIN + task, headers=headers, content=content)

    async def start(self, raw, **changes):
        obj = {"size": len(raw), "sha256": sha256(raw).hexdigest(), "revision": INITIAL}
        obj.update(changes)
        return await self.post("start", json.dumps(obj).encode())

    async def parts(self, raw, **changes):
        response = await self.start(raw, **changes)
        self.assertEqual(response.status_code, 200)
        job = response.json()["id"]
        for n, offset in enumerate(range(0, len(raw), api.CHUNK)):
            part = await self.post("part", raw[offset:offset + api.CHUNK], job, n)
            self.assertEqual(part.json(), {"next": n + 1})
        return job

    async def status(self):
        response = await self.client.get(api.ADMIN + "status")
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["cache-control"])
        return response.json()

    async def test_iam_only_identity_no_delegation_or_url_override(self):
        for path in (api.PREFIX, api.ADMIN, api.ADMIN + "status"):
            self.user = None
            self.assertEqual((await self.client.get(path)).status_code, 401)
            self.login(OTHER)
            self.assertEqual((await self.client.get(path)).status_code, 403)
            self.login(ADMIN)
            self.user["account_no"] = EAST
            self.assertEqual((await self.client.get(path)).status_code, 403)
            self.login(ADMIN)
            self.user["auth_provider"] = "alternate"
            self.assertEqual((await self.client.get(path)).status_code, 403)
            self.login(ADMIN)
            self.delegate = {"user_no": ADMIN}
            self.assertEqual((await self.client.get(path)).status_code, 403)
            self.delegate = None
            self.assertEqual((await self.client.get(path + "?user_no=" + EAST)).status_code, 403)
            response = await self.client.get(path, headers={"Authorization": "Bearer synthetic"})
            self.assertEqual(response.status_code, 403)
        with patch.dict(os.environ, IAM_IDENTITY_MODE="disabled"):
            self.assertEqual((await self.client.get(api.PREFIX)).status_code, 403)
        self.login(EAST)
        self.assertEqual((await self.client.get(api.ADMIN)).status_code, 403)
        self.assertEqual((await self.client.get(api.ADMIN + "status")).status_code, 403)
        self.assertEqual((await self.start(self.raw)).status_code, 403)
        self.assertFalse((self.root / "job.json").exists())

    async def test_only_matching_department_is_serialized_including_history_and_verdicts(self):
        self.login(EAST)
        response = await self.client.get(api.PREFIX)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(api.ADMIN, response.text)
        doc = decoded(response.text)
        self.assertEqual([r["id"] for r in doc["INLINE_DATA"]["flows"]], ["East"])
        self.assertEqual(doc["HIST_ALL_B64"]["d"]["c"], ["CommentEast"])
        self.assertEqual(doc["PROC_DATA"]["cmts"], ["NoteEast"])
        self.assertEqual(list(doc["AI_C_D_VERDICTS"]), ["MemberEast|period"])
        self.assertEqual(list(doc["HRBP_SCOPES"]), ["BPEast"])
        for hidden in ("West", "EastTwo", "private-role"):
            self.assertNotIn(hidden, json.dumps(doc))
        self.login(SAME)
        self.assertEqual((await self.client.get(api.PREFIX)).content, response.content)
        self.login(EMPTY)
        empty = decoded((await self.client.get(api.PREFIX)).text)
        self.assertEqual(empty["INLINE_DATA"]["flows"], [])
        self.assertTrue(all(not v for v in empty["PROC_DATA"].values()))
        self.assertEqual(empty["HIST_ALL_B64"]["r"], "")
        self.assertTrue(all(not v for v in empty["HIST_ALL_B64"]["d"].values()))
        self.assertFalse(empty["HRBP_SCOPES"] or empty["AI_C_D_VERDICTS"])

    async def test_admin_link_private_gzip_head_nonce_and_identity(self):
        self.assertEqual((await self.client.get(api.ADMIN)).status_code, 200)
        plain = await self.client.get(api.PREFIX, headers={"accept-encoding": "gzip;q=0, *;q=1"})
        self.assertNotIn("content-encoding", plain.headers)
        self.assertEqual(int(plain.headers["content-length"]), len(plain.content))
        self.assertIn(api.ADMIN, plain.text)
        self.assertEqual(len(decoded(plain.text)["INLINE_DATA"]["flows"]), 3)
        nonce = re.search(r'nonce="(\w+)"', plain.text).group(1)
        self.assertIn("script-src 'nonce-" + nonce + "'", plain.headers["content-security-policy"])
        self.assertNotIn("script-src 'unsafe-inline'", plain.headers["content-security-policy"])
        self.assertIn("no-store", plain.headers["cache-control"])
        self.assertIn("cookie", plain.headers["vary"].lower())
        self.assertIn("accept-encoding", plain.headers["vary"].lower())
        packed = await self.client.get(api.PREFIX, headers={"accept-encoding": "gzip"})
        self.assertEqual(packed.headers["content-encoding"], "gzip")
        self.assertEqual(packed.content, plain.content)
        head = await self.client.head(api.PREFIX, headers={"accept-encoding": "gzip"})
        self.assertEqual(head.content, b"")
        self.assertEqual(head.headers["content-length"], packed.headers["content-length"])
        self.assertEqual(head.headers["content-encoding"], "gzip")

    async def test_update_requires_same_origin_and_bounded_binary_stream(self):
        for header in ({"origin": "https://else.invalid"}, {"x-maimi-hr": "0"}, {"sec-fetch-site": "cross-site"}):
            self.assertEqual((await self.post("start", **header)).status_code, 403)
        self.assertEqual((await self.client.post(api.ADMIN + "start")).status_code, 403)
        for header in ({"content-type": "text/plain"}, {"content-encoding": "gzip"}):
            self.assertEqual((await self.post("start", **header)).status_code, 415)
        self.assertEqual((await self.post("start", b"x" * 1025)).status_code, 413)
        self.assertEqual((await self.post("part", b"x" * (api.CHUNK + 1))).status_code, 413)
        self.assertEqual((await self.post("unknown")).status_code, 404)
        for size in (0, -1, True, pub.LIMIT + 1):
            self.assertEqual((await self.start(self.raw, size=size)).status_code, 400)
        self.assertEqual((await self.start(self.raw, sha256="invalid")).status_code, 400)
        self.assertEqual((await self.start(self.raw, revision="b" * 32)).status_code, 409)
        self.assertEqual((await self.status())["phase"], "idle")

    async def test_parallel_start_only_one_wins_and_other_admin_cannot_take_job(self):
        starts = await asyncio.gather(self.start(self.raw), self.start(self.raw))
        self.assertEqual(sorted(r.status_code for r in starts), [200, 409])
        self.assertTrue(self.sql and all("pg_advisory_xact_lock" in stmt for stmt in self.sql))
        job = next(r for r in starts if r.status_code == 200).json()["id"]
        self.login(SECOND)
        for action in ("part", "cancel", "publish"):
            self.assertEqual((await self.post(action, self.raw if action == "part" else b"", job, 0)).status_code, 409)
        self.assertEqual((await self.start(self.raw)).status_code, 409)
        self.assertNotIn(job, json.dumps(await self.status()))
        self.login(ADMIN)
        self.assertEqual((await self.post("part", self.raw, job, 1)).status_code, 400)
        self.assertEqual((await self.post("part", self.raw[:-1], job, 0)).status_code, 400)
        self.assertEqual((await self.post("part", self.raw, "c" * 32, 0)).status_code, 409)
        self.assertEqual((await self.post("publish", job=job)).status_code, 400)
        self.assertEqual((await self.post("part", self.raw, job, 0)).status_code, 200)
        self.assertEqual((await self.post("part", self.raw, job, 0)).status_code, 400)
        self.assertEqual((await self.post("cancel", job=job)).status_code, 200)
        self.assertFalse(list(self.root.glob("*.part*")))
        self.assertEqual((await self.status())["phase"], "cancelled")
        self.assertEqual((await self.post("publish", job=job)).status_code, 409)

    async def test_expired_upload_is_reclaimed_without_accepting_old_chunks(self):
        job = await self.parts(self.raw)
        state = pub.meta(self.root / "job.json")
        state["time"] -= 901
        pub.write(self.root / "job.json", state)
        self.assertEqual((await self.status())["phase"], "expired")
        self.assertEqual((await self.post("publish", job=job)).status_code, 409)
        self.assertEqual((await self.start(self.raw)).status_code, 200)
        self.assertFalse(list(self.root.glob(job + ".part*")))
        self.assertEqual((await self.post("cancel", job=job)).status_code, 409)

    async def test_multiple_chunks_only_pinned_template_published_and_old_version_retained(self):
        doc = fixture()
        doc["INLINE_DATA"]["flows"][0]["title"] = "New value </script> & \u2028\u2029"
        doc["HRBP_SCOPES"][OTHER] = {"name": "New", "role": "admin", "scopes": ["Team"]}
        raw = b" " * api.CHUNK + upload(doc) + b"\n<script>unapprovedTemplateMarker()</script>"
        job = await self.parts(raw)
        self.assertEqual(len(list(self.root.glob("*.part*"))), 2)
        self.assertNotIn("New value", (await self.client.get(api.PREFIX)).text)
        self.assertEqual((await self.post("publish", job=job)).status_code, 200)
        state = await self.status()
        self.assertEqual((state["phase"], state["revision"]), ("published", job))
        self.assertEqual(pub.meta(self.root / job / "previous.json"), self.current)
        self.assertEqual(pub.meta(self.root / job / "publisher.json")["user"], ADMIN)
        self.assertTrue((self.root / INITIAL / "index.json").is_file())
        self.assertFalse(list(self.root.glob("*.part*")))
        self.assertEqual((await self.start(raw)).status_code, 409)
        self.login(OTHER)
        self.assertEqual((await self.client.get(api.PREFIX)).status_code, 403)
        self.login(EAST)
        page = (await self.client.get(api.PREFIX)).text
        self.assertIn("New value", page)
        self.assertNotIn("unapprovedTemplateMarker", page)
        self.assertEqual(page.count("</script>"), 1)
        self.assertNotIn("\u2028", page)
        self.assertEqual(decoded(page)["INLINE_DATA"]["flows"][0]["title"], doc["INLINE_DATA"]["flows"][0]["title"])
        self.assertNotIn(api.ADMIN, page)
        self.assertEqual(pub.config(), self.cfg)

    async def test_failed_or_incomplete_build_does_not_replace_previous_data(self):
        before = (await self.client.get(api.PREFIX)).content
        empty = fixture()
        empty["PROC_DATA"]["r"] = []
        no_periods = fixture()
        no_periods["INLINE_DATA"]["periods"] = []
        bad_index = fixture()
        bad_index["PROC_DATA"]["r"][0][9] = 50
        cases = [
            (self.raw, {"sha256": "0" * 64}),
            (upload(empty), {}),
            (upload(no_periods), {}),
            (upload(bad_index), {}),
            (self.raw + b"\nconst PROC_DATA = {};", {}),
            (self.raw.replace(b"const PROC_DATA = {", b'const PROC_DATA = {"r":[],', 1), {}),
            (self.raw.replace(b"const INLINE_DATA = ", b"const INLINE_DATA = callback() || ", 1), {}),
        ]
        for raw, options in cases:
            job = await self.parts(raw, **options)
            with self.assertLogs(api.LOGGER, level="WARNING"):
                self.assertEqual((await self.post("publish", job=job)).status_code, 200)
            self.assertEqual((await self.status())["phase"], "failed")
            self.assertEqual(pub.meta(self.root / "current.json"), self.current)
            self.assertEqual((await self.client.get(api.PREFIX)).content, before)
            self.assertFalse(list(self.root.glob("*.part*")))

    async def test_no_open_flows_is_valid_if_reviews_exist(self):
        doc = fixture()
        doc["INLINE_DATA"].update(flows=[], matrixRows=[], hrbps=[])
        job = await self.parts(upload(doc))
        await self.post("publish", job=job)
        self.assertEqual((await self.status())["phase"], "published")
        self.login(EAST)
        page = decoded((await self.client.get(api.PREFIX)).text)
        self.assertEqual(page["INLINE_DATA"]["flows"], [])
        self.assertEqual(page["HIST_ALL_B64"]["d"]["c"], ["CommentEast"])
        self.assertEqual(page["PROC_DATA"]["cmts"], ["NoteEast"])

    async def test_final_lock_rechecks_the_entire_policy_not_only_publisher(self):
        generate = pub.generate

        def change_scope(*args):
            current = generate(*args)
            self.cfg["grants"][EAST]["paths"] = ["Team-West"]
            pub.write(self.root / "policy.json", self.cfg)
            return current

        job = await self.parts(self.raw)
        with patch.object(pub, "generate", side_effect=change_scope), self.assertLogs(api.LOGGER, level="WARNING"):
            await self.post("publish", job=job)
        self.assertEqual((await self.status())["phase"], "failed")
        self.assertEqual(pub.meta(self.root / "current.json"), self.current)
        self.assertEqual((await self.client.get(api.PREFIX)).status_code, 503)
        self.cfg["grants"][EAST]["paths"] = ["Team-East"]
        pub.write(self.root / "policy.json", self.cfg)
        self.assertEqual((await self.client.get(api.PREFIX)).status_code, 200)

    async def test_final_lock_checks_manifest_binding_and_each_report_before_cutover(self):
        generate = pub.generate

        def damage(*args):
            current = generate(*args)
            folder = self.root / current["revision"]
            path = folder / "index.json"
            manifest = pub.meta(path)
            if change == "file":
                digest = manifest["mappings"][EMPTY]["sha256"]
                pub.write(folder / (digest + ".gz"), b"corrupt")
            elif change == "digest":
                pub.write(path, b"{}")
            else:
                if change == "source":
                    manifest["source"] = "0" * 64
                elif change == "revision":
                    manifest["revision"] = INITIAL
                elif change == "nonce":
                    manifest["mappings"][EMPTY]["nonce"] = ""
                else:
                    del manifest["mappings"][EMPTY]
                pub.write(path, manifest)
                current["index"] = sha256(pub.read(path)).hexdigest()
            return current

        for change in ("source", "revision", "nonce", "missing", "digest", "file"):
            with self.subTest(change=change):
                job = await self.parts(self.raw)
                with patch.object(pub, "generate", side_effect=damage), self.assertLogs(api.LOGGER, level="WARNING"):
                    await self.post("publish", job=job)
                self.assertEqual((await self.status())["phase"], "failed")
                self.assertEqual(pub.meta(self.root / "current.json"), self.current)
                self.assertEqual((await self.client.get(api.PREFIX)).status_code, 200)

    async def test_changed_policy_or_version_while_building_cannot_be_overwritten(self):
        generate = pub.generate

        def supersede(*args):
            built = generate(*args)
            pub.write(self.root / "current.json", another)
            return built

        another = generate(self.raw, "d" * 32)
        job = await self.parts(self.raw)
        with patch.object(pub, "generate", side_effect=supersede), self.assertLogs(api.LOGGER, level="WARNING"):
            await self.post("publish", job=job)
        self.assertEqual(pub.meta(self.root / "current.json"), another)
        self.assertEqual((await self.status())["phase"], "failed")

        def revoke(*args):
            built = generate(*args)
            del self.cfg["grants"][ADMIN]
            pub.write(self.root / "policy.json", self.cfg)
            return built

        job = await self.parts(self.raw, revision=another["revision"])
        with patch.object(pub, "generate", side_effect=revoke), self.assertLogs(api.LOGGER, level="WARNING"):
            await self.post("publish", job=job)
        self.assertEqual(pub.meta(self.root / "current.json"), another)
        self.assertEqual((await self.client.get(api.PREFIX)).status_code, 403)
        self.login(SECOND)
        self.assertEqual((await self.status())["phase"], "failed")
        self.assertEqual((await self.client.get(api.PREFIX)).status_code, 503)

    async def test_template_or_artifact_integrity_failure_is_closed(self):
        pub.write(self.root / "template.html", b"not-the-approved-template")
        job = await self.parts(self.raw)
        with self.assertLogs(api.LOGGER, level="WARNING"):
            await self.post("publish", job=job)
        self.assertEqual((await self.status())["phase"], "failed")
        self.assertEqual(pub.meta(self.root / "current.json"), self.current)
        manifest = pub.meta(self.root / INITIAL / "index.json")
        digest = manifest["mappings"][EAST]["sha256"]
        pub.write(self.root / INITIAL / (digest + ".gz"), b"untrusted")
        self.login(EAST)
        denied = await self.client.get(api.PREFIX)
        self.assertEqual(denied.status_code, 503)
        self.assertNotIn("untrusted", denied.text)
        self.login(ADMIN)
        self.assertEqual((await self.client.get(api.PREFIX)).status_code, 200)
        pub.write(self.root / INITIAL / "index.json", {"revision": INITIAL})
        self.assertEqual((await self.client.get(api.PREFIX)).status_code, 503)
