"""Department library and shared browser identity for the CE board.

Only the two blank page shells are public. Data operations use the gateway's
existing browser identity, per-operation membership and per-file permissions.
"""
from dataclasses import dataclass
import json
import os
import re
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.background import BackgroundTask

from . import materials_identity as identity
from . import materials_store as store

router = APIRouter(include_in_schema=False)


@dataclass(frozen=True)
class Actor:
    user: str
    ce: bool = False
    members: frozenset[str] = frozenset()
    manager: bool = False


def actor(request, ce):
    if not ce:
        member = identity.require_member(request)
        return Actor(member.user, members=member.members)
    principal = getattr(request.state, "user", None)
    if not isinstance(principal, dict):
        store.reject(401, "请登录公司账号。")
    user = principal.get("user_no")
    if (os.getenv("AUTH_MODE", "iam_direct").lower() != "iam_direct"
            or principal.get("auth_provider") != "iam_direct"
            or getattr(request.state, "trusted_actor", None) is not None
            or not isinstance(user, str) or not identity._EMPLOYEE.fullmatch(user)
            or not principal.get("account_no")
            or os.getenv("IAM_IDENTITY_MODE") == "sso_tokenkey" and user != principal["account_no"]):
        store.reject(403, "当前账号不可用。")
    parent = identity.ROSTER.parent
    store.check_file(parent, 0o700)
    manager = store.read_doc(parent / "ce.json", 4096)["manager"]
    if not identity._EMPLOYEE.fullmatch(manager):
        raise ValueError
    return Actor(user, ce=True, manager=user == manager)


def download(state, person, key):
    row = store.find(state["files"], key)
    if not store.allowed(row, person):
        store.miss()
    path = store.object_path(row["object"])
    return row, store.open_verified(path, row)


def process(request, ce, action, key, index, payload):
    try:
        person = actor(request, ce)
        if action == "download":
            # Verify immutable bytes outside the shared database lock, then
            # recheck membership and the current revision before serving.
            row, fp = download(store.load(), person, key)
            try:
                with store.locked():
                    current = actor(request, ce)
                    latest = store.find(store.load()["files"], key)
                    if current.user != person.user or not store.allowed(latest, current):
                        store.miss()
                    if latest != row:
                        store.conflict()
                return row, fp
            except BaseException:
                fp.close()
                raise
        checksum = None
        if action == "finish":
            ticket = store.pending(store.load(), person, key)
            checksum = store.digest(ticket)
        with store.locked():
            if action == "finish":
                person = actor(request, ce)
            state = store.load()
            if action == "catalog":
                return store.catalog(state, person)
            if action == "upload":
                return store.start(state, person, payload)
            if action == "chunk":
                return store.chunk(store.pending(state, person, key), index, payload)
            if action == "finish":
                return store.finish(state, person, key, checksum)
            if action == "cancel":
                state["uploads"].remove(store.pending(state, person, key))
                store.save(state)
                store.discard(key)
                return {"cancelled": True}
            if not ce and action in ("folder", "file"):
                result = (store.folder(state, person.user, payload) if action == "folder"
                          else store.publish(state, person, payload))
                store.save(state)
                return result
            store.miss()
    except HTTPException:
        raise
    except Exception:
        # Never include the object path, roster, filenames or database text.
        store.reject(503, "资料暂不可用，请稍后刷新或联系管理员。")


async def read_body(request, binary):
    if request.headers.getlist("x-maimi-materials") != ["1"]:
        store.reject(403, "请通过麦米页面操作。")
    limit = store.CHUNK if binary else 16384
    data = bytearray()
    async for part in request.stream():
        if len(data) + len(part) > limit:
            store.reject(413, "本次提交过大。")
        data.extend(part)
    if binary:
        return data
    try:
        obj = json.loads(data.decode("utf-8") or "{}")
    except (ValueError, RecursionError):
        store.reject()
    if not isinstance(obj, dict):
        store.reject()
    return obj


def stream(fp):
    try:
        yield from iter(lambda: fp.read(store.CHUNK), b"")
    finally:
        fp.close()


def register(space):
    prefix = "/maimi/ai/" + space + "/api/"
    ce = space == "ce"

    @router.get(prefix + "catalog", name=space+"_catalog")
    def catalog(request: Request):
        data = process(request, ce, "catalog", None, None, None)
        return JSONResponse(data, headers=store.SAFE)

    @router.get(prefix + "download/{key}", name=space+"_download")
    def original(request: Request, key: str):
        row, fp = process(request, ce, "download", key, None, None)
        headers = {**store.SAFE, "Content-Length": str(row["size"]),
                   "Content-Disposition": "attachment; filename*=UTF-8''" + quote(row["name"], safe=""),
                   "Content-Security-Policy": "default-src 'none'; sandbox", "Referrer-Policy": "no-referrer"}
        return StreamingResponse(stream(fp), media_type="application/octet-stream",
                                 headers=headers, background=BackgroundTask(fp.close))

    async def write(request, action, key=None, index=None):
        payload = await read_body(request, action == "chunk")
        result = await run_in_threadpool(process, request, ce, action, key, index, payload)
        return JSONResponse(result, headers=store.SAFE)

    @router.post(prefix + "chunk/{key}/{index}", name=space+"_chunk")
    async def send_chunk(request: Request, key: str, index: int):
        return await write(request, "chunk", key, index)

    @router.post(prefix + "finish/{key}", name=space+"_finish")
    async def finish(request: Request, key: str):
        return await write(request, "finish", key)

    @router.post(prefix + "cancel/{key}", name=space+"_cancel")
    async def cancel(request: Request, key: str):
        return await write(request, "cancel", key)

    @router.post(prefix + "upload", name=space+"_upload")
    async def upload(request: Request):
        return await write(request, "upload")

    if not ce:
        @router.post(prefix + "folder", name="materials_folder")
        async def folder(request: Request):
            return await write(request, "folder")

        @router.post(prefix + "file", name="materials_file")
        async def edit(request: Request):
            return await write(request, "file")


register("materials")
# The CE board owns its API. The former intake is no longer registered.

