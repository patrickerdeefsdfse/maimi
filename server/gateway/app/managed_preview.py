"""Browser-only projection of existing, scoped NAS objects into DSH previews.

Do not grant a chat host filesystem capabilities, resolve arbitrary paths, or
mark a preview as an employee download. The normal task sandbox stays closed.
"""
import asyncio
from io import StringIO
from itertools import islice
import json
import re
import secrets
import threading

from fastapi.responses import JSONResponse, Response

from . import personal_cloud as cloud, storage_lifecycle as storage
from .iam_oauth import IAMFailure
from .personal_cloud_files import HEADERS, SESSION_ID, file_path
from .restricted_transfer import published
from .storage_api import invoke, managed_response, ManagedDownloadResponse

OUTPUT = '/workspace/maimi-outputs/'
INPUT = '/state/dsh/attachments/v1/files/'
REFERENCE = re.compile(re.escape(INPUT) + r'([a-f0-9]{2})/([a-f0-9]{64})/([^/]{1,255})')
_large_previews = threading.BoundedSemaphore(4)
BINARY_MAX = 32 * 1024**2
WINDOW_MAX = 2 * 1024**2
LINES_MAX = 5000
IMAGE_MAX = 12 * 1024**2
SCOPE_METHODS = {'workspaceFiles/stat', 'workspaceFiles/readBytes', 'workspaceFiles/read'}


def browser_path(path):
    """DSH can reopen generated cards relative to the session's /workspace."""
    if not isinstance(path, str):
        return None
    if path.startswith('maimi-outputs/'):
        path = '/workspace/' + path
    return path if path.startswith((INPUT, OUTPUT)) else None


async def check_session(actor, owner, session):
    # A managed file may outlive its chat process. Retain the deletion fence
    # even when no running chat host is needed to serve the bytes.
    if cloud.retention.enabled():
        await asyncio.to_thread(cloud.retention.access, owner, actor.user_no, session_id=session)


async def lookup_output(lookup, store, owner, session, path, *, wait):
    # A card can render just before the publisher commits the output row.
    # Only retry a missing row; expiry, cancellation and access failures
    # must propagate immediately. No file or command is ever resubmitted.
    for delay in ((0, .2, .5) if wait else (0,)):
        if delay:
            await asyncio.sleep(delay)
        key = await invoke(lookup, store, owner, session, path)
        if key:
            return key
    return None


class ManagedPreview:
    def __init__(self, request, actor, store, session, path, record):
        self.request, self.actor, self.store = request, actor, store
        self.session, self.owner, self.file_id = session, cloud.owner_key(actor), record['file_id']
        self.digest = record['sha256']
        self.info = {'absolutePath': path, 'version': 'sha256:' + self.digest, 'bytes': record['expected_bytes']}
        self.response = None

    @classmethod
    async def open(cls, request, actor, session, path, *, wait=False):
        path = browser_path(path)
        if not path or not storage.configured():
            return None
        if not isinstance(session, str) or not SESSION_ID.fullmatch(session):
            raise IAMFailure(400, 'personal_cloud_file_scope_invalid')
        if request.headers.get('authorization') or actor.network_mode != 'public':
            raise IAMFailure(403, 'web_session_required')
        path = file_path(path)
        store, owner = await invoke(storage.default_store), cloud.owner_key(actor)
        await check_session(actor, owner, session)
        if path.startswith(INPUT):
            match = REFERENCE.fullmatch(path)
            if not match or not match[2].startswith(match[1]):
                raise IAMFailure(400, 'personal_cloud_file_path_invalid')
            record = await invoke(store.inspect_native_file, owner, session, sha256=match[2], name=match[3])
        else:
            # Exact same publisher lookup as an explicit download, including
            # nested directories and earlier workspace source copies.
            key = await lookup_output(published, store, owner, session, path, wait=wait)
            if not key:
                return None  # A still-running task might not have published it yet.
            record = await invoke(store.inspect, owner, session, key)
        source = cls(request, actor, store, session, path, record)
        await source.authorize()
        return source

    async def authorize(self):
        current = await cloud.actor_for(self.request)
        if (current.network_mode != 'public' or
                (current.user_no, current.account_no, current.auth_session_id) !=
                (self.actor.user_no, self.actor.account_no, self.actor.auth_session_id)):
            raise IAMFailure(401, 'personal_cloud_identity_changed')

    async def chunks(self, window=None):
        try:
            wanted = self.info['bytes'] if window is None else window[1] - window[0]
            self.response = await managed_response(
                self.owner, self.session, self.file_id, self.store, self.authorize, human=False,
                preview_window=window)
            if (self.response.headers.get('x-maimi-sha256') != self.digest or
                    self.response.headers.get('content-length') != str(wanted)):
                raise IAMFailure(409, 'personal_cloud_file_changed')
            async for block in self.response.body_iterator:
                yield block
        finally:
            await self.close()

    async def close(self):
        if self.response is not None:
            await self.response.abandon()

    async def read(self, start, length):
        parts = []
        remaining = min(length, max(0, self.info['bytes'] - start))
        if remaining:
            # Avoid re-reading all preceding blocks after the full integrity pass.
            stream = self.chunks((start, start + remaining, self.info['bytes'], self.digest))
            try:
                async for block in stream:
                    parts.append(block)
                    remaining -= len(block)
            finally:
                await stream.aclose()
            if remaining:
                raise IAMFailure(409, 'personal_cloud_file_changed')
        await self.authorize()
        return b''.join(parts)


