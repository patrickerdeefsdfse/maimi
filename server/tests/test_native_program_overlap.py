"""Concurrent browser program requests through the real proxy with a synthetic worker."""
import asyncio
from collections import Counter
from contextvars import ContextVar
from dataclasses import replace
import gzip
import hashlib
import unittest
from unittest.mock import patch

import httpx
from starlette.requests import Request

from app import native_program_assets as assets, personal_cloud as cloud
from app.desktop_auth import TrustedActor
from app.iam_oauth import IAMFailure


EMPLOYEE = TrustedActor("demo", "demo", "Demo", (), "session")
FILES = assets.COMPANY_FILE + "," + assets.SETTINGS_FILE
REQUEST = ContextVar("synthetic_request")


class ProgramOverlap(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.program = b"reviewed program A;\n"
        self.alternate = b"reviewed program B;\n"
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.entered = asyncio.Event()
        self.expected = 2
        self.checks = Counter()
        self.leases = Counter()
        self.revoked = set()
        self.hosts = []
        self.reads = []
        self.clients = []
        self.extra = {}
        self.status = 200
        self.worker_body = None
        self.install()

    def install(self):
        pins = {(len(p), hashlib.sha256(p).hexdigest()) for p in (self.program, self.alternate)}
        self.enterContext(patch.dict(assets.BATCHES, {hashlib.sha256(FILES.encode()).hexdigest(): pins}))
        self.enterContext(patch.object(cloud, "_compressed_assets", cloud.OrderedDict()))
        self.enterContext(patch.object(cloud, "actor_for", self.actor))
        self.enterContext(patch.object(cloud, "ensure_personal_workspace", lambda actor: None))
        self.enterContext(patch.object(cloud, "touch_host", self.host))
        self.enterContext(patch.object(cloud, "lease_actor", self.lease))
        self.enterContext(patch.object(cloud.retention, "enabled", return_value=False))
        self.enterContext(patch.object(cloud.personal_cloud_transport, "client", self.client))

    async def asyncTearDown(self):
        self.assertTrue(all(client.is_closed for client in self.clients))
        self.assertFalse(cloud._program_reads)

    async def actor(self, request):
        name, actor, *_ = REQUEST.get()
        self.checks[name] += 1
        if (name, "actor") in self.revoked:
            raise IAMFailure(401, "authentication_required")
        return actor

    async def host(self, request, actor, *, include_lease):
        name, _, lease, route, origin = REQUEST.get()
        self.hosts.append(name)
        return {"origin": origin, "route_token": route}, lease, 9999

    async def lease(self, value):
        name, actor, lease, *_ = REQUEST.get()
        self.assertEqual(value, lease)
        self.leases[name] += 1
        if len(self.leases) == self.expected:
            self.entered.set()
        if (name, "lease") in self.revoked:
            raise IAMFailure(401, "personal_cloud_lease_expired")
        return actor

    def client(self, kind, timeout):
        self.assertEqual(kind, "worker")
        client = httpx.AsyncClient(transport=httpx.MockTransport(self.worker), trust_env=False)
        self.clients.append(client)
        return client

    async def worker(self, request):
        self.reads.append(request)
        self.started.set()
        await self.release.wait()
        data = self.worker_body
        if data is None:
            data = self.program + self.plan(request.url.query.decode()).trailer
        if callable(data):
            data = data(REQUEST.get()[0])
        return httpx.Response(self.status, headers={"content-type": "text/javascript; charset=utf-8",
                                                   "etag": '"untrusted"', **self.extra},
                              stream=httpx.ByteStream(data))

    def plan(self, query):
        return assets.native_program_plan("GET", "/plugins/", query, {})

    async def get(self, name, *, actor=EMPLOYEE, lease="lease", route="route", origin="http://worker.invalid",
                  revision="123456789abc", headers=None, body=b"", files=FILES, direct=False):
        REQUEST.set((name, actor, lease, route, origin))
        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}
        path = "plugins/" + (files if direct else "")
        query = f"rev={revision}" if direct else f"?{files}&rev={revision}"
        scope = {"type": "http", "method": "GET", "scheme": "https", "server": ("example.test", 443),
                 "path": cloud.PREFIX + "/native/" + path, "query_string": query.encode(),
                 "headers": [(k.encode(), v.encode()) for k, v in (headers or {}).items()]}
        return await cloud.native_http(Request(scope, receive), path)

    async def overlapping(self, *options):
        self.expected = len(options)
        first = asyncio.create_task(self.get(0, **options[0]))
        await asyncio.wait_for(self.started.wait(), 2)
        others = [asyncio.create_task(self.get(i, **opt)) for i, opt in enumerate(options[1:], 1)]
        await asyncio.wait_for(self.entered.wait(), 2)
        return [first, *others]

    async def test_same_read_distinct_validators_and_encodings(self):
        body = self.program + self.plan(f"?{FILES}&rev=123456789abc").trailer
        tag = 'W/"' + hashlib.sha256(body).hexdigest() + '"'
        tasks = await self.overlapping({}, {"headers": {"if-none-match": tag}},
                                       {"headers": {"accept-encoding": "gzip"}},
                                       {"headers": {"if-none-match": '"untrusted"'}})
        self.release.set()
        plain, current, zipped, unrelated = await asyncio.gather(*tasks)
        self.assertEqual(len(self.reads), 1)
        self.assertCountEqual(self.hosts, range(4))
        self.assertEqual(self.checks, {i: 2 for i in range(4)})
        self.assertEqual(self.leases, {0: 1, 1: 2, 2: 2, 3: 2})
        self.assertEqual((current.status_code, current.body), (304, b""))
        self.assertEqual(plain.body, body)
        self.assertEqual(unrelated.body, body)
        self.assertEqual(gzip.decompress(zipped.body), body)
        for reply in (plain, current, unrelated, zipped):
            self.assertEqual(reply.headers["etag"], tag)
            self.assertEqual(reply.headers["cache-control"], "private, no-cache, must-revalidate")
            self.assertEqual(reply.headers.get("content-encoding"), "gzip" if reply is zipped else None)

    async def test_same_metadata_after_read_rechecks_the_worker(self):
        self.release.set()
        first = await self.get(0)
        self.program = self.alternate
        next_reply = await self.get(1, headers={"if-none-match": first.headers["etag"]})
        self.assertEqual(len(self.reads), 2)
        self.assertEqual(next_reply.status_code, 200)
        self.assertNotEqual(first.headers["etag"], next_reply.headers["etag"])
        self.assertTrue(next_reply.body.startswith(self.alternate))

    async def test_direct_reviewed_module_uses_only_the_locally_verified_digest(self):
        self.worker_body = self.program
        pin = (len(self.program), hashlib.sha256(self.program).hexdigest())
        params = {"files": assets.COMPANY_FILE, "direct": True, "headers": {"accept-encoding": "gzip"}}
        with patch.dict(assets.PUBLIC_ASSETS, {assets.COMPANY_FILE: pin}):
            tasks = await self.overlapping(params, params)
            self.release.set()
            replies = await asyncio.gather(*tasks)
        self.assertEqual(len(self.reads), 1)
        self.assertEqual(list(cloud._compressed_assets), [bytes.fromhex(pin[1])])
        self.assertTrue(all(gzip.decompress(reply.body) == self.program for reply in replies))

    async def test_employee_session_lease_route_and_request_boundaries(self):
        tasks = await self.overlapping({}, {"actor": replace(EMPLOYEE, user_no="other")},
                                       {"actor": replace(EMPLOYEE, auth_session_id="other")},
                                       {"lease": "other"}, {"route": "other"}, {"origin": "http://second.invalid"},
                                       {"revision": "0123456789ab"}, {"headers": {"accept": "text/javascript"}},
                                       {"headers": {"authorization": "Bearer synthetic"}},
                                       {"headers": {"cache-control": "no-store"}}, {"body": b"query"})
        self.release.set()
        replies = await asyncio.gather(*tasks)
        self.assertTrue(all(reply.status_code == 200 for reply in replies))
        self.assertEqual(len(self.reads), len(tasks))

    async def test_revoked_waiters_receive_no_body_or_304(self):
        tasks = await self.overlapping({}, {"headers": {"if-none-match": "*"}}, {}, {})
        self.revoked.update({(1, "lease"), (2, "actor")})
        self.release.set()
        leader, lease, actor, other = await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual(len(self.reads), 1)
        self.assertEqual((lease.status, actor.status), (401, 401))
        self.assertEqual(leader.body, other.body)

    async def test_unreviewed_bytes_are_never_shared(self):
        self.worker_body = lambda name: f"private response {name}".encode()
        tasks = await self.overlapping({}, {"headers": {"if-none-match": "*"}})
        self.release.set()
        replies = await asyncio.gather(*tasks)
        self.assertEqual(len(self.reads), 2)
        for i, reply in enumerate(replies):
            self.assertEqual(reply.body, self.worker_body(i))
            self.assertEqual(reply.headers["cache-control"], "no-store")
            self.assertNotIn("etag", reply.headers)

    async def test_private_metadata_forces_an_independent_fetch(self):
        for extra in ({"content-disposition": "attachment"}, {"cache-control": "private, no-store"},
                      {"set-cookie": "test=synthetic"}, {"content-type": "text/javascript; name=demo"}):
            with self.subTest(extra=extra):
                self.extra = extra
                self.reads.clear()
                self.leases.clear()
                self.started.clear()
                self.entered.clear()
                self.release.clear()
                tasks = await self.overlapping({}, {})
                self.release.set()
                await asyncio.gather(*tasks)
                self.assertEqual(len(self.reads), 2)

    async def test_unknown_combo_is_not_even_queued_for_sharing(self):
        self.worker_body = b"unknown module"
        files = assets.COMPANY_FILE + ",@demo/unknown/client.js"
        tasks = await self.overlapping({"files": files}, {"files": files})
        self.assertFalse(cloud._program_reads)
        self.release.set()
        replies = await asyncio.gather(*tasks)
        self.assertTrue(all(reply.headers["cache-control"] == "no-store" for reply in replies))
        self.assertEqual(len(self.reads), 2)

    async def test_timeout_rechecks_lease_then_fetches_directly(self):
        with patch.object(cloud, "NATIVE_CHECK_SECONDS", 0):
            tasks = await self.overlapping({}, {})
            async def fallback_started():
                while len(self.reads) < 2:
                    await asyncio.sleep(0)
            await asyncio.wait_for(fallback_started(), 2)
            self.assertEqual(self.leases[1], 2)
            self.release.set()
            await asyncio.gather(*tasks)
        self.assertEqual(len(self.reads), 2)

    async def test_registry_saturation_keeps_the_independent_path_available(self):
        slots = {i: None for i in range(32)}
        with patch.object(cloud, "_program_reads", slots):
            tasks = await self.overlapping({}, {})
            self.assertEqual(len(slots), 32)
            self.release.set()
            await asyncio.gather(*tasks)
        self.assertEqual(len(self.reads), 2)

    async def test_waiter_cancellation_leaves_the_read_alive(self):
        first, second, third = await self.overlapping({}, {}, {})
        second.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await second
        self.release.set()
        self.assertEqual((await first).body, (await third).body)
        self.assertEqual(len(self.reads), 1)

    async def test_cancelled_leader_triggers_private_retry(self):
        first, second = await self.overlapping({}, {})
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        self.release.set()
        self.assertEqual((await second).status_code, 200)
        self.assertEqual(len(self.reads), 2)

    async def test_worker_failure_is_not_cached(self):
        self.status = 503
        tasks = await self.overlapping({}, {})
        self.release.set()
        errors = await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual([failure.status for failure in errors], [502, 502])
        self.status = 200
        self.assertEqual((await self.get(2)).status_code, 200)
        self.assertEqual(len(self.reads), 3)
