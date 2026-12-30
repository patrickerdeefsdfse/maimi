"""IAM-only heatsink profile library API.

The page shell never carries profile records, drawings or allowlist grants.
Every read and mutation validates company IAM identity and per-user allowlist.
"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from . import heatsink_store as store, materials, materials_identity as identity, materials_store as library
from .portal_assets import accepts_gzip


router = APIRouter(prefix="/maimi/ai/heatsink/api", include_in_schema=False)
MAX_PROFILE_BODY = 10 * library.MIB
MAX_IMPORT_BODY = 24 * library.MIB
_SAFE_DL_NAME = re.compile(r"[^0-9A-Za-z\u4e00-\u9fa5._\-]+")


def _unavailable():
    library.reject(503, "散热器型材库暂不可用，请稍后刷新或联系管理员。")


def _employee(request: Request) -> str:
    principal = getattr(request.state, "user", None)
    if not isinstance(principal, dict):
        library.reject(401, "请登录公司账号。")
    user = principal.get("user_no")
    if (os.getenv("AUTH_MODE", "iam_direct").lower() != "iam_direct"
            or principal.get("auth_provider") != "iam_direct"
            or getattr(request.state, "trusted_actor", None) is not None
            or not isinstance(user, str) or not identity._EMPLOYEE.fullmatch(user)
            or not principal.get("account_no")
            or (os.getenv("IAM_IDENTITY_MODE") == "sso_tokenkey" and user != principal["account_no"])):
        library.reject(403, "当前账号不可用。")
    return user


def _check_read(request: Request):
    user = _employee(request)
    me, acl, admins = store.permissions(user)
    if not me["read"]:
        library.reject(403, "当前账号暂无散热器型材库访问权限，请联系管理员开通。")
    return me, acl, admins


def _read(request: Request, action: str, asset_id: str | None = None):
    try:
        me, acl, admins = _check_read(request)
        if action == "library":
            store.require(not request.query_params)
            snap = store.snapshot()
            compressed = accepts_gzip(request.headers.get("accept-encoding", ""))
            payload = snap.render_library(me, compressed)
            # Recheck permissions after rendering to avoid stale-grant races.
            current, _, _ = store.permissions(_employee(request))
            if current != me:
                library.reject(409, "查看权限已更新，请刷新页面。")
            headers = {
                **library.SAFE,
                "Vary": "Cookie, Accept-Encoding",
                "Content-Length": str(len(payload)),
            }
            if compressed:
                headers["Content-Encoding"] = "gzip"
            return Response(payload, media_type="application/json; charset=utf-8", headers=headers)

        if action == "access":
            store.require(not request.query_params)
            data = store.list_access(me, acl, admins)
            current, _, _ = store.permissions(_employee(request))
            if current != me:
                library.reject(409, "管理权限已更新，请刷新页面。")
            return JSONResponse(data, headers=library.SAFE)

        if action == "asset":
            params = request.query_params
            store.require(set(params) <= {"download", "name"})
            entry, fp = store.open_asset(asset_id or "")
            try:
                etag = '"' + entry["sha256"] + '"'
                is_download = params.get("download") == "1"
                mime = entry["mime"]
                csp = ("default-src 'none'; style-src 'unsafe-inline'; sandbox"
                       if mime == "image/svg+xml" else "default-src 'none'; sandbox")
                headers = {
                    "Cache-Control": "private, no-cache",
                    "Vary": "Cookie",
                    "ETag": etag,
                    "X-Content-Type-Options": "nosniff",
                    "Referrer-Policy": "no-referrer",
                    "Content-Security-Policy": csp,
                }
                if not is_download:
                    validators = {
                        v.strip().removeprefix("W/")
                        for v in request.headers.get("if-none-match", "").split(",")
                    }
                    if "*" in validators or etag in validators:
                        fp.close()
                        return Response(status_code=304, headers=headers)
                else:
                    raw_name = (params.get("name") or entry["name"]).rsplit("/", 1)[-1]
                    safe_name = _SAFE_DL_NAME.sub("_", raw_name).strip("._")[:120] or "profile"
                    ext = store.ALLOWED_IMAGE_MIMES.get(mime, ".bin")
                    if not safe_name.lower().endswith(ext):
                        safe_name += ext
                    headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(safe_name, safe="")
                    headers["Cache-Control"] = "private, no-store"
                headers["Content-Length"] = str(entry["size"])
                return StreamingResponse(
                    materials.stream(fp),
                    media_type=mime,
                    headers=headers,
                    background=BackgroundTask(fp.close),
                )
            except BaseException:
                fp.close()
                raise

        library.miss()
    except HTTPException:
        raise
    except Exception:
        _unavailable()


@router.get("/library")
def get_library(request: Request):
    return _read(request, "library")


@router.get("/access")
def get_access(request: Request):
    return _read(request, "access")


@router.get("/asset/{asset_id}")
def get_asset(request: Request, asset_id: str):
    return _read(request, "asset", asset_id)


def _mutate(request: Request, action: str, payload: dict) -> dict:
    try:
        user = _employee(request)
        with store.locked():
            current_user = _employee(request)
            store.allow(current_user == user)
            me, acl, admins = store.permissions(current_user)
            if not me["read"]:
                library.reject(403, "当前账号暂无散热器型材库访问权限。")
            if action == "access":
                return store.mutate_access(me, acl, admins, payload)
            if action == "profile":
                return store.upsert_profile(me, payload)
            if action == "import":
                return store.import_batch(me, payload)
            library.miss()
    except HTTPException:
        raise
    except Exception:
        _unavailable()


async def _write(request: Request, action: str, limit: int):
    if request.headers.getlist("x-maimi-heatsink") != ["1"]:
        library.reject(403, "请通过麦米散热器型材库页面操作。")
    store.require(not request.query_params)
    body = bytearray()
    async for part in request.stream():
        if len(body) + len(part) > limit:
            library.reject(413, "提交内容过大，请分批操作。")
        body.extend(part)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        library.reject(400, "请核对提交的 JSON 内容。")
    store.require(isinstance(payload, dict))
    result = await run_in_threadpool(_mutate, request, action, payload)
    return JSONResponse(result, headers=library.SAFE)


@router.post("/access")
async def post_access(request: Request):
    return await _write(request, "access", 512 * 1024)


@router.post("/profile")
async def post_profile(request: Request):
    return await _write(request, "profile", MAX_PROFILE_BODY)


@router.post("/import")
async def post_import(request: Request):
    return await _write(request, "import", MAX_IMPORT_BODY)
