"""Private CE corrections. Submissions never publish to the worksheet or attachment catalog."""
from threading import BoundedSemaphore
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from . import ce_store, materials, materials_store as store


router = APIRouter(prefix="/maimi/ai/ce/api/intake", include_in_schema=False)
_CHECK = BoundedSemaphore(1)
_FIELDS = ("total", "protected", "pdf", "xlsx", "unknown", "incomplete", "unchecked")
_STATUS = ("protected", "recognized", "mixed", "incomplete", "limited", "unknown")


def actor(request, expected=None):
    person = materials.actor(request, True)
    me, _ = ce_store.permissions(person)
    ce_store.allow(me["read"] and (me["manager"] or me["admin"])
                   and (expected is None or person == expected))
    return person


def permitted(row, person):
    return row.get("intake") is True and store.allowed(row, person)


def original(state, person, key):
    row = store.find(state["files"], key)
    if not permitted(row, person):
        store.miss()
    return row


def pending(state, person, key):
    item = store.pending(state, person, key)
    if item.get("intake") is not True:
        store.miss()
    return item


def catalog(state, person):
    uploads = [store.describe(t) for t in state["uploads"]
               if t.get("intake") and t["owner"] == person.user and t["ce"]]
    files = [dict(id=f["id"], name=f["name"], size=f["size"], updated=f["updated"], kind=f["kind"],
                  mine=f["owner"] == person.user, sha256=f["sha256"], check=f.get("check"))
             for f in reversed(state["files"]) if permitted(f, person)]
    return dict(files=files, pending=uploads)


def previous(state, person, key):
    return next((entry for entry in state["files"] if entry.get("intake")
                 and entry["object"] == key and entry["owner"] == person.user), None)


def inspect(path, kind):
    from .ce_intake_check import inspect_file
    return inspect_file(path, kind)


def check_original(request, person, key):
    # Originals are immutable. Do not keep the global metadata lock or a
    # database connection open while checking a potentially large ZIP.
    entry = original(store.load(), person, key)
    path = store.object_path(entry["object"])
    if store.check_file(path, 0o400).st_size != entry["size"]:
        raise ValueError
    if not _CHECK.acquire(blocking=False):
        store.reject(429, "另一份资料正在检查，请稍后重试。")
    try:
        result = inspect(path, entry["kind"])
    finally:
        _CHECK.release()
    if (result.get("status") not in _STATUS or not isinstance(result.get("message"), str)
            or not 0 < len(result["message"]) <= 2048):
        raise ValueError
    summary = {k: result[k] for k in ("status", "message")}
    for key_name in _FIELDS:
        if key_name in result:
            if type(result[key_name]) is not int or result[key_name] < 0:
                raise ValueError
            summary[key_name] = result[key_name]
    with store.locked():
        actor(request, person)
        state = store.load()
        current = original(state, person, key)
        if (current["object"], current["sha256"]) != (entry["object"], entry["sha256"]):
            store.conflict()
        current["check"] = summary
        store.save(state)
    return summary


def transfer(request, person, action, payload, key, index):
    if action == "check":
        return check_original(request, person, key)
    if action == "finish":
        # An identical finish can be replayed after losing the HTTP response.
        snapshot = store.load()
        old = previous(snapshot, person, key)
        if not old:
            checksum = store.digest(pending(snapshot, person, key))
    with store.locked():
        actor(request, person)
        state = store.load()
        if action == "upload":
            ce_store.require(set(payload) == {"kind", "name", "size", "signature"})
            return store.start(state, person, payload, intake=True)
        if action == "finish":
            existing = previous(state, person, key)
            if existing:
                return {"id": existing["id"], "sha256": existing["sha256"]}
            if old:
                store.conflict()
            pending(state, person, key)
            return store.finish(state, person, key, checksum)
        ticket = pending(state, person, key)
        if action == "chunk":
            return store.chunk(ticket, index, payload)
        if action == "cancel":
            state["uploads"].remove(ticket)
            store.save(state)
            store.discard(key)
            return {"cancelled": True}
        store.miss()


def serve(request, action, payload=None, key=None, index=None):
    try:
        person = actor(request)
        ce_store.require(not request.query_params)
        if action == "catalog":
            with store.locked():
                actor(request, person)
                data = catalog(store.load(), person)
        elif action == "download":
            state = store.load()
            original(state, person, key)
            row, fp = materials.download(state, person, key)
            try:
                actor(request, person)
                headers = {**store.SAFE, "Content-Length": str(row["size"]),
                           "Content-Disposition": "attachment; filename*=UTF-8''" + quote(row["name"], safe=""),
                           "Content-Security-Policy": "default-src 'none'; sandbox", "Referrer-Policy": "no-referrer"}
                return StreamingResponse(materials.stream(fp), media_type="application/octet-stream",
                                         headers=headers, background=BackgroundTask(fp.close))
            except BaseException:
                fp.close()
                raise
        else:
            data = transfer(request, person, action, payload, key, index)
        return JSONResponse(data, headers=store.SAFE)
    except HTTPException:
        raise
    except Exception:
        store.reject(503, "补交资料暂不可用，请刷新目录后重试。")


@router.get("/catalog")
def list_intake(request: Request):
    return serve(request, "catalog")


@router.get("/download/{key}")
def download(request: Request, key: str):
    return serve(request, "download", key=key)


async def write(request, action, key=None, index=None):
    payload = await materials.read_body(request, action == "chunk")
    if action in ("finish", "cancel", "check"):
        ce_store.require(not payload)
    return await run_in_threadpool(serve, request, action, payload, key, index)


@router.post("/upload")
async def start(request: Request):
    return await write(request, "upload")


@router.post("/chunk/{key}/{index}")
async def chunk(request: Request, key: str, index: int):
    return await write(request, "chunk", key, index)


@router.post("/finish/{key}")
async def finish(request: Request, key: str):
    return await write(request, "finish", key)


@router.post("/cancel/{key}")
async def cancel(request: Request, key: str):
    return await write(request, "cancel", key)


@router.post("/check/{key}")
async def check(request: Request, key: str):
    return await write(request, "check", key)
