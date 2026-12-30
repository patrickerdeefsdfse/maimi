"""In-process file transfers with synthetic content, no live workspace or database."""
import asyncio
import base64
from contextlib import contextmanager
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import quote, urlencode
from uuid import uuid4

import httpx
from starlette.requests import ClientDisconnect, Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'gateway'))
from app import personal_cloud_files as files, storage_api as api, storage_lifecycle as storage


def digest(data):
    return hashlib.sha256(data).hexdigest()


class InterruptedBody(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'partial response that must never be appended to the file'
        raise httpx.RemoteProtocolError('synthetic interrupted response')


class MemoryStore:
    """Only replace persistence. Run the gateway writer, publisher and response code."""
    def __init__(self):
        self.rows, self.data, self.leases = {}, {}, {}
        self.record_source_copy, self.finish_download, self.abandon_download = Mock(), Mock(), Mock()
        self.blobs = self

    def reserve(self, owner, session, *, request_id, name, media_type, size, sha256, **kwargs):
        fid = str(uuid4())
        return self.rows.setdefault((owner, session, request_id), dict(
            file_id=fid, name=name, media_type=media_type, expected_bytes=size, sha256=sha256, status='reserved',
        )).copy()

    def row(self, fid):
        return next(x for x in self.rows.values() if x['file_id'] == fid)

    @contextmanager
    def receive_file(self, owner, session, fid, expected_sha):
        row, stream = self.row(fid), BytesIO()
        upload = storage.ReceivedFile(stream, row['expected_bytes'], Mock())
        yield upload
        sha = upload.digest.hexdigest()
        storage.require(upload.size == row['expected_bytes'] and expected_sha in (None, sha)
                        and row['sha256'] in (None, sha), 'storage_content_mismatch', 400)
        row['sha256'], self.data[fid] = sha, stream.getvalue()

    def publish_received(self, owner, session, fid, sha, **kwargs):
        row = self.row(fid)
        storage.require(digest(self.data[fid]) == row['sha256'] == sha, 'storage_content_mismatch', 400)
        row['status'] = 'active'
        return row.copy()

    def begin_download(self, owner, session, fid):
        lease = uuid4().hex
        self.leases[lease] = fid
        return dict(self.row(fid), lease_id=lease, lease_seconds=300)

    def read_download(self, owner, session, lease, *, block_hashes=False):
        fid = self.leases[lease]
        data = self.data[fid]
        storage.require(digest(data) == self.row(fid)['sha256'], 'storage_blob_changed')
        n = storage.DOWNLOAD_BLOCK_BYTES
        return [digest(data[i:i+n]) for i in range(0, len(data), n)] if block_hashes else data

    def download_block(self, owner, fid, size, index, sha):
        n = storage.DOWNLOAD_BLOCK_BYTES
        data = self.data[fid][index*n:(index+1)*n]
        storage.require(digest(data) == sha, 'storage_blob_changed')
        return data


class RoundtripTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sid, self.owner = 'session-' + str(uuid4()), uuid4().hex
        self.actor = SimpleNamespace(user_no='test', account_no='test', auth_session_id='test')
        self.store = MemoryStore()
        self.name = '测试 资料 + 50% #1.xlsx'
        self.path = '/workspace/' + self.name
        self.data, self.version = bytes(range(256)) * 4096 + b'\x00\r\n', 'v1'
        self.fail_reads, self.reads, self.stats, self.clients = [], [], 0, []
        self.on_stat, self.on_disconnect = None, None
        client = httpx.AsyncClient

        def create(**kwargs):
            result = client(transport=httpx.MockTransport(self.workspace), **kwargs)
            self.clients.append(result)
            return result

        self.enterContext(patch.object(files.httpx, 'AsyncClient', side_effect=create))
        self.enterContext(patch.object(files.cloud, 'actor_for', AsyncMock(return_value=self.actor)))
        self.enterContext(patch.object(files.cloud, 'owner_key', return_value=self.owner))
        self.enterContext(patch.object(files.cloud, 'issue_lease', AsyncMock(return_value=('test', None))))
        self.enterContext(patch.object(files.cloud, 'touch_host', AsyncMock(return_value={
            'route_token': 'test', 'origin': 'https://workspace.invalid'})))
        self.enterContext(patch.object(storage, 'configured', return_value=True))
        self.enterContext(patch.object(storage, 'default_store', return_value=self.store))
        self.enterContext(patch.object(api, 'default_store', return_value=self.store))

    def tearDown(self):
        self.assertTrue(all(c.is_closed for c in self.clients))

    async def workspace(self, request):
        query = json.loads(request.content)
        args = query['payload']['args']
        info = {'absolutePath': self.path, 'version': self.version, 'bytes': len(self.data)}
        method = query['method']
        if method == 'session/list':
            info = {'items': [{'sessionId': self.sid, 'cwd': '/workspace'}]}
        else:
            self.assertEqual(args['path'], self.path)
            self.assertEqual(args['workspaceFileScopeId'], self.sid)
        payload = {'rpcId': query['rpcId'], 'result': {'ok': True, 'value': info}}
        if method == 'workspaceFiles/stat':
            self.stats += 1
            if self.on_stat:
                self.on_stat(info)
        elif method == 'workspaceFiles/readBytes':
            window = args['options']['range']
            start, length = window['offset'], window['length']
            self.reads.append(start)
            if self.fail_reads and self.fail_reads[0] == start:
                self.fail_reads.pop(0)
                if self.on_disconnect:
                    self.on_disconnect()
                return httpx.Response(200, stream=InterruptedBody())
            info.update(offset=start, eof=start + length == len(self.data), data=None)
            payload['attachments'] = [{'codec': 'bytes', 'part': 'bin', 'path': ['data']}]
            binary = self.data[start:start+length]
            body = httpx.Request('POST', request.url, files={
                'metadata': (None, json.dumps(payload)), 'bin': ('data', binary)})
            return httpx.Response(200, headers=body.headers, content=body.read())
        return httpx.Response(200, json=payload)

    def request(self, relative=False):
        params = {'session_id': self.sid, 'path': self.path.removeprefix('/workspace/') if relative else self.path}
        async def receive():
            return {'type': 'http.request', 'body': b'', 'more_body': False}
        return Request({'type': 'http', 'headers': [], 'method': 'GET', 'path': '/v1/personal-cloud/web/file',
                        'query_string': urlencode(params).encode()}, receive)

    async def fetch(self, relative=False):
        response = await files.download_file(self.request(relative))
        self.assertIn(quote(self.name, safe=''), response.headers['content-disposition'])
        data = b''.join([chunk async for chunk in response.body_iterator])
        self.assertEqual(len(data), int(response.headers['content-length']))
        self.assertEqual(digest(data), digest(self.data))
        return data

    async def test_native_upload_retry_and_human_download(self):
        headers = {'x-maimi-session-id': self.sid, 'x-maimi-request-id': uuid4().hex,
                   'content-length': str(len(self.data)), 'x-maimi-sha256': digest(self.data),
                   'x-maimi-filename': base64.urlsafe_b64encode(self.name.encode()).decode().rstrip('=')}
        async def upload():
            parts = iter((self.data[:512], self.data[512:]))
            async def receive():
                part = next(parts, b'')
                return {'type': 'http.request', 'body': part, 'more_body': bool(part)}
            request = Request({'type': 'http', 'method': 'POST', 'query_string': b'',
                               'headers': [(k.encode(), v.encode()) for k, v in headers.items()]}, receive)
            response = await api.native_upload(request)
            self.assertEqual(response.status_code, 201)
            return json.loads(response.body)['file_id']
        with patch.object(api, 'native_actor', AsyncMock(return_value=self.actor)):
            fid = await upload()
            self.assertEqual(await upload(), fid)
        response = await api.human_download_response(self.request(), owner=self.owner, session=self.sid,
                                                     file_id=fid, store=self.store)
        self.assertIn(quote(self.name, safe=''), response.headers['content-disposition'])
        self.assertEqual(b''.join([c async for c in response.body_iterator]), self.data)

    async def test_parallel_clicks_and_relative_path_share_one_object(self):
        self.assertEqual(await asyncio.gather(self.fetch(), self.fetch(True)), [self.data, self.data])
        self.assertEqual(len(self.store.rows), 1)
        self.assertEqual(self.store.finish_download.call_count, 2)

    async def test_identical_names_on_distinct_paths_and_versions(self):
        await self.fetch()
        self.path = '/workspace/报告 二/' + self.name
        self.data = b'B'
        await self.fetch()
        self.data, self.version = b'C', 'v2'
        await self.fetch()
        self.assertEqual(len(self.store.rows), 3)

    async def test_retry_reuses_published_exact_version_without_rereading_workspace_bytes(self):
        await self.fetch()
        before = self.reads.copy()
        await self.fetch(True)
        self.assertEqual(self.reads, before)
        self.assertEqual(len(self.store.rows), 1)

    async def test_reused_version_still_checks_source_before_delivery(self):
        await self.fetch()
        self.stats = 0
        self.on_stat = lambda info: info.update(version='new') if self.stats > 1 else None
        with self.assertRaisesRegex(files.iam.IAMFailure, 'personal_cloud_file_changed'):
            await self.fetch()
        self.store.finish_download.assert_called_once()

    async def test_one_interrupted_block_retries_only_that_block(self):
        self.fail_reads = [files.CHUNK_BYTES]
        await self.fetch()
        self.assertEqual(self.reads, [0, files.CHUNK_BYTES, files.CHUNK_BYTES])
        self.store.finish_download.assert_called_once()

    async def test_different_version_after_interruption_never_mixes_blocks(self):
        self.fail_reads = [files.CHUNK_BYTES]
        self.on_disconnect = lambda: setattr(self, 'version', 'v2')
        with self.assertRaisesRegex(files.iam.IAMFailure, 'personal_cloud_file_changed'):
            await self.fetch()
        self.assertEqual(self.store.data, {})
        self.store.record_source_copy.assert_not_called()

    async def test_second_interruption_on_another_block_stops_without_publishing(self):
        self.fail_reads = [0, files.CHUNK_BYTES]
        with self.assertRaisesRegex(files.iam.IAMFailure, 'personal_cloud_file_unavailable'):
            await self.fetch()
        self.assertEqual(self.reads, [0, 0, files.CHUNK_BYTES])
        self.store.finish_download.assert_not_called()

    async def test_persistent_interruption_is_bounded_and_manual_retry_works(self):
        self.fail_reads = [0] * 4
        with self.assertRaisesRegex(files.iam.IAMFailure, 'personal_cloud_file_unavailable'):
            await self.fetch()
        self.assertEqual(self.reads, [0, 0])
        self.store.record_source_copy.assert_not_called()
        self.fail_reads.clear()
        await self.fetch()
        self.assertEqual(len(self.store.rows), 1)

    async def test_browser_disconnect_does_not_publish_partial_object(self):
        request = self.request()
        request.is_disconnected = AsyncMock(side_effect=[False, True])
        with self.assertRaises(ClientDisconnect):
            await files.download_file(request)
        self.assertEqual(self.store.data, {})
        self.store.record_source_copy.assert_not_called()
        await self.fetch()
        self.assertEqual(len(self.store.rows), 1)

    async def test_empty_file_and_exact_chunk(self):
        for data in (b'', b'x' * files.CHUNK_BYTES):
            self.data, self.version = data, str(len(data))
            await self.fetch()

    async def test_empty_file_that_started_growing_is_not_published(self):
        self.data = b''
        self.on_stat = lambda info: info.update(version='new', bytes=7) if self.stats > 1 else None
        with self.assertRaisesRegex(files.iam.IAMFailure, 'personal_cloud_file_changed'):
            await files.download_file(self.request())
        self.store.record_source_copy.assert_not_called()

    async def test_exact_size_limit_accepted_and_one_byte_over_rejected_before_reserving(self):
        self.on_stat = lambda info: info.update(bytes=files.MAX_FILE_BYTES)
        reader = await files.NativeFileReader.open(self.request(), self.path, self.sid)
        await reader.close()
        self.on_stat = lambda info: info.update(bytes=files.MAX_FILE_BYTES + 1)
        with self.assertRaisesRegex(files.iam.IAMFailure, 'personal_cloud_file_too_large'):
            await files.download_file(self.request())
        self.assertFalse(self.store.rows or self.reads)


if __name__ == '__main__':
    unittest.main()