def _result(rpc_id, *, value=None, error=None, data=None):
    result = {'ok': False, 'error': error} if error else {'ok': True, 'value': value}
    envelope = {'type': 'server-response', 'rpcId': rpc_id, 'result': result}
    if data is None:
        return JSONResponse(envelope, headers=HEADERS)
    prefix, suffix, media = _multipart(envelope)
    return Response(b''.join((prefix, data, suffix)), media_type=media, headers=HEADERS)


def _multipart(envelope):
    # Native DSH 0.4 byte codec. Encoding bytes in JSON would make the
    # sidebar reject successful responses before the renderer sees them.
    envelope['attachments'] = [{'path': ['data'], 'part': 'content', 'codec': 'bytes'}]
    boundary = 'maimi-' + secrets.token_hex(18)
    marker = b'--' + boundary.encode()
    metadata = json.dumps(envelope, separators=(',', ':')).encode()
    prefix = b''.join([marker, b'\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n', metadata, b'\r\n',
                     marker, b'\r\nContent-Disposition: form-data; name="content"; filename="bytes"\r\n'
                     b'Content-Type: application/octet-stream\r\n\r\n'])
    return prefix, b'\r\n' + marker + b'--\r\n', 'multipart/form-data; boundary=' + boundary


async def _large_binary(source, rpc_id, start, wanted):
    # Fetch the first validated chunk before responding, preserving normal RPC
    # errors for absent objects. A broken transfer cannot emit a complete frame.
    if not _large_previews.acquire(blocking=False):
        raise IAMFailure(503, 'personal_cloud_preview_busy')
    closed = False
    stream = None

    async def release():
        nonlocal closed
        if not closed:
            closed = True
            try:
                if stream is not None:
                    await stream.aclose()
            finally:
                _large_previews.release()

    try:
        info = source.info
        stream = source.chunks((start, start + wanted, info['bytes'], source.digest))
        first = await anext(stream, None)
        if not first or len(first) > wanted:
            raise IAMFailure(409, 'personal_cloud_file_changed')
        value = {**info, 'offset': start, 'data': None, 'eof': start + wanted == info['bytes']}
        prefix, suffix, media = _multipart({'type': 'server-response', 'rpcId': rpc_id,
                                            'result': {'ok': True, 'value': value}})

        async def parts():
            try:
                yield prefix
                await source.authorize()
                yield first
                remaining = wanted - len(first)
                async for block in stream:
                    remaining -= len(block)
                    if remaining < 0:
                        raise IAMFailure(409, 'personal_cloud_file_changed')
                    yield block
                if remaining:
                    raise IAMFailure(409, 'personal_cloud_file_changed')
                await source.authorize()
                yield suffix
            finally:
                await release()

        return ManagedDownloadResponse(parts(), abandon=release, media_type=media,
            headers={**HEADERS, 'Content-Length': str(len(prefix) + wanted + len(suffix))})
    except BaseException:
        await release()
        raise


def _window(arg, text):
    low, high = (1, LINES_MAX) if text else (0, WINDOW_MAX)
    key = 'limit' if text else 'length'
    if not isinstance(arg, dict) or set(arg) - {'offset', key}:
        raise IAMFailure(400, 'personal_cloud_preview_request_invalid')
    offset, limit = arg.get('offset', low), arg.get(key, high)
    if (type(offset) is not int or not low <= offset <= 2**53 - 1 or
            type(limit) is not int or not 1 <= limit <= high):
        raise IAMFailure(400, 'personal_cloud_preview_request_invalid')
    return offset, limit


