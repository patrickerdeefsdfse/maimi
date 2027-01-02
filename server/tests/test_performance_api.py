"""Offline IAM, scoped HTML and atomic publication tests using synthetic records."""
import asyncio
import base64
from contextlib import contextmanager, ExitStack
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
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
        self.live = stack.enter_context(patch.object(
            api.iam_oauth, "authenticate_request", AsyncMock(side_effect=lambda _: self.user)))
        app = FastAPI()
        app.include_router(api.router)

        @app.middleware("http")
        async def actor(request, call_next):
            request.state.user = self.user
            request.state.trusted_actor = self.delegate
            return await call_next(request)

        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN,
                                        cookies={api.iam_oauth.SESSION_COOKIE: "offline"})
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

    def snapshot_pin(self):
        index = self.root / INITIAL / "index.json"
        doc = pub.meta(index)
        return doc, doc["mappings"][ADMIN]

    def pin_index(self, doc):
        index = self.root / INITIAL / "index.json"
        pub.write(index, doc)
        pub.write(self.root / "current.json", dict(revision=INITIAL, index=sha256(pub.read(index)).hexdigest()))

    async def test_verified_lengths_allow_head_without_blob_read_or_inflation(self):
        doc, pin = self.snapshot_pin()
        raw = (await self.client.get(api.PREFIX, headers={"accept-encoding":"identity"})).content
        self.assertEqual((len(raw), sha256(raw).hexdigest()), (pin["raw_size"], pin["raw_sha256"]))
        opened = pub._opened
        accesses = []

        @contextmanager
        def stat_only(path, limit):
            with opened(path, limit) as (fh, size):
                if path.suffix == ".gz":
                    accesses.append(size)
                    yield None, size
                else:
                    yield fh, size

        with patch.object(pub, "_opened", stat_only), patch.object(pub, "_inflate", side_effect=AssertionError):
            for encoding, field in (("gzip", "size"), ("identity", "raw_size")):
                response = await self.client.head(api.PREFIX, headers={"accept-encoding":encoding})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.content, b"")
                self.assertEqual(int(response.headers["content-length"]), pin[field])
        self.assertEqual(accesses, [pin["size"]] * 2)
        for field, bad in (("size", True), ("size", pin["size"] + 1), ("raw_size", 0),
                           ("raw_size", pub.HTML_LIMIT + 1), ("raw_sha256", "?")):
            original = pin[field]
            pin[field] = bad
            self.pin_index(doc)
            self.assertEqual((await self.client.head(api.PREFIX)).status_code, 503)
            pin[field] = original
        del pin["raw_size"]
        self.pin_index(doc)
        self.assertEqual((await self.client.get(api.PREFIX)).status_code, 503)

    async def test_legacy_snapshots_and_oversized_or_damaged_gzip(self):
        doc, pin = self.snapshot_pin()
        legacy = {key:pin[key] for key in ("sha256", "nonce")}
        doc["mappings"][ADMIN] = legacy
        self.pin_index(doc)
        for encoding, field in (("gzip", "size"), ("identity", "raw_size")):
            for method in ("HEAD", "GET"):
                response = await self.client.request(method, api.PREFIX, headers={"accept-encoding":encoding})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(int(response.headers["content-length"]), pin[field])
                self.assertEqual(len(response.content), 0 if method == "HEAD" else pin["raw_size"])
        packed = gzip.compress(b"A" * 1024)
        for invalid in (packed + gzip.compress(b"B"), packed[:-4], b"invalid"):
            legacy["sha256"] = sha256(invalid).hexdigest()
            pub.write(self.root / INITIAL / (legacy["sha256"] + ".gz"), invalid)
            self.pin_index(doc)
            with patch.object(pub, "HTML_LIMIT", 1024):
                for method, encoding in (("GET", "gzip"), ("GET", "identity"), ("HEAD", "identity")):
                    response = await self.client.request(method, api.PREFIX, headers={"accept-encoding":encoding})
                    self.assertEqual(response.status_code, 503)
        doc["mappings"][ADMIN] = pin
        pin["raw_sha256"] = "0" * 64
        self.pin_index(doc)
        self.assertEqual((await self.client.get(api.PREFIX, headers={"accept-encoding":"identity"})).status_code, 503)

    async def test_identity_and_complete_policy_rechecked_after_read(self):
        self.login(EAST)
        real_read = pub.load_report
        for method, encoding in (("GET", "identity"), ("GET", "gzip"), ("HEAD", "identity")):
            for change in ("logout", "new_user", "auth_failure", "revoke", "path", "revision", "index"):
                with self.subTest(method=method, encoding=encoding, change=change):
                    def changed(*args):
                        loaded = real_read(*args)
                        if change == "logout":
                            self.live.side_effect = lambda _: None
                        elif change == "new_user":
                            self.live.side_effect = lambda _: dict(self.user, account_no=SAME, user_no=SAME)
                        elif change == "auth_failure":
                            self.live.side_effect = api.iam_oauth.IAMFailure(503, "offline_failure")
                        elif change in ("revoke", "path"):
                            cfg = pub.config()
                            if change == "revoke":
                                del cfg["grants"][EAST]
                            else:
                                cfg["grants"][EAST]["paths"] = ["Team-West"]
                            pub.write(self.root / "policy.json", cfg)
                        else:
                            pointer = dict(self.current)
                            pointer[change] = "b" * len(pointer[change])
                            pub.write(self.root / "current.json", pointer)
                        return loaded

                    self.live.reset_mock()
                    with patch.object(pub, "load_report", side_effect=changed):
                        response = await self.client.request(method, api.PREFIX, headers={"accept-encoding":encoding})
                    self.live.assert_awaited_once()
                    self.assertEqual(response.status_code, {"logout":401, "auth_failure":503}.get(change, 403))
                    self.assertNotIn("MemberEast", response.text)
                    self.assertNotIn("offline_failure", response.text)
                    self.assertNotIn("content-encoding", response.headers)
                    self.live.side_effect = lambda _: self.user
                    pub.write(self.root / "policy.json", self.cfg)
                    pub.write(self.root / "current.json", self.current)

    async def test_unique_declarations_script_escaping_and_bounded_render(self):
        doc = fixture()
        titles = '中文 "引号" </script> & \u2028 \u2029'
        doc["INLINE_DATA"]["flows"][0]["title"] = titles
        doc["INLINE_DATA"]["flows"] *= 100
        shuffled = b"\xef\xbb\xbf" + upload(dict(reversed(list(doc.items())))).replace(b"const ", b"\tconst\t")
        self.assertEqual(pub.unpack(shuffled), doc)
        for key in pub.NAMES:
            name = key.encode()
            for bad in (shuffled + b"\nconst " + name + b"={};",
                        shuffled.replace(b"const\t" + name, b"const\tMISSING")):
                with self.assertRaises(ValueError):
                    pub.unpack(bad)
        for bad in (b'"n":1e999,', b'"n":-Infinity,', b'"n":NaN,', b'"n":{"i":1,"i":2},'):
            with self.assertRaises(ValueError):
                pub.unpack(shuffled.replace(b"INLINE_DATA = {", b"INLINE_DATA = {" + bad))
        nonce, packed = pub.render(TEMPLATE.decode(), doc, False)
        rendered = gzip.decompress(packed)
        code = "\n".join("const " + key + " = " + pub.dump(doc[key]) + ";" for key in pub.NAMES)
        code = code.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
        code = code.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
        expected = TEMPLATE.decode().replace("<!--HR_ADMIN_LINK-->", "").replace("__HR_NONCE__", nonce)
        self.assertEqual(rendered, expected.replace(pub.DATA, code).encode())
        with patch.object(pub, "HTML_LIMIT", len(rendered) - 1), self.assertRaises(ValueError):
            pub.render(TEMPLATE.decode(), doc, False)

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

    async def test_publish_rechecks_live_admin_after_receiving_body(self):
        job = await self.parts(self.raw)
        for code, changed in (
            (401, lambda _: None),
            (403, lambda _: dict(self.user, user_no=SECOND, account_no=SECOND)),
            (503, api.iam_oauth.IAMFailure(503, "offline_failure")),
        ):
            with self.subTest(code=code):
                self.live.reset_mock()
                self.live.side_effect = lambda _: self.user

                async def incoming():
                    yield b" "
                    self.live.side_effect = changed

                with patch.object(api, "_publish") as publish:
                    response = await self.post("publish", incoming(), job)
                    self.assertEqual(response.status_code, code)
                    self.live.assert_awaited_once()
                    publish.assert_not_called()
                self.assertEqual(pub.meta(self.root / "current.json"), self.current)
                self.assertEqual(api._state()["phase"], "upload")
        self.live.side_effect = lambda _: self.user
        self.assertEqual((await self.post("publish", b"", job)).status_code, 200)
        self.assertEqual(pub.meta(self.root / "current.json")["revision"], job)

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
            self.assertFalse(list(self.root.glob(".building-*")))
            self.assertFalse((self.root / job).exists())

    async def test_publication_error_on_each_side_of_pointer_switch(self):
        original = pub.write
        for failure in ("mid_build", "before_switch", "after_switch"):
            with self.subTest(failure=failure):
                job = await self.parts(self.raw)
                def fail(path, content):
                    if (failure == "mid_build" and path.suffix == ".gz"
                            or failure == "before_switch" and path.name == "current.json"):
                        raise OSError("write failed")
                    original(path, content)
                    if failure == "after_switch" and path.name == "current.json":
                        raise OSError("delayed acknowledgement")
                with patch.object(pub, "write", side_effect=fail), self.assertLogs(api.LOGGER, level="WARNING"):
                    await self.post("publish", job=job)
                installed = failure == "after_switch"
                state = await self.status()
                self.assertEqual(state["phase"], "published" if installed else "failed")
                self.assertEqual(state["revision"], job if installed else INITIAL)
                self.assertEqual((self.root / job).exists(), installed)
                self.assertTrue((self.root / INITIAL / "index.json").is_file())
                self.assertFalse(list(self.root.glob(".building-*")))
                self.assertFalse(list(self.root.glob("*.part*")))
                self.assertEqual((await self.client.get(api.PREFIX)).status_code, 200)

    async def test_preexisting_revision_and_foreign_stage_never_reclaimed(self):
        job = await self.parts(self.raw)
        foreign = self.root / (".building-" + "d" * 32)
        existing = self.root / job
        for folder in (foreign, existing):
            folder.mkdir(mode=0o700)
            pub.write(folder / "index.json", b"keep")
        with self.assertLogs(api.LOGGER, level="WARNING"):
            await self.post("publish", job=job)
        self.assertEqual((await self.status())["phase"], "failed")
        self.assertEqual(pub.meta(self.root / "current.json"), self.current)
        for folder in (foreign, existing):
            self.assertEqual(pub.read(folder / "index.json"), b"keep")

    async def test_reader_keeps_old_snapshot_and_duplicate_publish_is_refused_during_build(self):
        data = fixture()
        data["INLINE_DATA"]["flows"][0]["title"] = "next-cutover"
        job = await self.parts(upload(data))
        original = pub._render
        entered, resume = threading.Event(), threading.Event()

        def delayed(*args):
            entered.set()
            if not resume.wait(15):
                raise TimeoutError
            return original(*args)

        with patch.object(pub, "_render", side_effect=delayed):
            publishing = asyncio.create_task(self.post("publish", job=job))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                self.assertEqual((await self.status())["phase"], "building")
                self.assertEqual((await self.post("publish", job=job)).status_code, 409)
                current = await self.client.get(api.PREFIX)
                self.assertEqual(current.status_code, 200)
                self.assertNotIn("next-cutover", current.text)
            finally:
                resume.set()
                await publishing
        self.assertIn("next-cutover", (await self.client.get(api.PREFIX)).text)
        self.assertFalse(list(self.root.glob(".building-*")))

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
            folder = args[3]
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
                elif change == "shared":
                    manifest["mappings"][SAME]["nonce"] = "b" * 32
                elif change == "cross_scope":
                    manifest["mappings"][EMPTY] = manifest["mappings"][ADMIN]
                elif change == "length":
                    manifest["mappings"][EMPTY]["raw_size"] += 1
                elif change == "hash":
                    manifest["mappings"][EMPTY]["raw_sha256"] = "e" * 64
                elif change == "legacy":
                    pin = manifest["mappings"][EMPTY]
                    for field in ("size", "raw_size", "raw_sha256"):
                        del pin[field]
                else:
                    del manifest["mappings"][EMPTY]
                pub.write(path, manifest)
                current["index"] = sha256(pub.read(path)).hexdigest()
            return current

        for change in ("source", "revision", "nonce", "missing", "digest", "file",
                       "shared", "cross_scope", "length", "hash", "legacy"):
            with self.subTest(change=change):
                job = await self.parts(self.raw)
                with patch.object(pub, "generate", side_effect=damage), self.assertLogs(api.LOGGER, level="WARNING"):
                    await self.post("publish", job=job)
                self.assertEqual((await self.status())["phase"], "failed")
                self.assertEqual(pub.meta(self.root / "current.json"), self.current)
                self.assertFalse((self.root / job).exists())
                self.assertFalse(list(self.root.glob(".building-*")))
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
