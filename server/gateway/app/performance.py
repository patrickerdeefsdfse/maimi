"""IAM-only HR performance board. The workbook policy is separate from replaceable data."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
import logging
import os
from pathlib import Path
import time
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from . import ai_hr, hr_refresh as api, iam_oauth, performance_publish as pub

router = APIRouter(include_in_schema=False)
PREFIX = "/maimi/ai/hr/performance/"
ADMIN = PREFIX + "manage/"
CHUNK = 512 * 1024
LOGGER = logging.getLogger(__name__)


def actor(req):
    return _identity(req, getattr(req.state, "user", None))


async def _live_actor(request):
    try:
        return _identity(request, await iam_oauth.authenticate_request(request))
    except iam_oauth.IAMFailure as exc:
        api.reject(exc.status if exc.status in (401, 403) else 503, "请重新核对登录状态。")
    except HTTPException:
        raise
    except Exception:
        api.reject(503, "请重新核对登录状态。")


def _identity(req, user):
    if not isinstance(user, dict):
        api.reject(401, "请先登录公司账号。")
    key = user.get("user_no")
    if (os.getenv("AUTH_MODE", "iam_direct") != "iam_direct" or os.getenv("IAM_IDENTITY_MODE") != "sso_tokenkey"
            or getattr(req.state, "trusted_actor", None) is not None or req.headers.get("authorization")
            or req.url.query or user.get("auth_provider") != "iam_direct" or not isinstance(key, str)
            or not pub.EMPLOYEE.fullmatch(key) or user.get("account_no") != key):
        api.reject(403, "请用本人公司账号登录。")
    return key


def admin(req, post=False):
    key = actor(req)
    if post:
        origin = os.getenv("IAM_PUBLIC_ORIGIN", "").rstrip("/")
        if (not origin or req.headers.getlist("origin") != [origin] or req.headers.getlist("x-maimi-hr") != ["1"]
                or req.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
            api.reject(403)
    if pub.config()["grants"].get(key, {}).get("admin") is not True:
        api.reject(403, "仅绩效看板管理员可以更新。")
    return key


@router.api_route(PREFIX, methods=["GET", "HEAD"])
async def board(request: Request):
    try:
        key = actor(request)
        cfg = await run_in_threadpool(pub.config)
        if key not in cfg["grants"]:
            return ai_hr._message(403, "当前账号暂无绩效看板权限", "请联系绩效看板管理员核对工号和可查看部门。")
        compressed = ai_hr.accepts_gzip(request.headers.get("accept-encoding", ""))
        nonce, data, length, current = await run_in_threadpool(
            pub.load_report, key, cfg, compressed, request.method == "HEAD")
        headers = dict(ai_hr.HEADERS)
        csp = headers["Content-Security-Policy"].replace("script-src 'unsafe-inline'", "script-src 'nonce-" + nonce + "'")
        pub.require("'nonce-" + nonce + "'" in csp)
        headers["Content-Security-Policy"] = csp
        if compressed:
            headers["Content-Encoding"] = "gzip"
        headers["Content-Length"] = str(length)
        # Reading or inflating a large report can overlap logout, revocation,
        # department reassignment or cutover. Re-resolve the actual IAM cookie.
        if (await _live_actor(request) != key or actor(request) != key
                or not await run_in_threadpool(pub.still_current, cfg, current)):
            return ai_hr._message(403, "登录、权限或报表版本已变化", "请刷新页面后重试。")
        return Response(data, media_type="text/html", headers=headers)
    except HTTPException:
        raise
    except Exception:
        return ai_hr._message(503, "绩效看板暂时无法打开", "请稍后重试或联系绩效看板管理员。")


@contextmanager
def lock():
    from .db_pool import transaction
    with transaction() as con:
        con.execute("SELECT pg_advisory_xact_lock(165202612, 3119201)")
        yield


def _state():
    try:
        return pub.meta(pub.ROOT / "job.json")
    except FileNotFoundError:
        return {"phase": "idle"}


def _busy(job):
    return (job["phase"] in ("upload", "building") and time.time() - job["time"] < 900)


def _save(job, **changes):
    job.update(changes, time=time.time())
    pub.write(pub.ROOT / "job.json", job)


def _parts(job):
    pub.require(pub.ID.fullmatch(job["id"]) and 0 < job["size"] <= pub.LIMIT)
    return [pub.ROOT / (job["id"] + ".part" + str(i)) for i in range((job["size"] + CHUNK - 1) // CHUNK)]


def _clear(job):
    if "id" in job:
        for f in _parts(job):
            f.unlink(missing_ok=True)


def _verify_candidate(job, current, folder):
    """Check the immutable snapshot and live policy under the publication lock."""
    pub.require(current["revision"] == job["id"] and pub.ID.fullmatch(job["id"]))
    raw = pub.read(folder / "index.json")
    pub.require(sha256(raw).hexdigest() == current["index"])
    index = json.loads(raw, object_pairs_hook=pub.pairs)
    pub.require(index["revision"] == job["id"] and index["source"] == job["digest"])
    policy = pub.config()
    grants = policy["grants"]
    pub.require(grants[job["user"]]["admin"] is True)
    pub.require(index["policy"] == sha256(pub.dump(policy).encode()).hexdigest())
    pub.require(set(index["mappings"]) == set(grants))
    checked, by_scope = {}, {}
    for employee, pin in index["mappings"].items():
        grant = grants[employee]
        scope = grant["admin"], tuple(sorted(grant["paths"]))
        digest = pin["sha256"]
        pub.require(by_scope.setdefault(scope, digest) == digest)
        if digest not in checked:
            pub.payload(folder, pin, compressed=True, verify=True)
            checked[digest] = (scope, pub.dump(pin))
        else:
            pub.require(checked[digest] == (scope, pub.dump(pin)))
    pub.require(pub.config() == policy)


def _source(job):
    upload = BytesIO()
    for part in _parts(job):
        upload.write(pub.read(part, CHUNK))
    raw = upload.getvalue()
    pub.require(len(raw) == job["size"] and sha256(raw).hexdigest() == job["digest"])
    return raw


def _publish(job):
    def own():
        state = _state()
        pub.require(state["id"] == job["id"] and state["phase"] == "building")
        return state

    def pulse(n, total):
        if n % 5 == 0:
            with lock():
                _save(own(), count=n, total=total)

    try:
        with pub.staging() as folder:
            current = pub.generate(_source(job), job["id"], pulse, folder)
            with lock():
                state = own()
                pointer = pub.ROOT / "current.json"
                before = pub.meta(pointer)
                pub.require(before["revision"] == job["before"])
                _verify_candidate(job, current, folder)
                pub.write(folder / "previous.json", before)
                pub.write(folder / "publisher.json", dict(user=job["user"], at=int(time.time())))
                pub.require(pub.meta(pointer) == before)
                owner = folder.lstat()
                installed = pub.install(folder, job["id"])
                try:
                    pub.write(pointer, current)
                except Exception:
                    # An NFS error may occur after the pointer changed. Only
                    # reclaim our own unreferenced staging tree on a proven miss.
                    if (pub.meta(pointer) == before and before["revision"] != job["id"]
                            and os.path.samestat(owner, installed.lstat()) and not os.path.lexists(folder)):
                        installed.rename(folder)
                    raise
                _save(state, phase="published")
    except Exception as exc:
        LOGGER.warning("performance build stopped: %s", type(exc).__name__)
        with lock():
            state = _state()
            if state.get("id") == job["id"]:
                active = pub.meta(pub.ROOT / "current.json")["revision"] == job["id"]
                _save(state, phase="published" if active else "failed")
    finally:
        _clear(job)


def _action(req, task, body, background):
    user = admin(req, True)
    with lock():
        job = _state()
        revision = pub.meta(pub.ROOT / "current.json")["revision"]
        if task == "start":
            data = api._object(body)
            if _busy(job) or data.get("revision") != revision:
                api.reject(409, "版本已变化或有人正在更新，请刷新查看。")
            size = data.get("size")
            pub.require(type(size) is int and 0 < size <= pub.LIMIT and pub.HEX.fullmatch(data["sha256"]))
            _clear(job)
            job = dict(id=uuid4().hex, user=user, before=revision, size=size, digest=data["sha256"], next=0)
            _save(job, phase="upload")
            return {"id": job["id"]}
        if (req.headers.getlist("x-hr-upload") != [job.get("id")] or job.get("user") != user
                or not _busy(job) or job["phase"] != "upload"):
            api.reject(409, "上传已失效，请刷新后重新选择。")
        parts = _parts(job)
        index = job["next"]
        if task == "part":
            pub.require(index < len(parts) and req.headers.getlist("x-hr-index") == [str(index)])
            pub.require(len(body) == min(CHUNK, job["size"] - index * CHUNK))
            pub.write(parts[index], body)
            _save(job, next=index + 1)
            return {"next": index + 1}
        if task == "cancel":
            _save(job, phase="cancelled")
            _clear(job)
            return {"ok": True}
        pub.require(task == "publish" and index == len(parts))
        _save(job, phase="building")
        background.add_task(_publish, job)
        return {"ok": True}


@router.get(ADMIN)
def manage(request: Request):
    admin(request)
    page = Path(__file__).parent / "portal_theme" / "performance_update.html"
    return api.html_response(page.read_bytes())


@router.get(ADMIN + "status")
def status(request: Request):
    admin(request)
    job = _state()
    phase = job["phase"]
    if phase in ("upload", "building") and not _busy(job):
        phase = "expired"
    try:
        revision = pub.meta(pub.ROOT / "current.json")["revision"]
    except FileNotFoundError:
        revision = ""
    return JSONResponse(dict(phase=phase, revision=revision,
                             count=job.get("count", 0), total=job.get("total", 0)), headers=api.SAFE)


@router.post(ADMIN + "{task}")
async def update(request: Request, task: str, background: BackgroundTasks):
    if task not in ("start", "part", "publish", "cancel"):
        api.reject(404)
    user = await run_in_threadpool(admin, request, True)
    if (request.headers.get("content-type") != "application/octet-stream" or
            request.headers.get("content-encoding", "identity") != "identity"):
        api.reject(415)
    body = bytearray()
    async for block in request.stream():
        if len(body) + len(block) > (CHUNK if task == "part" else 1024):
            api.reject(413)
        body.extend(block)
    # Uploads can outlive a browser session. Recheck before queuing any write.
    if await _live_actor(request) != user or actor(request) != user:
        api.reject(403, "登录账号已变化，请刷新重试。")
    try:
        result = await run_in_threadpool(_action, request, task, body, background)
    except (ValueError, TypeError, KeyError):
        api.reject()
    return JSONResponse(result, headers=api.SAFE, background=background)
