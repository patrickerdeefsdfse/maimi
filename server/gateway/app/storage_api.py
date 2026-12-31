"""Authenticated managed-file transport. No request accepts owner or disk path."""
from __future__ import annotations
import asyncio
import base64
import functools
import hashlib
import logging
import re
import time
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import personal_cloud as cloud
from .cloud_retention import _finish_thread
from .file_spool import spool_status
from .iam_oauth import IAMFailure
from .storage_lifecycle import DOWNLOAD_BLOCK_BYTES, StorageError, default_store, identity, require,managed_output_path,workspace_request_id

router = APIRouter()
logger = logging.getLogger(__name__)
HEADERS = {'Cache-Control': 'no-store', 'Pragma': 'no-cache', 'X-Content-Type-Options': 'nosniff'}
UUID = r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'
NATIVE_PREFIX = '/internal/storage/native'
_receive_slots = anyio.CapacityLimiter(3)


def internal_route(request):
    path, method = request.url.path, request.method
    return ((path == NATIVE_PREFIX + '/files' and method == 'POST') or
            (path == NATIVE_PREFIX + '/output' and method == 'POST') or
            (re.fullmatch(NATIVE_PREFIX + '/files/' + UUID, path) is not None and method == 'GET') or
            (path == NATIVE_PREFIX + '/resolve' and method == 'POST') or
            (path == NATIVE_PREFIX + '/events' and method == 'GET'))


async def invoke(fn, *args, wait_for_io=False, **kwargs):
    try:
        runner = _finish_thread if wait_for_io else asyncio.to_thread
        return await runner(functools.partial(fn, *args, **kwargs))
    except StorageError:
        raise
    except OSError as exc:
        raise StorageError('storage_temporarily_unavailable', spool_status(exc)) from None
    except Exception:
        raise StorageError('storage_temporarily_unavailable', 503) from None


def response(value, status=200):
    return JSONResponse(jsonable_encoder(value), status_code=status, headers=HEADERS)


def error(exc):
    return response({'detail': exc.code}, exc.status)


async def native_actor(request):
    auth = request.headers.get('authorization', '')
    require(auth.startswith('Bearer ') and len(auth) <= 100, 'storage_authentication_required', 401)
    return await cloud.lease_actor(auth[7:])


def session_header(request):
    value = request.headers.get('x-maimi-session-id', '')
    identity('0' * 32, value)
    return value


def encoded_header(request,name,maximum):
    raw=request.headers.get(name,'')
    require(re.fullmatch(r'[A-Za-z0-9_-]{1,6000}',raw) is not None,'storage_output_descriptor_invalid',400)
    try:value=base64.urlsafe_b64decode(raw+'='*(-len(raw)%4)).decode('utf-8','strict')
    except (ValueError,UnicodeError):raise StorageError('storage_output_descriptor_invalid',400) from None
    require(0<len(value)<=maximum,'storage_output_descriptor_invalid',400)
    return value


async def receive_and_publish(chunks, store, owner, session, file_id, authorize, *, expected_sha=None, native_guard=None):
    # Each transfer holds only its reservation row while bytes arrive. Bound
    # admissions independently of the browser upload which can call this route.
    async with _receive_slots:
        writer = store.receive_file(owner, session, file_id, expected_sha)
        try:
            with anyio.CancelScope(shield=True):
                upload = await invoke(writer.__enter__, wait_for_io=True)
            async for chunk in chunks:
                if chunk:
                    await invoke(upload.write, chunk, wait_for_io=True)
            await authorize()
        except BaseException as exc:
            with anyio.CancelScope(shield=True):
                await invoke(writer.__exit__, type(exc), exc, exc.__traceback__, wait_for_io=True)
            raise
        with anyio.CancelScope(shield=True):
            await invoke(writer.__exit__, None, None, None, wait_for_io=True)
        return await invoke(store.publish_received, owner, session, file_id, upload.digest.hexdigest(),
                            native_guard=native_guard)