async def _read(source, method, rpc_id, args):
    info = source.info
    if method == 'workspaceFiles/stat':
        return _result(rpc_id, value=info)
    if method == 'workspaceFiles/read':
        offset, limit = _window(args.get('range', {}), True)
        if info['bytes'] > WINDOW_MAX:
            raise IAMFailure(413, 'personal_cloud_file_too_large')
        try:
            raw = await source.read(0, WINDOW_MAX)
            # Windows "Unicode text" exports include a UTF-16 byte order
            # mark. Never guess an encoding for binary data or drop bad bytes.
            codec = 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
            text = raw.decode(codec)
            if '\0' in text:
                raise ValueError()
        except ValueError:
            return _result(rpc_id, error={'code': 'workspace-file/not-text', 'details': {},
                                          'message': '无法作为文本预览，请下载原文件。'})
        # Normalize CR/LF only in the display projection. Keep a single page
        # of lines in memory even for exports with many blank rows.
        with StringIO(text, newline=None) as lines:
            page = list(islice(lines, offset - 1, offset - 1 + limit))
            eof = next(lines, None) is None
        return _result(rpc_id, value={**info, 'offset': offset, 'lines': len(page),
                                      'text': ''.join(page).removesuffix('\n'), 'eof': eof})
    options = args.get('options', {})
    if not isinstance(options, dict) or set(options) - {'range'}:
        raise IAMFailure(400, 'personal_cloud_preview_request_invalid')
    if 'range' in options:
        start, length = _window(options['range'], False)
    elif info['bytes'] <= BINARY_MAX:
        start, length = 0, info['bytes']
    else:
        raise IAMFailure(413, 'personal_cloud_file_too_large')
    wanted = min(length, max(0, info['bytes'] - start))
    if wanted > WINDOW_MAX:
        return await _large_binary(source, rpc_id, start, wanted)
    data = await source.read(start, length)
    return _result(rpc_id, value={**info, 'offset': start, 'data': None, 'eof': start + len(data) >= info['bytes']},
                   data=data)


async def preview_rpc(request, actor, method, body):
    """Handle only exact published or native file references. Leave other calls to DSH."""
    if (method not in SCOPE_METHODS or request.headers.get('authorization') or not isinstance(body, dict)
            or body.get('method') != method or body.get('type') != 'client-request'
            or not isinstance(body.get('payload'), dict)):
        return None
    args = body['payload'].get('args')
    if not isinstance(args, dict):
        return None
    # 0.4 carries {location:{path}}. Earlier clients used {path}.
    location = args.get('location', {'path': args.get('path')})
    if not isinstance(location, dict) or set(location) != {'path'} or not browser_path(location['path']):
        return None
    rpc_id = body.get('rpcId')
    if not isinstance(rpc_id, str) or not 1 <= len(rpc_id) <= 256:
        raise IAMFailure(400, 'personal_cloud_preview_request_invalid')
    allowed = {'workspaceFileScopeId', 'location' if 'location' in args else 'path'}
    if method.endswith('/readBytes'):
        allowed.add('options')
    if method.endswith('/read'):
        allowed.add('range')
    if set(args) - allowed or request.query_params:
        raise IAMFailure(400, 'personal_cloud_preview_request_invalid')
    try:
        source = await ManagedPreview.open(request, actor, args.get('workspaceFileScopeId'), location['path'], wait=True)
        if source is None:
            return None
        return await _read(source, method, rpc_id, args)
    except (storage.StorageError, IAMFailure) as exc:
        if exc.status in (401, 403):
            raise IAMFailure(exc.status, exc.code) from None
        code, message = {
            404: ('workspace-file/not-found', '文件已移除，请重新生成或上传。'),
            410: ('workspace-file/not-found', '文件已过期，请重新生成或上传。'),
            413: ('workspace-file/too-large', '文件超过预览限制，请下载原文件。'),
        }.get(exc.status, ('workspace-file/unavailable', '预览暂不可用，请稍后重试或下载原文件。'))
        return _result(rpc_id, error={'code': code, 'message': message, 'details': {}})


def image_type(path, data):
    ext = path.rsplit('.', 1)[-1].lower()
    if ext == 'png' and data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if ext in ('jpeg', 'jpg') and data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if ext == 'gif' and data.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if ext == 'webp' and data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return 'image/webp'
    raise IAMFailure(415, 'personal_cloud_image_invalid')


async def published_image(request, actor):
    """DSH Markdown images use /api/file?path=... without a session id."""
    if request.headers.get('authorization') or len(request.query_params.multi_items()) != 1:
        return None
    path = browser_path(request.query_params.get('path')) or ''
    match = re.match(re.escape(OUTPUT) + r'([a-f0-9-]{36})-', path)
    if not match or not re.search(r'\.(png|jpe?g|gif|webp)$', path, re.I) or not storage.configured():
        return None
    try:
        # A Markdown image request may race the publisher's 100 ms debounce.
        # Wait briefly only if no record exists. Never retry an authorization
        # or expiry error, and never read a temporary path from an executor.
        for wait in (0, .2, .5):
            if wait:
                await asyncio.sleep(wait)
            for sid in ('session-' + match[1], match[1]):
                source = await ManagedPreview.open(request, actor, sid, path)
                if source is None:
                    continue
                if source.info['bytes'] > IMAGE_MAX:
                    raise IAMFailure(413, 'personal_cloud_image_too_large')
                data = await source.read(0, IMAGE_MAX)
                return Response(data, media_type=image_type(path, data),
                                headers={**HEADERS, 'Content-Security-Policy': "default-src 'none'; sandbox",
                                         'Cross-Origin-Resource-Policy': 'same-origin'})
    except storage.StorageError as exc:
        raise IAMFailure(exc.status, exc.code) from None
    return None
