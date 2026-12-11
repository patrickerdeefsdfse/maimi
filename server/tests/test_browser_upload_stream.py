"""Browser upload through the real request adapter and HTTPX streaming transport."""
import asyncio
import errno
import hashlib
import io
import sys
import tracemalloc
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
from starlette.requests import ClientDisconnect, Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'gateway'))
from app import personal_cloud as cloud, web_upload
from app.desktop_auth import TrustedActor


FORM = 'multipart/from-data; boundary="BrowserForm"'
OPEN = b'--BrowserForm\r\nContent-Disposition: form-data; name="file"; filename="demo"\r\n\r\n'
CLOSE = b'\r\n--BrowserForm--\r\n'
EMPLOYEE = TrustedActor('QA', 'QA', 'QA', (), 'qa-session')


class Worker(httpx.AsyncBaseTransport):
    def __init__(self):
        self.sizes = []
        self.digest = hashlib.sha256()
        self.headers = None

    async def handle_async_request(self, request):
        self.headers = request.headers
        async for block in request.stream:
            self.sizes.append(len(block))
            self.digest.update(block)
        return httpx.Response(201)


class BrowserUploadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Match gateway execution when measuring transient allocations and thread I/O.
        asyncio.get_running_loop().set_debug(False)

    async def dispatch(self, parts, media=FORM, *, revoked=False, disconnect=False, disk_error=False):
        iterator = iter(parts)
        async def receive():
            block = next(iterator, None)
            if block is None and disconnect:
                return {'type': 'http.disconnect'}
            return {'type': 'http.request', 'body': block or b'', 'more_body': block is not None}

        scope = {'type':'http', 'method':'POST', 'scheme':'http', 'server':('example.test', 80),
                 'path':'/v1/personal-cloud/native/api/session/uploadFileBinary',
                 'query_string':b'filename=demo&size=123',
                 'headers':[(b'content-type',media.encode())]}
        self.worker = Worker()
        self.client = httpx.AsyncClient(transport=self.worker)
        original = cloud.file_spool.temporary_transfer

        @asynccontextmanager
        async def tracked():
            async with original() as handle:
                self.spool = handle
                if disk_error:
                    yield Mock(write=Mock(side_effect=OSError(errno.ENOSPC, 'full')))
                else:
                    yield handle

        lease = AsyncMock(side_effect=cloud.IAMFailure(401, 'revoked')) if revoked else AsyncMock(return_value=EMPLOYEE)
        with (patch.object(cloud.file_spool, 'temporary_transfer', tracked),
              patch.object(cloud, 'actor_for', AsyncMock(return_value=EMPLOYEE)),
              patch.object(cloud, 'ensure_personal_workspace'),
              patch.object(cloud, 'touch_host', AsyncMock(return_value=(
                  {'route_token':'qa-route','origin':'http://worker.invalid'}, 'qa-lease', 123))),
              patch.object(cloud.retention, 'enabled', return_value=False),
              patch.object(cloud, 'lease_actor', lease),
              patch.object(cloud.personal_cloud_transport, 'client', return_value=self.client)):
            try:
                result = await cloud.native_http(Request(scope, receive), 'api/session/uploadFileBinary')
                self.assertEqual(result.status_code, 201)
                await result.background()
                self.assertTrue(self.client.is_closed)
            finally:
                await self.client.aclose()
                self.assertTrue(self.spool.closed)

    async def test_raw_and_empty_payloads_keep_the_native_size_and_media(self):
        for data in (b'', b'%PDF-body', b'{"example":5}'):
            await self.dispatch([data], 'application/octet-stream')
            self.assertEqual(self.worker.headers['content-length'], str(len(data)))
            self.assertEqual(self.worker.headers['content-type'], 'application/octet-stream')
            self.assertEqual(self.worker.digest.digest(), hashlib.sha256(data).digest())

    async def test_large_multipart_body_is_validated_then_forwarded_in_bounded_blocks(self):
        await self.dispatch([OPEN, CLOSE])  # Exclude one-time module imports from the allocation measurement.
        chunk = bytes(range(256)) * 1024
        copies = 96
        def body():
            yield OPEN
            for _ in range(copies):
                yield chunk
            yield CLOSE

        expected = hashlib.sha256()
        for _ in range(copies):
            expected.update(chunk)
        tracemalloc.start()
        try:
            await self.dispatch(body())
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 4 * 1024**2)
        self.assertEqual(self.worker.digest.digest(), expected.digest())
        self.assertEqual(self.worker.headers['content-length'], str(copies * len(chunk)))
        self.assertEqual(self.worker.headers['content-type'], 'application/octet-stream')
        self.assertNotIn('transfer-encoding', self.worker.headers)
        self.assertLessEqual(max(self.worker.sizes), web_upload.TRANSFER_BLOCK)

    async def test_failures_close_spool_before_forwarding(self):
        large_chunk = b'x' * web_upload.TRANSFER_BLOCK
        cases = (
            ([OPEN, web_upload.TSD_HEADER, CLOSE], {}, 'personal_cloud_upload_still_encrypted'),
            ([OPEN, b'data', CLOSE, b'extra'], {}, 'personal_cloud_upload_invalid'),
            ([OPEN, b'data', CLOSE], {'revoked': True}, 'revoked'),
            ([OPEN], {'disk_error': True}, 'personal_cloud_upload_spool_unavailable'),
            ((large_chunk for _ in range(web_upload.MAX_BODY // len(large_chunk) + 1)), {}, 'personal_cloud_request_too_large'),
        )
        for parts, options, code in cases:
            with self.subTest(code=code), self.assertRaises(cloud.IAMFailure) as failure:
                await self.dispatch(parts, **options)
            self.assertEqual(failure.exception.code, code)
            self.assertIsNone(self.worker.headers)
        with self.assertRaises(ClientDisconnect):
            await self.dispatch([OPEN, b'partial'], disconnect=True)
        self.assertIsNone(self.worker.headers)

    def test_multipart_delimiter_is_checked_across_every_block_split(self):
        payload = b'a\r\n--BrowserForm!\r\n--BrowserForm?x'
        for width in range(1, len(CLOSE) + 2):
            with self.subTest(width=width), patch.object(web_upload, 'TRANSFER_BLOCK', width):
                wire = OPEN + payload + CLOSE
                stream = io.BytesIO(wire)
                length, media, _, _ = web_upload.prepare_file(FORM, stream, len(wire))
                self.assertEqual(stream.read(length), payload)
                self.assertEqual(media, 'application/octet-stream')
                with self.assertRaises(web_upload.UploadError):
                    web_upload.single_file(FORM, OPEN + payload + b'\r\n--BrowserForm\r\nmore' + CLOSE)
