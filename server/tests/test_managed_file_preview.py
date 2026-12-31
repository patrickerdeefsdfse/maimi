"""Offline contract tests for DSH 0.4 sent attachments and published cards."""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import urlencode

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'gateway'))
from app import managed_preview as preview, personal_cloud_files as files, workspace_office_preview as office
from app.iam_oauth import IAMFailure


SID = 'session-12345678-1111-2222-3333-444444444444'
OUTPUT = preview.OUTPUT + SID[8:] + '-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/'
FILE = '22222222-1111-2222-3333-444444444444'
OWNER = '1' * 64
ACTOR = SimpleNamespace(user_no='synthetic', account_no='demo', auth_session_id='test', network_mode='public')


def request(params=None, method='POST'):
    return Request({'type': 'http', 'method': method, 'headers': [],
                    'query_string': urlencode(params or {}).encode()})


def args(path):
    return {'workspaceFileScopeId': SID, 'location': {'path': path}}


def envelope(method, params):
    return {'method': method, 'rpcId': 'test', 'type': 'client-request', 'payload': {'args': params}}


def decode(response):
    return files.native_response(response.body, response.media_type, 'workspaceFiles/readBytes')['result']


class PublishedPreviews(IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = Mock()
        self.record = {}
        self.store.inspect.return_value = self.store.inspect_native_file.return_value = self.record
        self.store.begin_download.return_value = self.record
        self.enterContext(patch.object(preview.cloud, 'owner_key', return_value=OWNER))
        self.actor = self.enterContext(patch.object(preview.cloud, 'actor_for', AsyncMock(return_value=ACTOR)))
        self.enterContext(patch.object(preview.storage, 'configured', return_value=True))
        self.enterContext(patch.object(preview.storage, 'default_store', return_value=self.store))
        self.data(b'PK\x03\x04synthetic')
        self.lookup = self.enterContext(patch.object(preview, 'published', return_value=FILE))

    def data(self, data):
        sha = hashlib.sha256(data).hexdigest()
        self.record.update(file_id=FILE, sha256=sha, expected_bytes=len(data), name='合成 文件.docx',
                           lease_id='synthetic', lease_seconds=300, media_type='application/octet-stream')
        self.store.read_download.return_value = data
        self.sent = preview.INPUT + sha[:2] + '/' + sha + '/' + self.record['name']
        self.path = OUTPUT + self.record['name']

    async def rpc(self, method, **params):
        method = 'workspaceFiles/' + method
        return await preview.preview_rpc(request(), ACTOR, method, envelope(method, params))

    def large(self):
        size = preview.storage.DOWNLOAD_BLOCK_BYTES
        data = bytes(range(256)) * (size // 256 * 3) + b'end'
        self.data(data)
        self.store.read_download.side_effect = lambda *a, **kw: [
            hashlib.sha256(data[i:i+size]).digest() for i in range(0, len(data), size)]
        self.store.blobs.download_block.side_effect = (
            lambda owner, fid, total, index, digest: data[index*size:(index+1)*size])
        return data

    async def test_large_native_reads_stream_verified_bytes(self):
        data = self.large()
        response = await self.rpc('readBytes', **args(self.sent), options={})
        self.assertEqual(self.store.blobs.download_block.call_count, 1)
        parts = [block async for block in response.body_iterator]
        self.assertEqual(b''.join(parts[1:-1]), data)
        self.assertEqual(sum(map(len, parts)), int(response.headers['content-length']))
        # The browser accepts a whole frame, unlike the small-window reader.
        fields = {p.get_param('name', header='content-disposition'): content
                  for p, content in files.native_form_parts(b''.join(parts), response.media_type)}
        meta = json.loads(fields['metadata'])
        self.assertEqual(meta['rpcId'], 'test')
        self.assertTrue(meta['result']['value']['eof'])
        self.assertEqual(fields[meta['attachments'][0]['part']], data)
        self.store.abandon_download.assert_called_once()
        self.store.finish_download.assert_not_called()

    async def test_stream_cancel_before_and_after_first_part_releases_lease_and_slot(self):
        self.large()
        for i in range(6):
            response = await self.rpc('readBytes', **args(self.sent), options={})
            if i % 2:
                await anext(response.body_iterator)
            await response.abandon()
            await response.abandon()
            await response.body_iterator.aclose()
            self.assertEqual(self.store.abandon_download.call_count, i+1)
        self.assertEqual(self.store.blobs.download_block.call_count, 6)

    async def test_short_stream_omits_closing_boundary(self):
        self.large()
        response = await self.rpc('readBytes', **args(self.sent), options={})
        self.store.blobs.download_block.side_effect = lambda *args: b'short'
        chunks = []
        with self.assertRaises(preview.IAMFailure):
            async for chunk in response.body_iterator:
                chunks.append(chunk)
        self.assertLess(sum(map(len, chunks)), int(response.headers['content-length']))
        self.store.abandon_download.assert_called_once()

    async def test_tail_read_uses_only_overlapping_blocks_after_integrity_pass(self):
        from app import storage_api
        size = storage_api.DOWNLOAD_BLOCK_BYTES
        data = bytes(range(256)) * (size // 256 * 9) + b"EOF"
        self.data(data)
        calls = []
        def read(owner, session, lease, *, block_hashes):
            self.assertTrue(block_hashes)
            self.assertEqual((owner, session), (OWNER, SID))
            return [hashlib.sha256(data[i:i+size]).digest() for i in range(0, len(data), size)]
        def block(owner, file_id, total, index, digest):
            calls.append(index)
            self.assertEqual((owner, file_id, total), (OWNER, FILE, len(data)))
            part = data[index*size:(index+1)*size]
            self.assertEqual(hashlib.sha256(part).digest(), digest)
            return part
        self.store.read_download.side_effect = read
        self.store.blobs.download_block.side_effect = block
        for offset, indices in ((9*size - 3, [8, 9]), (9*size, [9]), (len(data), [])):
            calls.clear()
            result = decode(await self.rpc("readBytes", **args(self.sent),
                            options={"range": {"offset": offset, "length": 80}}))["value"]
            self.assertEqual(result["data"], data[offset:])
            self.assertTrue(result["eof"])
            self.assertEqual(calls, indices)
        self.assertEqual(self.store.read_download.call_count, 2)
        self.assertEqual(self.store.abandon_download.call_count, 2)
        self.store.finish_download.assert_not_called()

    async def test_inspected_revision_must_match_at_lease_time(self):
        for change in ({"expected_bytes": 999}, {"sha256": "0"*64}):
            self.store.begin_download.return_value = {**self.record, **change}
            result = decode(await self.rpc("readBytes", **args(self.sent),
                            options={"range": {"offset": 1, "length": 4}}))
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"]["code"], "workspace-file/unavailable")
        self.store.read_download.assert_not_called()
        self.assertEqual(self.store.abandon_download.call_count, 2)
        self.store.finish_download.assert_not_called()

    async def test_real_browser_proxy_dispatches_without_starting_an_agent_command(self):
        async def dispatch(method, path, query, data):
            async def receive():
                return {'type': 'http.request', 'body': data, 'more_body': False}
            req = Request({'type': 'http', 'method': method, 'scheme': 'https',
                           'server': ('example.test', 443), 'path': '/' + path,
                           'headers': [(b'content-type', b'application/json')],
                           'query_string': urlencode(query).encode()}, receive)
            return await preview.cloud.native_http(req, path)

        with patch.object(preview.cloud, 'ensure_personal_workspace'), \
                patch.object(preview.cloud, 'touch_host', AsyncMock(side_effect=AssertionError('host reclaimed'))), \
                patch.object(preview.cloud.httpx, 'AsyncClient', side_effect=AssertionError('unexpected I/O')):
            data = json.dumps(envelope('workspaceFiles/readBytes', {**args(self.path), 'options': {}})).encode()
            result = await dispatch('POST', 'api/workspaceFiles/readBytes', {}, data)
            self.assertEqual(decode(result)['value']['data'], self.store.read_download.return_value)
            self.data(b'GIF89a-test')
            image = await dispatch('GET', 'api/file', {'path': OUTPUT + 'synthetic.gif'}, b'')
            self.assertEqual(image.media_type, 'image/gif')
            self.assertEqual(image.body, b'GIF89a-test')
        self.store.finish_download.assert_not_called()

    async def test_relative_published_file_and_chart_use_canonical_scope_after_delay(self):
        short = self.path.removeprefix('/workspace/')
        self.lookup.side_effect = [None, FILE, FILE]
        with patch.object(preview.asyncio, 'sleep', AsyncMock()) as wait:
            result = decode(await self.rpc('readBytes', **args(short), options={}))['value']
            wait.assert_awaited_once_with(.2)
        self.assertEqual(result['absolutePath'], self.path)
        self.assertEqual(result['data'], self.store.read_download.return_value)
        self.lookup.assert_called_with(self.store, OWNER, SID, self.path)
        self.data(b'GIF89a-test')
        path = OUTPUT + '图表 1.gif'
        image = await preview.published_image(request({'path': path.removeprefix('/workspace/')}, 'GET'), ACTOR)
        self.lookup.assert_called_with(self.store, OWNER, SID, path)
        self.assertEqual(image.body, b'GIF89a-test')
        self.store.finish_download.assert_not_called()

    async def test_deleted_session_never_serves_stored_data_or_falls_back(self):
        with patch.object(preview.cloud.retention, 'enabled', return_value=True), \
                patch.object(preview.cloud.retention, 'access',
                             side_effect=IAMFailure(410, 'cloud_session_permanently_deleted')) as guard, \
                patch.object(files.NativeFileReader, 'open', side_effect=AssertionError('native fallback')):
            for path in (self.path, self.sent):
                result = decode(await self.rpc('stat', **args(path)))
                self.assertFalse(result['ok'])
                with self.assertRaises(IAMFailure) as exc:
                    await files.download_file(request({'session_id': SID, 'path': path}, 'GET'))
                self.assertEqual(exc.exception.status, 410)
                guard.assert_called_with(OWNER, ACTOR.user_no, session_id=SID)
        self.lookup.assert_not_called()
        self.store.inspect_native_file.assert_not_called()
        self.store.begin_download.assert_not_called()

    async def test_ordinary_request_still_requires_native_host(self):
        method = 'workspaceFiles/stat'
        data = json.dumps(envelope(method, args('/workspace/other.docx'))).encode()
        async def receive():
            return {'type': 'http.request', 'body': data, 'more_body': False}
        req = Request({'type': 'http', 'method': 'POST', 'scheme': 'https',
                       'server': ('example.test', 443), 'path': '/api/' + method,
                       'headers': [(b'content-type', b'application/json')], 'query_string': b''}, receive)
        with patch.object(preview.cloud, 'ensure_personal_workspace'), \
                patch.object(preview.cloud, 'touch_host', AsyncMock(side_effect=IAMFailure(503, 'busy'))) as host:
            with self.assertRaises(IAMFailure) as exc:
                await preview.cloud.native_http(req, 'api/' + method)
        self.assertEqual(exc.exception.status, 503)
        host.assert_awaited_once()
        self.lookup.assert_not_called()

    async def test_rc401_office_preflight_uses_same_version_and_exact_content(self):
        auth = decode(await self.rpc('readBytes', **args(self.path), options={'range': {'length': 1}}))['value']
        stat = decode(await self.rpc('stat', **args(self.path)))['value']
        self.assertEqual(auth, {**stat, 'data': b'P', 'offset': 0, 'eof': False})
        self.assertEqual(stat, {'version': 'sha256:' + self.record['sha256'],
                                'absolutePath': self.path, 'bytes': self.record['expected_bytes']})
        self.lookup.assert_called_with(self.store, OWNER, SID, self.path)
        self.store.inspect.assert_called_with(OWNER, SID, FILE)
        self.store.abandon_download.assert_called_once_with(OWNER, SID, 'synthetic')
        self.store.finish_download.assert_not_called()

    async def test_sent_card_matches_digest_not_just_filename_and_download_is_explicit(self):
        original = self.store.read_download.return_value
        read = decode(await self.rpc('readBytes', **args(self.sent), options={}))['value']
        self.assertEqual(read['data'], original)
        self.store.inspect_native_file.assert_called_once_with(
            OWNER, SID, sha256=self.record['sha256'], name=self.record['name'])
        self.store.finish_download.assert_not_called()
        download = await files.download_file(request({'path': self.sent, 'session_id': SID}, 'GET'))
        self.assertEqual(b''.join([part async for part in download.body_iterator]), original)
        self.store.finish_download.assert_called_once()
        self.lookup.assert_not_called()

    async def test_expired_or_malformed_sent_file_never_falls_back_to_workspace(self):
        self.store.inspect_native_file.side_effect = preview.storage.StorageError('storage_file_expired', 410)
        self.assertFalse(decode(await self.rpc('stat', **args(self.sent)))['ok'])
        self.assertFalse(decode(await self.rpc('stat', **args(preview.INPUT + 'invalid')))['ok'])
        with self.assertRaises(IAMFailure):
            await files.download_file(request({'path': self.sent, 'session_id': SID}, 'GET'))
        self.store.read_download.assert_not_called()
        self.lookup.assert_not_called()

    async def test_unsupported_paths_and_foreign_hosts_remain_native(self):
        self.assertIsNone(await self.rpc('stat', **args('/workspace/report.docx')))
        self.assertIsNone(await self.rpc('stat', **args('/tmp/sketch.png')))
        self.assertIsNone(await self.rpc('stat', workspaceFileScopeId=SID,
                                         location={'hostId': 'other', 'path': self.path}))
        self.lookup.assert_not_called()
        self.store.inspect_native_file.assert_not_called()
        self.lookup.return_value = None
        self.assertIsNone(await self.rpc('stat', **args(self.path)))

    async def test_identity_change_abandons_without_bytes(self):
        self.actor.side_effect = [ACTOR, SimpleNamespace(**{**vars(ACTOR), 'auth_session_id': 'changed'})]
        with self.assertRaises(IAMFailure) as error:
            await self.rpc('readBytes', **args(self.path), options={})
        self.assertEqual(error.exception.status, 401)
        self.store.abandon_download.assert_called_once()
        self.store.finish_download.assert_not_called()

    async def test_partial_and_empty_windows_preserve_native_contract(self):
        self.data(b'01234567')
        def get(offset):
            return self.rpc('readBytes', workspaceFileScopeId=SID, path=self.path,
                            options={'range': {'offset': offset, 'length': 3}})
        first = decode(await get(3))['value']
        self.assertEqual((first['offset'], first['data'], first['eof']), (3, b'345', False))
        final = decode(await get(6))['value']
        self.assertEqual((final['offset'], final['data'], final['eof']), (6, b'67', True))
        self.data(b'')
        empty = decode(await get(0))['value']
        self.assertEqual((empty['data'], empty['eof']), (b'', True))
        self.assertFalse(decode(await get(-1))['ok'])
        self.assertFalse(decode(await get(True))['ok'])
        self.store.finish_download.assert_not_called()

    async def test_too_large_never_opens_a_read_lease(self):
        self.record['expected_bytes'] = preview.BINARY_MAX + 1
        result = decode(await self.rpc('readBytes', **args(self.path), options={}))
        self.assertEqual(result['error']['code'], 'workspace-file/too-large')
        self.store.begin_download.assert_not_called()

    async def test_sent_text_pagination_and_non_text(self):
        self.data('苹果 3\r\n橙子 5\r\n总数 8\r\n'.encode())
        line = decode(await self.rpc('read', **args(self.sent), range={'offset': 2, 'limit': 1}))['value']
        self.assertEqual((line['lines'], line['text'], line['eof']), (1, '橙子 5', False))
        self.data(b'\x00binary')
        body = decode(await self.rpc('read', **args(self.sent), range={}))
        self.assertEqual(body['error']['code'], 'workspace-file/not-text')
        self.store.finish_download.assert_not_called()

    async def test_windows_unicode_export_preview_keeps_original_bytes(self):
        for codec in ('utf-16-le', 'utf-16-be', 'utf-8'):
            with self.subTest(codec=codec):
                original = ('\ufeff物料,数量\r\n苹果,7\r橙子,4\n\n合计,11').encode(codec)
                self.data(original)
                location = self.sent.rsplit('/', 1)[0] + '/中文 导出.csv'
                for offset, limit, expected in [(1, 2, (2, '物料,数量\n苹果,7', False)),
                                                (3, 2, (2, '橙子,4\n', False)),
                                                (5, 1, (1, '合计,11', True)),
                                                (6, 1, (0, '', True))]:
                    page = decode(await self.rpc('read', **args(location),
                                                 range={'offset': offset, 'limit': limit}))['value']
                    self.assertEqual((page['lines'], page['text'], page['eof']), expected)
                    self.assertEqual(page['bytes'], len(original))
                raw = decode(await self.rpc('readBytes', **args(location)))['value']
                self.assertEqual(raw['data'], original)
        self.store.finish_download.assert_not_called()

    async def test_no_encoding_guess_or_lossy_text_for_corrupt_data(self):
        for raw in [b'\xff\xfeX', b'\xfe\xff\xd8\x00', b'\xff\xfe\x00\x00',
                    b'a\x00b\x00', b'\xff\x00', b'\xef\xbb\xbf\x00']:
            self.data(raw)
            result = decode(await self.rpc('read', **args(self.sent)))
            self.assertEqual(result['error']['code'], 'workspace-file/not-text')
        self.store.finish_download.assert_not_called()

    async def test_blank_rows_and_limit_keep_line_counts(self):
        self.data(b'\r' * 12000)
        for offset, count, done in [(1, 5000, False), (10001, 2000, True), (2**53-1, 0, True)]:
            page = decode(await self.rpc('read', **args(self.path), range={'offset': offset}))['value']
            self.assertEqual((page['lines'], page['eof']), (count, done))
            self.assertEqual(page['text'], '\n' * max(0, count-1))

    async def test_markdown_image_uses_published_bytes_and_checks_format(self):
        self.data(b'\x89PNG\r\n\x1a\nfixture')
        req = request({'path': OUTPUT + '图表.png'}, 'GET')
        result = await preview.published_image(req, ACTOR)
        self.lookup.assert_called_once_with(self.store, OWNER, SID, OUTPUT + '图表.png')
        self.assertEqual(result.body, self.store.read_download.return_value)
        self.assertEqual(result.media_type, 'image/png')
        self.assertEqual(result.headers['x-content-type-options'], 'nosniff')
        self.assertEqual(result.headers['cross-origin-resource-policy'], 'same-origin')
        self.assertIn('no-store', result.headers['cache-control'])
        self.data(b'not an image')
        with self.assertRaises(IAMFailure) as error:
            await preview.published_image(req, ACTOR)
        self.assertEqual(error.exception.status, 415)
        self.assertIsNone(await preview.published_image(request({'path': OUTPUT + 'preview.svg'}, 'GET'), ACTOR))
        self.assertIsNone(await preview.published_image(request({'path': '/tmp/test.png'}, 'GET'), ACTOR))
        self.store.finish_download.assert_not_called()

    async def test_markdown_image_waits_for_publication_but_never_retries_expiry(self):
        self.data(b'GIF89a-synthetic')
        req = request({'path': OUTPUT + 'chart.gif'}, 'GET')
        self.lookup.side_effect = [None, None, FILE]
        with patch.object(preview.asyncio, 'sleep', AsyncMock()) as wait:
            response = await preview.published_image(req, ACTOR)
            self.assertEqual(response.body, self.store.read_download.return_value)
            wait.assert_awaited_once_with(.2)
            wait.reset_mock()
            self.lookup.side_effect = preview.storage.StorageError('storage_file_expired', 410)
            with self.assertRaises(IAMFailure) as error:
                await preview.published_image(req, ACTOR)
            self.assertEqual(error.exception.status, 410)
            wait.assert_not_awaited()
        self.store.finish_download.assert_not_called()

    async def test_office_uses_original_bytes_in_existing_isolated_converter(self):
        async def render(view, path, source, generation):
            self.assertEqual(view.reader.session_id, SID)
            self.assertIsNotNone(source)
            self.assertEqual(source.info['absolutePath'], path)
            return generation, b''.join([part async for part in source.chunks()])

        async def rpc(method, body):
            if method == 'session/list':
                return {'items': [{'sessionId': SID, 'cwd': '/workspace'}]}
            self.assertEqual(method, 'officeKit/generation')
            return 'native-generation'

        with patch.object(preview.cloud, 'touch_host', AsyncMock(return_value={})), \
                patch.object(preview.cloud, 'issue_lease', AsyncMock(return_value=('test', 0))), \
                patch.object(files.NativeFileReader, 'rpc', AsyncMock(side_effect=rpc)), \
                patch.object(office.Preview, 'acquire', AsyncMock()), \
                patch.object(office.Preview, 'render', render), \
                patch.object(office.Preview, 'close', AsyncMock()):
            for path in [self.path, self.path.removeprefix('/workspace/'), self.sent]:
                result = await office.convert(request(), {'workspaceFileScopeId': SID, 'path': path})
                self.assertEqual(result, ('native-generation', self.store.read_download.return_value))
        self.store.finish_download.assert_not_called()
        self.assertEqual(self.store.abandon_download.call_count, 3)
