"""IAM-only CE worksheet. The page shell never carries worksheet or grant data."""
import json
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from . import ce_store as store, materials, materials_store as library


router = APIRouter(prefix="/maimi/ai/ce/api", include_in_schema=False)


def unavailable():
    library.reject(503, "看板暂不可用，请稍后刷新或联系管理员。")


def read(request, action, key=None):
    try:
        person = materials.actor(request, True)
        me, acl = store.permissions(person)
        params = request.query_params
        store.require(len(params.multi_items()) == len(params))
        if action == "board":
            result = store.board_page(me, params)
        elif action == "files":
            result = store.file_page(me, params)
        elif action == "access":
            store.require(not params)
            result = store.grants(me, acl)
        elif action == "download":
            store.require(not params)
            row, fp = store.open_attachment(me, key)
            try:
                # Recheck private grants after hashing a potentially large object.
                current, _ = store.permissions(materials.actor(request, True))
                store.allow(current["user"] == me["user"] and current["attachments"])
                headers = {**library.SAFE, "Content-Length": str(row["size"]),
                           "Content-Disposition": "attachment; filename*=UTF-8''" + quote(row["name"], safe=""),
                           "Content-Security-Policy": "default-src 'none'; sandbox", "Referrer-Policy": "no-referrer"}
                return StreamingResponse(materials.stream(fp), media_type="application/octet-stream",
                                         headers=headers, background=BackgroundTask(fp.close))
            except BaseException:
                fp.close()
                raise
        else:
            library.miss()
        response = JSONResponse(result, headers=library.SAFE)
        # Do not return a previously authorized page if a permission change
        # completed while the cold worksheet index or file list was built.
        current, _ = store.permissions(materials.actor(request, True))
        if current != me:
            library.reject(409, "查看权限已更新，请刷新看板。")
        return response
    except HTTPException:
        raise
    except Exception:
        unavailable()


@router.get("/board")
def board(request: Request):
    return read(request, "board")


@router.get("/access")
def access(request: Request):
    return read(request, "access")


@router.get("/files")
def files(request: Request):
    return read(request, "files")


@router.get("/download/{key}")
def download(request: Request, key: str):
    return read(request, "download", key)


def mutate(request, action, payload):
    try:
        person = materials.actor(request, True)
        with library.locked():
            # The page may be stale, or ACL edits may have committed while the
            # request waited for a different gateway's transaction.
            current = materials.actor(request, True)
            store.allow(current.user == person.user)
            me, acl = store.permissions(current)
            if action == "access":
                return store.set_grants(me, acl, payload)
            if action == "settings":
                store.allow(me["manager"])
                return store.settings(me, store.load("board"), payload)
            if action == "row":
                store.allow(me["edit"])
                return store.edit_row(me, store.load("board"), payload)
            library.miss()
    except HTTPException:
        raise
    except Exception:
        unavailable()


async def write(request, action):
    if request.headers.getlist("x-maimi-materials") != ["1"]:
        library.reject(403, "请通过麦米页面操作。")
    store.require(not request.query_params)
    body = bytearray()
    async for part in request.stream():
        if len(body) + len(part) > 512 * 1024:
            library.reject(413, "提交内容过大，请分次保存。")
        body.extend(part)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        library.reject(400, "请核对提交的内容。")
    store.require(isinstance(payload, dict))
    result = await run_in_threadpool(mutate, request, action, payload)
    return JSONResponse(result, headers=library.SAFE)


@router.post("/row")
async def update_row(request: Request):
    return await write(request, "row")


@router.post("/settings")
async def update_settings(request: Request):
    return await write(request, "settings")


@router.post("/access")
async def update_access(request: Request):
    return await write(request, "access")
