"""End-user transfer recovery on synthetic files. No server or credentials required."""
import asyncio
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import unquote

import httpx
from fastapi import FastAPI
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
from app import storage_api as api

B = api.DOWNLOAD_BLOCK_BYTES
NAME = "研发 试产+物料表（第3版）#20%.xlsx"
OWNER = "a" * 32
SID = "session-55efb031-b220-45aa-a5a0-f5bf1f589de4"
FID = "322889d4-dccd-42e0-98fb-0c9859b791a3"


class ManagedDownloadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = Mock()
        self.set_payload(bytes(range(251)) * 31)
        self.application = FastAPI()
        self.application.include_router(api.router)
        for item in [patch.object(api.cloud, "actor_for", AsyncMock(return_value=object())),
                     patch.object(api.cloud, "owner_key", return_value=OWNER),
                     patch.object(api, "default_store", return_value=self.store)]:
            item.start()
            self.addCleanup(item.stop)

    def set_payload(self, payload):
        self.payload = payload
        self.store.begin_download.return_value = dict(
            file_id=FID, expected_bytes=len(payload), lease_seconds=300,
            lease_id="qa", sha256=hashlib.sha256(payload).hexdigest(), name=NAME,
            media_type="application/octet-stream")

        def read(owner, session, lease_id, *, block_hashes=False):
            if not block_hashes:
                return payload
            return [hashlib.sha256(payload[i:i+B]).digest() for i in range(0, len(payload), B)]

        def block(owner, file_id, size, index, digest):
            part = payload[index*B:(index+1)*B]
            self.assertEqual(hashlib.sha256(part).digest(), digest)
            return part

        self.store.read_download.side_effect = read
        self.store.blobs.download_block.side_effect = block

    async def request(self, spec=None, if_range=None):
        headers = {}
        if spec is not None:
            headers["Range"] = spec
        if if_range is not None:
            headers["If-Range"] = if_range
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.application),
                                     base_url="https://example.test") as client:
            return await client.get(f"/v1/storage/files/{FID}/download",
                                    params={"session_id": SID}, headers=headers)

    async def test_full_file_unicode_filename_and_validator(self):
        res = await self.request()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.content, self.payload)
        self.assertIn(NAME, unquote(res.headers["content-disposition"]))
        self.assertEqual(res.headers["accept-ranges"], "bytes")
        self.assertRegex(res.headers["etag"], r'^"[0-9a-f]{64}"$')
        self.assertNotIn("content-range", res.headers)
        self.assertIn("no-store", res.headers["cache-control"])
        self.store.finish_download.assert_called_once()
        self.store.abandon_download.assert_not_called()

    async def test_two_segments_reassemble_without_claiming_full_delivery(self):
        left = await self.request("bytes=0-899")
        self.assertEqual(left.status_code, 206)
        right = await self.request("bytes=900-", left.headers["etag"])
        self.assertEqual(right.status_code, 206)
        self.assertEqual(left.content + right.content, self.payload)
        self.assertEqual(right.headers["content-range"], f"bytes 900-{len(self.payload)-1}/{len(self.payload)}")
        self.assertEqual(int(left.headers["content-length"]), 900)
        self.assertIn(NAME, unquote(right.headers["content-disposition"]))
        self.store.finish_download.assert_not_called()
        self.assertEqual(self.store.abandon_download.call_count, 2)

    async def test_tail_resume_crosses_block_boundary(self):
        self.set_payload((bytes(range(256))*4096)*3 + b"tail")
        res = await self.request(f"bytes={B*2-3}-{B*2+8}")
        self.assertEqual(res.status_code, 206)
        self.assertEqual(res.content, self.payload[B*2-3:B*2+9])
        self.assertEqual([c.args[3] for c in self.store.blobs.download_block.call_args_list], [1, 2])
        self.store.read_download.assert_called_once_with(OWNER, SID, "qa", block_hashes=True)
        self.store.finish_download.assert_not_called()
        self.store.abandon_download.assert_called_once()

    async def test_suffix_and_clamped_last_byte(self):
        for spec, content in [("bytes=-14", self.payload[-14:]),
                              ("bytes=7500-9900", self.payload[7500:]),
                              ("Bytes=0-0", self.payload[:1])]:
            with self.subTest(spec=spec):
                res = await self.request(spec)
                self.assertEqual(res.status_code, 206)
                self.assertEqual(res.content, content)
                self.assertEqual(int(res.headers["content-length"]), len(content))
        self.store.finish_download.assert_not_called()

    async def test_full_span_range_is_a_complete_transfer(self):
        res = await self.request("bytes=0-")
        self.assertEqual(res.status_code, 206)
        self.assertEqual(res.content, self.payload)
        self.store.finish_download.assert_called_once()

    async def test_newer_version_starts_again_without_mixing_content(self):
        first = await self.request("bytes=0-20")
        old = first.headers["etag"]
        self.set_payload(b"other version" * 1024)
        res = await self.request("bytes=21-", old)
        self.assertEqual(res.status_code, 200)
        self.assertNotEqual(res.headers["etag"], old)
        self.assertEqual(res.content, self.payload)
        self.assertNotIn("content-range", res.headers)
        self.store.finish_download.assert_called_once()

    async def test_out_of_range_releases_lease_and_reports_size(self):
        for spec in (f"bytes={len(self.payload)}-", "bytes=-0"):
            res = await self.request(spec)
            self.assertEqual(res.status_code, 416)
            self.assertEqual(res.headers["content-range"], f"bytes */{len(self.payload)}")
            self.assertEqual(res.content, b"")
        self.store.finish_download.assert_not_called()
        self.assertEqual(self.store.abandon_download.call_count, 2)

    async def test_empty_download(self):
        self.set_payload(b"")
        res = await self.request("bytes=0-")
        self.assertEqual(res.status_code, 416)
        self.assertEqual(res.headers["content-range"], "bytes */0")
        full = await self.request()
        self.assertEqual((full.status_code, full.content), (200, b""))
        self.store.finish_download.assert_called_once()

    async def test_unsupported_units_and_multiple_ranges_keep_complete_response(self):
        for spec in ("items=0-2", "bytes=0-1,5-7", "bytes=20-10"):
            res = await self.request(spec)
            self.assertEqual((res.status_code, res.content), (200, self.payload))

    async def test_changing_validator_or_weak_tag_restarts_complete_file(self):
        first = await self.request("bytes=0-6")
        for header in ("W/"+first.headers["etag"], "Wed, 21 Oct 2015 07:28:00 GMT"):
            res = await self.request("bytes=7-", header)
            self.assertEqual((res.status_code, res.content), (200, self.payload))

    async def test_native_reader_is_still_a_full_read(self):
        res = await api.managed_response(OWNER, SID, FID, self.store, AsyncMock(), human=False)
        self.assertNotIn("accept-ranges", res.headers)
        self.assertEqual(res.headers["x-maimi-sha256"], hashlib.sha256(self.payload).hexdigest())
        self.assertEqual(b"".join([chunk async for chunk in res.body_iterator]), self.payload)
        self.store.finish_download.assert_not_called()
        self.store.abandon_download.assert_called_once()

    async def test_slow_or_buffered_delivery_checks_session_before_next_bytes(self):
        for size, span, pause_after in [(B, None, 1), (B, 'bytes=10-800000', 1),
                                        (512, None, 0), (B + 13, None, 0), (B + 13, None, 1)]:
            with self.subTest(size=size, span=span, pause_after=pause_after):
                self.store.reset_mock()
                self.set_payload(b'A' * size)
                auth = AsyncMock(side_effect=[None, api.IAMFailure(401, 'session_expired')])
                with patch.object(api, 'time') as clock:
                    clock.monotonic.return_value = 1
                    response = await api.managed_response(
                        OWNER, SID, FID, self.store, auth, human=True,
                        request_headers={'range': span} if span else None)
                    if pause_after:
                        self.assertTrue(await anext(response.body_iterator))
                    clock.monotonic.return_value = 7
                    with self.assertRaises(api.IAMFailure) as caught:
                        await anext(response.body_iterator)
                    self.assertEqual(caught.exception.status, 401)
                self.assertEqual(auth.await_count, 2)
                self.store.finish_download.assert_not_called()
                self.store.abandon_download.assert_called_once()

    async def test_final_pause_does_not_mark_a_revoked_transfer_complete(self):
        with patch.object(api, 'time') as clock:
            clock.monotonic.return_value = 0
            auth = AsyncMock(side_effect=[None, api.IAMFailure(401, 'session_expired')])
            response = await api.managed_response(OWNER, SID, FID, self.store, auth, human=True)
            self.assertEqual(await anext(response.body_iterator), self.payload)
            clock.monotonic.return_value = 5
            with self.assertRaises(api.IAMFailure):
                await anext(response.body_iterator)
            self.store.finish_download.assert_not_called()
            self.store.abandon_download.assert_called_once()

    async def test_fast_download_does_not_query_identity_for_each_chunk(self):
        self.set_payload(b'A' * B)
        auth = AsyncMock()
        with patch.object(api, 'time') as clock:
            clock.monotonic.return_value = 0
            response = await api.managed_response(OWNER, SID, FID, self.store, auth, human=True)
            chunks = [chunk async for chunk in response.body_iterator]
            self.assertEqual(len(chunks), 4)
            self.assertEqual(b''.join(chunks), self.payload)
        auth.assert_awaited_once()
        self.store.finish_download.assert_called_once()

    async def test_interrupted_stream_can_resume_from_last_received_offset(self):
        self.set_payload(b"a"*B + b"b"*B + b"c"*123)
        interrupted = await api.human_download_response(
            Request({"type":"http","method":"GET","headers":[]}), owner=OWNER, session=SID,
            file_id=FID, store=self.store)
        part = await anext(interrupted.body_iterator)
        await interrupted.body_iterator.aclose()
        self.store.finish_download.assert_not_called()
        self.store.abandon_download.assert_called_once()
        rest = await self.request(f"bytes={len(part)}-", interrupted.headers["etag"])
        self.assertEqual(rest.status_code, 206)
        self.assertEqual(hashlib.sha256(part+rest.content).digest(), hashlib.sha256(self.payload).digest())
        self.store.finish_download.assert_not_called()
        self.assertEqual(self.store.abandon_download.call_count, 2)
