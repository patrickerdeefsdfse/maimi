"""Bounded transfers against an explicitly isolated local PostgreSQL and Linux files."""
import asyncio
import base64
import errno
import hashlib
import os
from pathlib import Path
import stat
import tempfile
import threading
import tracemalloc
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import anyio
from starlette.requests import ClientDisconnect, Request
from test_sales_download_lifecycle_pg import DSN, ROOT, connect
from app import personal_cloud_files as files, storage_api as api, storage_lifecycle as storage


@unittest.skipUnless(DSN and os.name == 'posix', 'Requires isolated PostgreSQL and Linux file descriptors')
class ManagedStreamTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        with connect() as db:
            if db.execute("SELECT to_regclass('platform.storage_files') AS t").fetchone()['t'] is None:
                for sql in sorted((ROOT / 'server/gateway/migrations').glob('*.sql')):
                    db.execute(sql.read_text('utf8'))

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = storage.Storage(connect=connect, blobs=storage.BlobStore(self.directory.name))
        self.owner, self.sid = uuid4().hex, 'session-' + str(uuid4())
        self.directory_path = Path(self.directory.name) / self.owner
        self.enterContext(patch.object(files.cloud, 'actor_for', AsyncMock(return_value='employee')))
        self.enterContext(patch.object(files.cloud, 'owner_key', return_value=self.owner))
        self.enterContext(patch.object(storage, 'default_store', return_value=self.store))
        self.enterContext(patch.object(api, 'default_store', return_value=self.store))

    def reader(self, size, *, interrupt=False):
        case = self
        class Reader:
            info = {'absolutePath': '/workspace/test.bin', 'bytes': size, 'version': str(uuid4())}
            actor, session_id = 'employee', case.sid
            upstream = {'route_token': 'synthetic'}
            authorize, close = AsyncMock(), AsyncMock()
            async def chunks(self):
                for offset in range(0, size, files.CHUNK_BYTES):
                    yield b'F' * min(files.CHUNK_BYTES, size - offset)
                    if interrupt:
                        raise ClientDisconnect()
        return Reader()

    async def deliver(self, reader):
        request = AsyncMock(headers={})  # Range and If-Range lookup is synchronous.
        request.is_disconnected.return_value = False
        return await files.managed_download(request, reader)

    def seed_download(self):
        row = self.store.put(self.owner, self.sid, request_id=str(uuid4()), kind='ordinary', name='fixture.bin',
                             media_type='application/octet-stream', data=b'A'*(storage.DOWNLOAD_BLOCK_BYTES+1))
        return row['file_id']

    async def test_preview_window_and_resumed_download_preserve_retention(self):
        boundary = storage.DOWNLOAD_BLOCK_BYTES
        for prefix in (7, boundary * 2 - 2):
            data = bytes(prefix) + b'ROW-11'
            row = self.store.put(self.owner, self.sid, request_id=str(uuid4()), kind='ordinary',
                                 name='two parts.bin', media_type='application/octet-stream', data=data)
            fid = row['file_id']
            digest = hashlib.sha256(data).hexdigest()
            args = (self.owner, self.sid, fid, self.store, AsyncMock())
            preview = await api.managed_response(*args, human=False,
                preview_window=(prefix, len(data), len(data), digest))
            self.assertEqual(b''.join([s async for s in preview.body_iterator]), b'ROW-11')
            self.assertEqual(preview.headers['content-length'], '6')
            self.assertNotIn('content-disposition', preview.headers)
            parts = []
            for span in (f'bytes=0-{prefix - 1}', f'bytes={prefix}-'):
                response = await api.managed_response(*args, human=True, request_headers={'range':span})
                self.assertEqual(response.status_code, 206)
                parts.extend([s async for s in response.body_iterator])
            self.assertEqual(hashlib.sha256(b''.join(parts)).hexdigest(), digest)
            with connect() as db:
                rows = db.execute("""SELECT d.completed_at, f.first_transfer_at
                    FROM platform.storage_downloads d JOIN platform.storage_files f USING(file_id)
                    WHERE d.file_id=%s""", (fid,)).fetchall()
            self.assertEqual(len(rows), 3)
            self.assertTrue(all(r['completed_at'] and not r['first_transfer_at'] for r in rows))

    async def test_cancelled_download_start_releases_committed_lease_before_stream(self):
        for mode in ('task', 'scope'):
            with self.subTest(mode=mode):
                fid = self.seed_download()
                begin = self.store.begin_download
                committed, resume = threading.Event(), threading.Event()
                scopes = []

                def pause(*args):
                    lease = begin(*args)
                    committed.set()
                    self.assertTrue(resume.wait(10))
                    return lease

                async def requested():
                    with anyio.CancelScope() as scope:
                        scopes.append(scope)
                        await api.managed_response(self.owner, self.sid, fid, self.store, AsyncMock(), human=True)
                        self.fail('a cancelled download was served')

                with patch.object(self.store, 'begin_download', pause):
                    job = asyncio.create_task(requested())
                    try:
                        self.assertTrue(await asyncio.to_thread(committed.wait, 5))
                        if mode == 'scope':
                            scopes[0].cancel()
                        else:
                            job.cancel()
                            await asyncio.sleep(0)
                            job.cancel()
                        await asyncio.sleep(0)
                    finally:
                        resume.set()
                    if mode == 'task':
                        with self.assertRaises(asyncio.CancelledError):
                            await job
                    else:
                        await job
                with connect() as db:
                    row = db.execute('''SELECT d.completed_at,f.first_transfer_at
                      FROM platform.storage_downloads d JOIN platform.storage_files f USING(file_id)
                      WHERE d.file_id=%s''', (fid,)).fetchone()
                self.assertIsNotNone(row['completed_at'])
                self.assertIsNone(row['first_transfer_at'])
                self.store.expire_file(self.owner, self.sid, fid)
                self.store.cleanup()
                self.assertFalse((self.directory_path/fid).exists())

    async def test_file_checksum_releases_account_lock_and_lease_prevents_cleanup(self):
        fid = self.seed_download()
        lease = self.store.begin_download(self.owner, self.sid, fid)
        read = self.store.blobs.download_hashes
        entered, resume = threading.Event(), threading.Event()

        def paused(*args):
            entered.set()
            self.assertTrue(resume.wait(12))
            return read(*args)

        def unrelated_io():
            self.assertTrue(self.store.list_files(self.owner))
            self.store.expire_file(self.owner, self.sid, fid)
            self.assertGreaterEqual(self.store.cleanup()['deferred'], 1)
            self.assertTrue((self.directory_path/fid).is_file())

        with patch.object(self.store.blobs, 'download_hashes', paused):
            job = asyncio.create_task(asyncio.to_thread(self.store.read_download, self.owner, self.sid,
                                                         lease['lease_id'], block_hashes=True))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                await asyncio.wait_for(asyncio.to_thread(unrelated_io), 5)
            finally:
                resume.set()
            self.assertEqual(len(await job), 2)
        self.store.abandon_download(self.owner, self.sid, lease['lease_id'])
        self.store.cleanup()
        self.assertFalse((self.directory_path/fid).exists())

    async def test_stale_lease_or_changed_descriptor_discards_verified_results(self):
        for mode in ('abandoned', 'expired', 'changed'):
            with self.subTest(mode=mode):
                fid = self.seed_download()
                lease = self.store.begin_download(self.owner, self.sid, fid)
                read = self.store.blobs.download_hashes

                def race(*args):
                    data = read(*args)
                    if mode == 'abandoned':
                        self.store.abandon_download(self.owner, self.sid, lease['lease_id'])
                    elif mode == 'expired':
                        with connect() as db:
                            db.execute('UPDATE platform.storage_downloads SET expires_at=clock_timestamp() WHERE lease_id=%s',
                                       (lease['lease_id'],))
                    else:
                        with connect() as db:
                            db.execute('UPDATE platform.storage_downloads SET expected_sha256=%s WHERE lease_id=%s',
                                       ('e'*64,lease['lease_id']))
                    return data

                with patch.object(self.store.blobs,'download_hashes', race):
                    with self.assertRaisesRegex(storage.StorageError, 'storage_download_expired'):
                        self.store.read_download(self.owner, self.sid, lease['lease_id'], block_hashes=True)
                self.store.abandon_download(self.owner, self.sid, lease['lease_id'])

    async def test_revocation_during_hash_and_replaced_file_never_count_as_downloads(self):
        fid = self.seed_download()
        async def revoke():
            raise storage.StorageError('revoked', 403)
        with self.assertRaisesRegex(storage.StorageError, 'revoked'):
            await api.managed_response(self.owner, self.sid, fid, self.store, revoke, human=True)
        response = await api.managed_response(self.owner, self.sid, fid, self.store, AsyncMock(), human=True)
        self.assertEqual(len(await anext(response.body_iterator)), storage.DOWNLOAD_BLOCK_BYTES)
        replacement = self.directory_path/'replacement'
        replacement.write_bytes(b'B'*(storage.DOWNLOAD_BLOCK_BYTES+1))
        replacement.replace(self.directory_path/fid)
        with self.assertRaisesRegex(storage.StorageError, 'storage_blob_changed'):
            await anext(response.body_iterator)
        with connect() as db:
            self.assertIsNone(db.execute('SELECT first_transfer_at FROM platform.storage_files WHERE file_id=%s',
                                         (fid,)).fetchone()['first_transfer_at'])
            self.assertEqual(db.execute('SELECT count(*) AS n FROM platform.storage_downloads WHERE file_id=%s AND completed_at IS NULL',
                                        (fid,)).fetchone()['n'], 0)

    async def test_workspace_limit_memory_integrity_and_native_interoperation(self):
        loop = asyncio.get_running_loop()
        self.addCleanup(loop.set_debug, loop.get_debug())
        loop.set_debug(False)
        size = files.MAX_FILE_BYTES
        reader = self.reader(size)
        tracemalloc.start()
        try:
            response = await self.deliver(reader)
            delivered = hashlib.sha256()
            total = 0
            async for block in response.body_iterator:
                self.assertLessEqual(len(block), storage.DOWNLOAD_BLOCK_BYTES)
                delivered.update(block)
                total += len(block)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        print(f'managed_workspace file_bytes={size} traced_peak_bytes={peak}', flush=True)
        self.assertLess(peak, 12 * files.CHUNK_BYTES)
        self.assertEqual(total, size)
        [row] = self.store.list_files(self.owner)
        self.assertEqual(row['sha256'], delivered.hexdigest())
        blob = self.directory_path / row['file_id']
        self.assertEqual(stat.S_IMODE(blob.stat().st_mode), 0o600)
        self.assertEqual(list(self.directory_path.iterdir()), [blob])
        source = reader.info
        key = storage.workspace_request_id(source['absolutePath'], source['version'], hashlib.sha256(b'synthetic').hexdigest())
        reserved = self.store.reserve(self.owner, self.sid, request_id=key, kind='ordinary', name='test.bin',
            media_type='application/octet-stream', size=size, sha256=delivered.hexdigest(), workspace_source=True)
        self.assertEqual(reserved['file_id'], row['file_id'])
        with self.assertRaisesRegex(storage.StorageError, 'idempotency_conflict'):
            self.store.reserve(self.owner, self.sid, request_id=key, kind='ordinary', name='test.bin',
                media_type='application/octet-stream', size=size, sha256='7' * 64, workspace_source=True)

    async def test_interrupted_workspace_releases_part_and_retries_original_reservation(self):
        reader = self.reader(2 * files.CHUNK_BYTES, interrupt=True)
        with self.assertRaises(ClientDisconnect):
            await self.deliver(reader)
        reader.close.assert_awaited()
        self.assertEqual(list(self.directory_path.iterdir()), [])
        [row] = self.store.list_files(self.owner)
        self.assertIsNone(row['sha256'])
        self.assertEqual(row['status'], 'reserved')
        with connect() as db:
            self.assertEqual(db.execute('SELECT count(*) AS n FROM platform.storage_source_copies WHERE owner_key=%s',
                                        (self.owner,)).fetchone()['n'], 0)
        retry = self.reader(reader.info['bytes'])
        retry.info = reader.info
        response = await self.deliver(retry)
        async for _ in response.body_iterator:
            pass
        [committed] = self.store.list_files(self.owner)
        self.assertEqual((committed['file_id'], committed['status']), (row['file_id'], 'active'))

    async def test_native_upload_integrity_revocation_and_tool_read_preserves_retention(self):
        chunk = bytes(range(256)) * 4096
        digest = hashlib.sha256(chunk * 2).hexdigest()
        async def send(body, sha=digest):
            parts = iter(body)
            async def receive():
                next_part = next(parts, b'')
                return {'type':'http.request', 'body':next_part, 'more_body':bool(next_part)}
            header = {'x-maimi-session-id':self.sid, 'content-length':str(len(chunk) * 2), 'x-maimi-sha256':sha,
                      'x-maimi-request-id':str(uuid4()), 'x-maimi-filename':base64.urlsafe_b64encode(b'file').decode().rstrip('=')}
            request = Request({'type':'http','method':'POST','query_string':b'',
                               'headers':[(k.encode(),v.encode()) for k,v in header.items()]}, receive)
            return await api.native_upload(request)
        with patch.object(api, 'native_actor', AsyncMock(return_value='employee')):
            for body, sha in (([chunk], digest), ([chunk] * 3, digest), ([chunk] * 2, 'a'*64)):
                self.assertEqual((await send(body, sha)).status_code, 400)
                self.assertEqual(list(self.directory_path.iterdir()), [])
        with patch.object(api, 'native_actor', AsyncMock(side_effect=['employee','other'])):
            self.assertEqual((await send([chunk] * 2)).status_code, 403)
            self.assertEqual(list(self.directory_path.iterdir()), [])
        with patch.object(api, 'native_actor', AsyncMock(return_value='employee')):
            self.assertEqual((await send([chunk] * 2)).status_code, 201)
            [row] = [r for r in self.store.list_files(self.owner) if r['status'] == 'active']
            request = Request({'type':'http','method':'GET','query_string':b'',
                               'headers':[(b'x-maimi-session-id',self.sid.encode())]})
            response = await api.native_read(row['file_id'], request)
            self.assertEqual(response.headers['x-maimi-sha256'], digest)
            self.assertEqual([part async for part in response.body_iterator], [chunk,chunk])
            self.assertEqual(self.store.inspect(self.owner, self.sid, row['file_id'])['expires_at'], row['expires_at'])
            with connect() as db:
                self.assertIsNone(db.execute('SELECT first_transfer_at FROM platform.storage_files WHERE file_id=%s',
                                             (row['file_id'],)).fetchone()['first_transfer_at'])
                self.assertEqual(db.execute('SELECT count(*) AS n FROM platform.storage_downloads WHERE file_id=%s AND completed_at IS NULL',
                                            (row['file_id'],)).fetchone()['n'], 0)

    async def test_workspace_native_output_never_journals_a_failed_publish_and_retries_same_object(self):
        payload = b'one physical object', b' exact bytes'
        raw = b''.join(payload)
        token = 'S' * 43
        fingerprint = hashlib.sha256(token.encode()).hexdigest()
        path = '/workspace/maimi-outputs/' + self.sid[8:] + '-' + str(uuid4()) + '/synthetic.bin'
        with connect() as db:
            db.execute('INSERT INTO platform.worker_runtime_owners(owner_key) VALUES(%s)', (self.owner,))
            db.execute("""INSERT INTO platform.worker_runtime_reservations(owner_key,generation,request_id,purpose,
                state,expires_at,catalog_hash,policy_hash,empty_storage,handle,runtime_fingerprint)
                VALUES(%s,1,%s,'worker','BOUND',4000000000,%s,%s,true,'{}',%s)""",
                       (self.owner, uuid4(), 'a'*64, 'b'*64, fingerprint))
            db.execute("INSERT INTO platform.native_sessions(owner_key,session_id,header) VALUES(%s,%s,'{}')",
                       (self.owner,self.sid))
        def b64(value):
            return base64.urlsafe_b64encode(value.encode()).decode().rstrip('=')
        headers = {'authorization':'Bearer '+token, 'x-maimi-owner':self.owner, 'x-maimi-session-id':self.sid,
                   'x-maimi-generation':'1', 'x-maimi-source-path':b64(path),
                   'x-maimi-source-version':b64(f'7:1:{len(raw)}:1:1'), 'x-maimi-sha256':hashlib.sha256(raw).hexdigest(),
                   'content-length':str(len(raw))}
        async def output():
            parts = iter(payload)
            async def receive():
                block = next(parts, b'')
                return {'type':'http.request','body':block,'more_body':bool(block)}
            request = Request({'type':'http','method':'POST','query_string':b'',
                               'headers':[(k.encode(),v.encode()) for k,v in headers.items()]}, receive)
            return await api.native_output(request)
        with patch.object(api.cloud, 'manager', AsyncMock(return_value={'authorized':True,'generation':1})):
            with patch.object(self.store.blobs, 'publish', side_effect=OSError(errno.ENOSPC, 'fixture')):
                self.assertEqual((await output()).status_code, 507)
                self.assertIsNone(self.store.published_output(self.owner, self.sid, path))
            self.assertEqual((await output()).status_code, 201)
            self.assertEqual((await output()).status_code, 201)
        fid = self.store.published_output(self.owner, self.sid, path)
        self.assertEqual([p.name for p in self.directory_path.iterdir()], [fid])
        self.assertEqual((self.directory_path / fid).read_bytes(), raw)

    async def test_concurrent_retries_preserve_a_staged_object_and_recover_partial_write(self):
        payload = b'expected bytes'
        digest = hashlib.sha256(payload).hexdigest()
        row = self.store.reserve(self.owner, self.sid, request_id='retry', kind='ordinary', name='file',
                                 media_type='application/octet-stream', size=len(payload), sha256=digest)
        fid = row['file_id']
        self.directory_path.mkdir(mode=0o700)
        part = self.directory_path / (fid + '.part')
        part.write_bytes(payload[:3])  # Previous writer exited before recording a full part.
        with self.store.receive_file(self.owner, self.sid, fid, digest) as upload:
            upload.write(payload)
        inode = part.stat().st_ino
        with self.assertRaisesRegex(storage.StorageError, 'content_mismatch'):
            with self.store.receive_file(self.owner, self.sid, fid, digest) as invalid:
                invalid.write(b'x' * len(payload))
        self.assertEqual((part.stat().st_ino, part.read_bytes()), (inode, payload))
        async def blocks():
            yield payload
        results = await asyncio.gather(*(api.receive_and_publish(blocks(), self.store, self.owner, self.sid, fid,
                                                                  AsyncMock(), expected_sha=digest) for _ in range(3)))
        self.assertTrue(all(r['file_id'] == fid and r['status'] == 'active' for r in results))
        self.assertEqual([p.name for p in self.directory_path.iterdir()], [fid])
        self.assertEqual((self.directory_path / fid).stat().st_ino, inode)