@router.post(NATIVE_PREFIX+'/output')
async def native_output(request:Request):
    """Only the current owner worker can register an allocated output source."""
    try:
        require(not request.query_params and not request.headers.get('origin') and not request.headers.get('sec-fetch-site'),'storage_query_invalid',400)
        owner=request.headers.get('x-maimi-owner','');session=session_header(request);identity(owner,session)
        authorization=request.headers.get('authorization','');generation_text=request.headers.get('x-maimi-generation','')
        require(re.fullmatch(r'Bearer [A-Za-z0-9_-]{43}',authorization) is not None,'storage_authentication_required',401)
        require(re.fullmatch(r'[1-9][0-9]{0,15}',generation_text) is not None,'storage_generation_invalid',400)
        generation=int(generation_text);token=authorization[7:]
        async def authorized():
            result=await cloud.manager('POST','/v1/hosts/'+owner+'/history-authorize',{'generation':generation,'route_token':token})
            require(result=={'authorized':True,'generation':generation},'storage_authentication_required',403)
        await authorized()
        path=managed_output_path(session,encoded_header(request,'x-maimi-source-path',4096))
        version=encoded_header(request,'x-maimi-source-version',256)
        raw_length=request.headers.get('content-length','')
        require(re.fullmatch(r'0|[1-9][0-9]{0,8}',raw_length) is not None and int(raw_length)<=32*1024**2,'storage_upload_too_large',413)
        size=int(raw_length)
        require(re.fullmatch(r'[0-9]{1,30}:[0-9]{1,30}:[0-9]{1,12}:-?[0-9]{1,30}:-?[0-9]{1,30}',version) is not None and
                int(version.split(':')[2])==size,'storage_output_descriptor_invalid',400)
        fingerprint=hashlib.sha256(token.encode()).hexdigest();guard=(generation,fingerprint);store=default_store()
        record=await invoke(store.reserve,owner,session,request_id=workspace_request_id(path,version,fingerprint),kind='ordinary',
            name=path.rsplit('/',1)[-1],media_type='application/octet-stream',size=size,sha256=request.headers.get('x-maimi-sha256',''),native_guard=guard,workspace_source=True)
        result=await receive_and_publish(request.stream(),store,owner,session,record['file_id'],authorized,
            expected_sha=request.headers.get('x-maimi-sha256',''),native_guard=guard)
        # A failed NAS write must never schedule deletion of the sole C copy.
        await invoke(store.record_source_copy,owner,session,record['file_id'],path=path,version=version,runtime_fingerprint=fingerprint,native_guard=guard)
        return response(result,201)
    except StorageError as exc:return error(exc)


@router.post(NATIVE_PREFIX + '/resolve')
async def native_resolve(request: Request):
    try:
        actor = await native_actor(request)
        require(not request.query_params, 'storage_query_invalid', 400)
        data = bytearray()
        async for chunk in request.stream():
            require(len(data) + len(chunk) <= 4096, 'storage_request_invalid', 400)
            data.extend(chunk)
        import json
        try:
            body = json.loads(data)
        except (ValueError, UnicodeError):
            raise StorageError('storage_request_invalid', 400) from None
        required = {'sha256', 'name', 'bytes'}
        require(type(body) is dict and set(body) in (required, required | {'imageMediaType'}),
                'storage_request_invalid', 400)
        if 'imageMediaType' in body:
            require(isinstance(body['imageMediaType'], str), 'storage_request_invalid', 400)
        return response(await invoke(default_store().resolve_native, cloud.owner_key(actor), session_header(request),
                                     sha256=body['sha256'], name=body['name'], size=body['bytes'],
                                     image_media_type=body.get('imageMediaType')))
    except StorageError as exc:
        return error(exc)


@router.post(NATIVE_PREFIX + '/files')
async def native_upload(request: Request):
    try:
        actor = await native_actor(request)
        require(not request.query_params, 'storage_query_invalid', 400)
        session = session_header(request)
        length = request.headers.get('content-length', '')
        require(re.fullmatch(r'0|[1-9][0-9]{0,8}', length) is not None and int(length) <= 32 * 1024**2,
                'storage_upload_too_large', 413)
        size = int(length)
        encoded = request.headers.get('x-maimi-filename', '')
        require(re.fullmatch(r'[A-Za-z0-9_-]{1,1280}', encoded) is not None, 'storage_filename_invalid', 400)
        try:
            name = base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)).decode('utf-8', 'strict')
        except (ValueError, UnicodeError):
            raise StorageError('storage_filename_invalid', 400) from None
        owner, store = cloud.owner_key(actor), default_store()
        reserved = await invoke(store.reserve, owner, session, request_id=request.headers.get('x-maimi-request-id', ''),
            kind='ordinary', name=name, media_type=request.headers.get('content-type', 'application/octet-stream'),
            size=size, sha256=request.headers.get('x-maimi-sha256', ''))
        async def authorized():
            current = await native_actor(request)
            require(current == actor, 'storage_authentication_required', 403)
        value = await receive_and_publish(request.stream(), store, owner, session, reserved['file_id'], authorized,
                                          expected_sha=request.headers.get('x-maimi-sha256', ''))
        return response(value, 201)
    except StorageError as exc:
        return error(exc)


