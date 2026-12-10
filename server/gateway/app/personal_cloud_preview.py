import asyncio
import json
import re
from contextlib import suppress

import anyio
import httpx
from fastapi.responses import StreamingResponse

from . import iam_oauth as iam
from . import personal_cloud as cloud
from .personal_cloud_files import file_path, SESSION_ID

TIMEOUT = 240
HEARTBEAT = 8
MAX_PENDING = 10
_pending = 0
_slots = asyncio.Semaphore(2)


class PreviewFailure(Exception):
    def __init__(self, message):
        self.message = message


def failure(message):
    raise PreviewFailure(message)


async def limited_body(request, maximum):
    result = bytearray()
    async for chunk in request.stream():
        result.extend(chunk)
        if len(result) > maximum:
            raise iam.IAMFailure(413, 'office_request_too_large')
    return bytes(result)

def strict_json(raw):
    def reject_constant(_value):
        raise ValueError('invalid JSON number')
    return json.loads(raw, parse_constant=reject_constant)

def binding(actor):
    return actor.user_no, actor.account_no, actor.auth_session_id

async def render(request):
    if request.headers.get('authorization'):
        raise iam.IAMFailure(403, 'web_session_required')
    actor = await cloud.actor_for(request)
    raw = await limited_body(request, 64 * 1024)
    try:
        body = strict_json(raw)
        if (not isinstance(body, dict) or body.get('type') != 'client-request'
                or body.get('method') not in ('officeToPdf/render', 'officeKit/render')
                or not isinstance(body.get('rpcId'), str) or not 1 <= len(body['rpcId']) <= 256):
            raise ValueError()
        args = body['payload']['args']
        if (not isinstance(args, dict) or set(args) - {'workspaceFileScopeId', 'path', 'priority'}
                or not isinstance(args.get('workspaceFileScopeId'), str)
                or not SESSION_ID.fullmatch(args['workspaceFileScopeId'])
                or args.get('priority', 'foreground') not in ('foreground', 'background')):
            raise ValueError()
        path = args.get('path')
        if not isinstance(path, str):
            raise ValueError()
        # Native resource addresses are commonly workspace-relative. The reader
        # resolves these only after verifying this real session's /workspace cwd.
        file_path(path, allow_relative=True)
        if not re.search(r'\.(docx?|xlsx?|pptx?)$', args['path'], re.I):
            raise ValueError()
    except (ValueError, KeyError, TypeError):
        raise iam.IAMFailure(400, 'personal_cloud_preview_request_invalid') from None

    async def stream():
        global _pending
        task = None
        counted = False
        acquired = False
        async def bounded_convert():
            nonlocal acquired
            await _slots.acquire()
            acquired = True
            from .workspace_office_preview import convert
            return await convert(request, args, generation_method=body['method'].replace('/render', '/generation'))

        async def response_body():
            nonlocal task, counted
            global _pending
            try:
                if _pending >= MAX_PENDING:
                    failure('文档预览服务正忙，请稍后重试，或先下载原文件。')
                _pending += 1
                counted = True
                task = asyncio.create_task(asyncio.wait_for(bounded_convert(), TIMEOUT))
                # JSON whitespace keeps the existing reverse proxy alive. The
                # native client still receives one ordinary server-response.
                yield b' \n'
                while not task.done():
                    await asyncio.wait({task}, timeout=HEARTBEAT)
                    current = await cloud.actor_for(request)
                    if binding(current) != binding(actor):
                        raise iam.IAMFailure(401, 'personal_cloud_identity_changed')
                    await cloud.touch_host(request, actor, activity=args.get('priority', 'foreground') == 'foreground')
                    if not task.done():
                        yield b' \n'
                result = {'ok': True, 'value': task.result()}
            except PreviewFailure as exc:
                result = {'ok': False, 'error': {'code': 'document-render/cloud-failed', 'details': {}, 'message': exc.message}}
            except asyncio.TimeoutError:
                result = {'ok': False, 'error': {'code': 'document-render/cloud-failed', 'details': {},
                    'message': '文档预览生成超时，可以先下载原文件。'}}
            except iam.IAMFailure as exc:
                message = ('登录或云端连接已失效，请重新进入后重试。' if exc.status in (401, 409)
                    else '文件无法读取或超过预览限制，可以先下载原文件。')
                result = {'ok': False, 'error': {'code': 'document-render/cloud-failed', 'details': {}, 'message': message}}
            except (httpx.HTTPError, OSError):
                result = {'ok': False, 'error': {'code': 'document-render/cloud-failed', 'details': {},
                    'message': '文档预览暂时不可用，可以先下载原文件。'}}
            yield json.dumps({'type': 'server-response', 'rpcId': body['rpcId'], 'result': result},
                ensure_ascii=False, separators=(',', ':')).encode('utf-8')

        try:
            async for chunk in response_body():
                yield chunk
        finally:
            if task is not None:
                if not task.done():
                    task.cancel()
                with anyio.move_on_after(5, shield=True):
                    with suppress(asyncio.CancelledError, Exception):
                        await task
            # Hold the slot until response transmission completes, so slow
            # clients cannot accumulate unbounded completed PDF buffers.
            if acquired:
                _slots.release()
            if counted:
                _pending -= 1

    return StreamingResponse(stream(), media_type='application/json',
        headers={**cloud.HEADERS, 'X-Content-Type-Options': 'nosniff', 'X-Accel-Buffering': 'no'})
