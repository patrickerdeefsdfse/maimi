"""Offline HR intake acceptance. Synthetic identities and data only."""
import contextlib
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import time
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
import httpx

from app import auth_middleware, cosmic_entry, hr_permissions, hr_refresh as hr, iam_oauth


ORIGIN = "https://example.invalid"
ID = "M" + str(92_000_001)
SECOND = "M" + str(92_000_002)
ACTOR = {"user_no": ID, "account_no": ID, "auth_provider": "iam_direct"}
DATA = dict(meta=dict(months=["01", "02"], latestMonth="02", baselineMonth="01"),
            dims={}, rows=[[1]], movementDims={}, movements=[[1]])
RAW = json.dumps(DATA).encode()


class HRRefresh(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        context = contextlib.ExitStack()
        self.addCleanup(context.close)
        self.root = Path(context.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.root.chmod(0o700)
        context.enter_context(patch.object(hr, "ROOT", self.root))
        context.enter_context(patch.object(hr, "locked", contextlib.nullcontext))
        self.permissions = context.enter_context(patch.object(
            hr_permissions, "show_link", AsyncMock(return_value=False)))
        context.enter_context(patch.dict(os.environ, AUTH_MODE="iam_direct", IAM_IDENTITY_MODE="sso_tokenkey",
                                         IAM_PUBLIC_ORIGIN=ORIGIN))
        self.doc("admin.json", {"admin": ID}, 0o400)
        self.doc("current.json", DATA)
        self.doc("admin.html", b"<h1>Upload</h1>")
        self.actor = dict(ACTOR)
        self.ready = self.root / "ready.json"
        app = FastAPI()
        app.include_router(cosmic_entry.router)

        @app.middleware("http")
        async def synthetic(request, call_next):
            request.state.user = self.actor
            return await call_next(request)

        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN,
                                        cookies={iam_oauth.SESSION_COOKIE:"fixture"})
        self.addAsyncCleanup(self.client.aclose)

    def doc(self, name, value, mode=0o600):
        p = self.root / name
        if p.exists():
            p.chmod(0o600)
        p.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
        p.chmod(mode)

    def state(self, label):
        self.doc("status.json", dict(status=label, progress=10, updated=datetime.now(timezone.utc).isoformat(),
                                     message="当前状态", private="not-for-output"))

    async def call(self, path="", expect=200, headers=None, **kw):
        method = "GET" if path in ("", "status", "current") else "POST"
        if headers is None:
            headers = {"X-Maimi-HR":"1", "Origin":ORIGIN}
            if path.startswith("chunk/"):
                headers["Content-Type"] = "application/octet-stream"
        response = await self.client.request(method, hr.PREFIX + path, headers=headers, **kw)
        self.assertEqual(response.status_code, expect)
        self.assertIn("no-store", response.headers["cache-control"])
        return response

    async def start(self, payload=RAW, expected=200):
        result = await self.call("start", expected, json={"size": len(payload), "sha256": sha256(payload).hexdigest()})
        if expected == 200:
            self.assertEqual(result.json()["chunk"], 524288)
            return result.json()["id"]

    async def test_private_directory_link(self):
        self.assertNotIn(hr.PREFIX, cosmic_entry.ASSETS)
        url = "/maimi/ai/"
        with patch.object(iam_oauth, "authenticate_request", AsyncMock(return_value=ACTOR)):
            response = await self.client.get(url)
            self.assertEqual(response.text.count(hr.PREFIX), 1)
            self.assertEqual(response.headers["vary"], "Cookie")
            self.assertIn("private", response.headers["cache-control"])
            self.assertEqual((await self.client.head(url)).headers["content-length"], str(len(response.content)))
        for actor in (None, {"user_no":SECOND,"account_no":SECOND,"auth_provider":"iam_direct"}):
            with patch.object(iam_oauth, "authenticate_request", AsyncMock(return_value=actor)):
                self.assertEqual((await self.client.get(url)).content, cosmic_entry.ASSETS[url][0])
        with patch.object(iam_oauth, "authenticate_request", AsyncMock(side_effect=RuntimeError)):
            self.assertNotIn(hr.PREFIX, (await self.client.get(url)).text)

    async def test_shared_directory_identity_and_independent_grants(self):
        other = dict(ACTOR, user_no=SECOND, account_no=SECOND)
        self.permissions.return_value = True
        for actor in (ACTOR, other):
            with patch.object(iam_oauth, "authenticate_request", AsyncMock(return_value=actor)) as resolve:
                content = (await self.client.get("/maimi/ai/")).text
                resolve.assert_awaited_once()
                self.assertIs(self.permissions.await_args.args[0].state.hr_portal_actor, actor)
                self.assertEqual(content.count(hr.PREFIX), int(actor == ACTOR))
                self.assertEqual(content.count("/maimi/ai/hr/permissions/"), 1)
                self.assertIn("HR 权限管理", content)

    async def test_only_authenticated_designated_admin(self):
        self.assertIn("Upload", (await self.call(headers={})).text)
        self.assertEqual((await self.call("current")).json(), DATA)
        self.actor = None
        await self.call(expect=401)
        self.actor = dict(ACTOR, user_no=SECOND, account_no=SECOND)
        for name in ("", "current", "status", "start", "chunk/invalid/0", "finish/invalid"):
            await self.call(name, 403)
        self.actor = dict(ACTOR, account_no=SECOND)
        await self.call("current", 403)
        self.actor = dict(ACTOR)
        self.client.cookies.clear()
        await self.call("current", 403)

    async def test_same_origin_and_explicit_intent(self):
        await self.call("status", 403, headers={})
        await self.call("current", 403, headers={"X-Maimi-HR":"1", "Sec-Fetch-Site":"cross-site"})
        await self.call("start", 403, headers={"X-Maimi-HR":"1", "Origin":"https://other.invalid"})
        await self.call("start", 403, headers={"Origin":ORIGIN})
        await self.call("start", 415, content=b"{}")

    async def test_unauthenticated_navigation_only(self):
        app = FastAPI()
        app.include_router(cosmic_entry.router)
        app.add_middleware(auth_middleware.PlatformAuthMiddleware)
        headers = {"accept":"text/html", "sec-fetch-mode":"navigate"}
        with patch.object(auth_middleware, "authenticate_request", AsyncMock(return_value=None)):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
                for path in (hr.PREFIX, "/maimi/ai/hr/permissions/"):
                    result = await client.get(path, headers=headers)
                    self.assertEqual(result.status_code, 401)
                    self.assertIn("no-store", result.headers["cache-control"])
                    self.assertIn("/v1/iam/login?return_to=%2Fmaimi%2Fai%2Fhr%2F", result.text)
                    for other in (await client.head(path, headers=headers), await client.get(path),
                                  await client.get(path + "current", headers=headers),
                                  await client.get(path + "?view=admin", headers=headers)):
                        self.assertEqual(other.status_code, 401)
                        self.assertIn("application/json", other.headers["content-type"])
                self.assertEqual((await client.get("/maimi/ai/hr/", headers=headers)).status_code, 303)

    async def test_status_filters_and_pending_commit(self):
        self.assertEqual((await self.call("status")).json()["status"], "idle")
        self.state("processing")
        await self.start(expected=409)
        self.assertEqual(set((await self.call("status")).json()), {"updated","message","progress","status"})
        self.state("published")
        self.doc("ready.json", RAW)
        self.assertEqual((await self.call("status")).json()["status"], "queued")
        await self.start(expected=409)

    async def test_size_and_chunk_limits(self):
        for size, expected in ((0,400),(True,400),(hr.LIMIT+1,413),(hr.LIMIT,200)):
            await self.call("start", expected, json={"size":size,"sha256":"0"*64})
        await self.call("start", 400, json={"size":1,"sha256":"q"*64})
        await self.call("start", 413, json={"large":"0"*2048})
        await self.call("chunk/invalid/0", 413, content=b"X"*(hr.CHUNK+1))

    async def test_resume_interrupted_chunk_without_overwriting_different_prefix(self):
        payload = RAW + b" " * (hr.CHUNK + 9)
        key = await self.start(payload)
        path = "chunk/" + key + "/"
        await self.call(path + "0", content=payload[:hr.CHUNK])
        partial = self.root / ".upload.bin"
        with partial.open("ab") as fp:
            fp.write(payload[hr.CHUNK:hr.CHUNK + 5])
        self.assertEqual(await self.start(payload), key)
        tail = payload[hr.CHUNK:]
        await self.call(path + "1", 409, content=b"X" * len(tail))
        self.assertEqual(partial.read_bytes(), payload[:hr.CHUNK + 5])
        await self.call(path + "1", content=tail)
        await self.call("finish/" + key)
        self.assertEqual(self.ready.read_bytes(), payload)

    async def test_replay_multi_chunk_handoff(self):
        payload = RAW + b" " * (hr.CHUNK+1)
        key = await self.start(payload)
        self.assertEqual(await self.start(payload), key)
        path = "chunk/" + key + "/"
        await self.call("finish/"+key, 409)
        await self.call(path+"1", 409, content=payload[hr.CHUNK:])
        await self.call(path+"0", 400, content=payload[:5])
        await self.call(path+"0", content=payload[:hr.CHUNK])
        await self.call(path+"0", content=payload[:hr.CHUNK])
        await self.call(path+"0", 409, content=b"X"*hr.CHUNK)
        await self.call("finish/"+key, 409)
        await self.call(path+"1", content=payload[hr.CHUNK:])
        self.assertEqual((await self.call("finish/"+key)).json(), {"status":"queued"})
        self.assertEqual(self.ready.read_bytes(), payload)
        await self.start(expected=409)
        self.ready.unlink()
        await self.call("finish/"+key)
        self.assertFalse(self.ready.exists())
        self.assertEqual((await self.call("current")).json(), DATA)

    async def test_checksum_schema_and_duplicate_keys_fail_closed(self):
        for payload, chunk in [(RAW, b"x"*len(RAW)), (b"{}", b"{}"), (b'{"x":1,"x":2}',)*2,
                               (json.dumps(dict(DATA,grants={})).encode(),)*2,
                               (b'{"n":NaN}',)*2, (b"\xff",)*2]:
            key = await self.start(payload)
            await self.call("chunk/"+key+"/0", content=chunk)
            await self.call("finish/"+key, 422)
            self.assertFalse(self.ready.exists())

    async def test_changed_ticket_and_membership(self):
        first = await self.start(RAW+b" ")
        current = await self.start()
        await self.call("chunk/"+first+"/0", 409, content=RAW)
        await self.call("chunk/"+current+"/0", content=RAW)
        self.doc("admin.json", {"admin":SECOND}, 0o400)
        await self.call("finish/"+current, 403)
        self.actor = dict(ACTOR, user_no=SECOND, account_no=SECOND)
        await self.call("finish/"+current, 409)
        self.assertFalse(self.ready.exists())

    async def test_ready_object_never_replaced(self):
        key = await self.start()
        await self.call("chunk/"+key+"/0", content=RAW)
        self.doc("ready.json", b"earlier")
        await self.call("finish/"+key,409)
        self.assertEqual(self.ready.read_bytes(), b"earlier")

    async def test_expiry_and_unavailable_resources(self):
        key = await self.start()
        with patch.object(hr.time, "time", return_value=time.time()+hr.TTL+60):
            await self.call("chunk/"+key+"/0", 409, content=RAW)
        (self.root/"current.json").unlink()
        self.assertNotIn("current.json", (await self.call("current",503)).text)
        self.doc("admin.json", b"invalid", 0o400)
        self.assertNotIn("admin.json", (await self.call(expect=503)).text)