@router.get(NATIVE_PREFIX + '/files/{file_id}')
async def native_read(file_id: str, request: Request):
    try:
        actor = await native_actor(request)
        require(not request.query_params, 'storage_query_invalid', 400)
        session, owner, store = session_header(request), cloud.owner_key(actor), default_store()
        async def authorized():
            current = await native_actor(request)
            require(current == actor, 'storage_authentication_required', 403)
        return await managed_response(owner, session, file_id, store, authorized, human=False)
    except StorageError as exc:
        return error(exc)


@router.get(NATIVE_PREFIX + '/events')
async def native_events(request: Request):
    try:
        actor = await native_actor(request)
        require(set(request.query_params) <= {'after'}, 'storage_query_invalid', 400)
        raw = request.query_params.get('after', '0')
        require(re.fullmatch(r'[0-9]{1,18}', raw) is not None, 'storage_query_invalid', 400)
        return response({'events': await invoke(default_store().events, cloud.owner_key(actor), after=int(raw))})
    except StorageError as exc:
        return error(exc)


@router.get('/v1/storage/usage')
async def usage(request: Request):
    try:
        actor = await cloud.actor_for(request)
        require(not request.query_params, 'storage_query_invalid', 400)
        return response(await invoke(default_store().usage, cloud.owner_key(actor)))
    except StorageError as exc:
        return error(exc)


@router.get('/v1/storage/files')
async def list_files(request: Request):
    try:
        actor = await cloud.actor_for(request)
        require(set(request.query_params) <= {'offset'}, 'storage_query_invalid', 400)
        raw = request.query_params.get('offset', '0')
        require(re.fullmatch(r'[0-9]{1,5}', raw) is not None, 'storage_query_invalid', 400)
        return response({'files': await invoke(default_store().list_files, cloud.owner_key(actor), offset=int(raw))})
    except StorageError as exc:
        return error(exc)


@router.post('/v1/storage/files/{file_id}/delete')
async def delete_file(file_id: str, request: Request):
    try:
        actor = await cloud.actor_for(request)
        require(not request.query_params, 'storage_query_invalid', 400)
        session = session_header(request)
        # Deletion is queued; clients see quota until exact physical ACK.
        return response(await invoke(default_store().expire_file, cloud.owner_key(actor), session, file_id), 202)
    except StorageError as exc:
        return error(exc)


class ManagedDownloadResponse(StreamingResponse):
    def __init__(self, content, *, abandon, **kwargs):
        super().__init__(content, **kwargs)
        self.abandon = abandon

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # The stream may never start, or may be suspended in send() after a yield.
            await self.abandon()


async def human_download_response(request, *, owner, session, file_id, store=None):
    """Can be used by the existing authenticated project artifact route."""
    async def authorized():
        actor = await cloud.actor_for(request)
        require(cloud.owner_key(actor) == owner, 'storage_authentication_required', 403)
    return await managed_response(owner, session, file_id, store or default_store(), authorized, human=True,
                                  request_headers=getattr(request, "headers", None))


def _download_range(headers, size, etag):
    """Half-open single byte range. Ignore unsupported requests and stale validators."""
    if not headers or headers.get('if-range', etag) != etag:
        return None
    value = headers.get('range', '').strip()
    match = re.fullmatch(r'bytes=([0-9]{0,18})-([0-9]{0,18})', value, re.IGNORECASE)
    if not match or not any(match.groups()):
        return None
    start, last = match.groups()
    if not start:
        return max(0, size - int(last)), size
    start = int(start)
    if last and int(last) < start:
        return None
    return start, min(size, int(last) + 1) if last else size


async def managed_response(owner, session, file_id, store, authorize, *, human, request_headers=None, preview_window=None):
    lease = None
    settled = False

    def acquire():
        nonlocal lease
        # _finish_thread drains the database call even if the request task is
        # cancelled. Keep its committed lease available to the cleanup path.
        lease = store.begin_download(owner, session, file_id)

    async def abandon():
        nonlocal settled
        if settled or lease is None:
            return
        settled = True
        with anyio.move_on_after(3, shield=True) as cleanup:
            try:
                await invoke(store.abandon_download, owner, session, lease['lease_id'])
            except StorageError:
                logger.warning('Managed download cleanup will fall back to lease expiration')
                return
        if cleanup.cancel_called:
            logger.warning('Managed download cleanup timed out')

    try:
        with anyio.CancelScope(shield=True):
            await invoke(acquire, wait_for_io=True)
        await anyio.lowlevel.checkpoint_if_cancelled()
        size = lease['expected_bytes']
        deadline = time.monotonic() + lease['lease_seconds']
        span = None
        if human:
            # Bind resumes to this exact object, even when a workspace path is reused.
            etag = '"' + hashlib.sha256(f"{file_id}:{lease['sha256']}".encode()).hexdigest() + '"'
            span = _download_range(request_headers, size, etag)
            if span and span[0] >= span[1]:
                await authorize()
                await abandon()
                return Response(status_code=416, headers={**HEADERS, 'ETag': etag,
                    'Accept-Ranges': 'bytes', 'Content-Range': f'bytes */{size}'})
        first, stop = span or (0, size)
        if preview_window is not None:
            # This is an internal DSH read window, never a browser Range header.
            # It is bound to an inspected file and cannot complete a human download.
            first, stop, expected_size, expected_digest = preview_window
            require(not human and request_headers is None, 'storage_query_invalid', 400)
            if size != expected_size or lease['sha256'] != expected_digest:
                raise IAMFailure(409, 'personal_cloud_file_changed')
            require(type(first) is int and type(stop) is int and 0 <= first < stop <= size,
                    'storage_query_invalid', 400)
        if size > DOWNLOAD_BLOCK_BYTES:
            # Verify the entire object before sending its first byte. Recheck each
            # block before delivery so even an out-of-band edit cannot reach a client.
            hashes = await invoke(store.read_download, owner, session, lease['lease_id'], block_hashes=True)
            data = None
        else:
            hashes = ()
            data = await invoke(store.read_download, owner, session, lease['lease_id'])
        await authorize()
        last_check = time.monotonic()
    except BaseException:
        await abandon()
        raise

    async def check_delivery():
        # Backpressure can pause even a small download, including between
        # response headers and the first byte. Use the same clock for both paths.
        nonlocal last_check
        now = time.monotonic()
        require(now < deadline, 'storage_download_expired', 410)
        if now - last_check >= 5:
            await authorize()
            last_check = time.monotonic()
            require(last_check < deadline, 'storage_download_expired', 410)

    async def body():
        nonlocal settled
        try:
            if data is None:
                for index in range(first // DOWNLOAD_BLOCK_BYTES, (stop - 1) // DOWNLOAD_BLOCK_BYTES + 1):
                    digest = hashes[index]
                    offset = index * DOWNLOAD_BLOCK_BYTES
                    require(time.monotonic() < deadline, 'storage_download_expired', 410)
                    block = await invoke(store.blobs.download_block, owner, file_id, size, index, digest)
                    await check_delivery()
                    yield block[max(first - offset, 0):stop - offset]
            else:
                for start in range(first, stop, 256 * 1024):
                    await check_delivery()
                    yield data[start:min(stop, start + 256 * 1024)]
            # Partial reads never imply a complete download or shorten retention.
            if human and first == 0 and stop == size:
                # Only human transfers may change retention. Native reads release
                # their lease unchanged in the finally clause.
                await check_delivery()
                await invoke(store.finish_download, owner, session, lease['lease_id'],
                             bytes_received=size, sha256=lease['sha256'])
                settled = True
        finally:
            await abandon()
    headers = {**HEADERS, 'Content-Length': str(stop - first)}
    if human:
        headers.update({'Accept-Ranges': 'bytes', 'ETag': etag})
        if span:
            headers['Content-Range'] = f'bytes {first}-{stop-1}/{size}'
        headers.update({'Content-Disposition': "attachment; filename*=UTF-8''" + quote(lease['name'], safe=''),
                        'Content-Security-Policy': "default-src 'none'; sandbox"})
    else:
        headers['X-Maimi-SHA256'] = lease['sha256']
    return ManagedDownloadResponse(body(), abandon=abandon, status_code=206 if span else 200,
        media_type=lease['media_type'] if human else 'application/octet-stream', headers=headers)


@router.get('/v1/storage/files/{file_id}/download')
async def download(file_id: str, request: Request):
    try:
        actor = await cloud.actor_for(request)
        require(set(request.query_params) == {'session_id'}, 'storage_query_invalid', 400)
        return await human_download_response(request, owner=cloud.owner_key(actor),
            session=request.query_params['session_id'], file_id=file_id)
    except StorageError as exc:
        return error(exc)
