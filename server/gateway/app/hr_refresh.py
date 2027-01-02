"""Administrator-only HR intake. The publisher owns validation, rendering and activation.

The gateway receives the raw data object, never a report URL or a new access list.
A single immutable ready.json is the handoff to the separate publisher.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import time
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from . import iam_oauth

router = APIRouter(include_in_schema=False)
PREFIX = "/maimi/ai/hr/update/"
ROOT = Path("/mnt/maimi-objects/.hr-updates-v1")
LIMIT = 32 * 1024**2
CHUNK = 524288
TTL = 3600
SAFE = {
    "Cache-Control": "private, no-store, max-age=0",
    "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY", "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin", "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Content-Security-Policy": "default-src 'none'; connect-src 'self'; img-src data:; form-action 'none'; "
                               "frame-ancestors 'none'; base-uri 'none'; object-src 'none'",
}


class _NonceTagFinder(HTMLParser):
    def __init__(self, text: str):
        super().__init__(convert_charrefs=False)
        self._offsets = [0]
        for idx, ch in enumerate(text):
            if ch == "\n":
                self._offsets.append(idx + 1)
        self.insert_positions: list[int] = []

    def handle_starttag(self, tag: str, attrs):
        if tag.lower() not in ("script", "style"):
            return
        if any(k.lower() == "nonce" for k, _ in attrs):
            return
        line, col = self.getpos()
        pos = self._offsets[line - 1] + col
        self.insert_positions.append(pos + 1 + len(tag))


def html_response(raw: bytes) -> Response:
    nonce = secrets.token_urlsafe(24)
    html = raw.decode("utf-8")
    finder = _NonceTagFinder(html)
    finder.feed(html)
    finder.close()
    if finder.insert_positions:
        tag_attr = f' nonce="{nonce}"'
        parts: list[str] = []
        last = 0
        for pos in finder.insert_positions:
            parts.append(html[last:pos])
            parts.append(tag_attr)
            last = pos
        parts.append(html[last:])
        html = "".join(parts)
    headers = {
        **SAFE,
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
            "connect-src 'self'; img-src data:; form-action 'none'; "
            "frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
        ),
    }
    return Response(html.encode("utf-8"), media_type="text/html; charset=utf-8", headers=headers)
STATES = {"idle", "queued", "processing", "published", "unchanged", "failed"}
BUSY = "上一份数据正在更新，请完成后再上传。"
GONE = "上传已失效，请重新选择文件。"
INVALID = "数据格式不符合要求，请检查文件后重新上传。"


def reject(status=400, message=INVALID):
    raise HTTPException(status, message, headers=SAFE)


@contextmanager
def locked():
    # Both gateway replicas share this short transaction lock. No schema change.
    from .db_pool import transaction
    with transaction() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(165202612, 2517001)")
        yield


def _mode(info, allowed):
    if os.name == "posix" and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) not in allowed):
        raise ValueError


def _root():
    if not stat.S_ISDIR(ROOT.lstat().st_mode) or ROOT.resolve(strict=True) != ROOT:
        raise ValueError
    _mode(ROOT.stat(), {0o700})


def _file(fp, limit, modes):
    s = os.fstat(fp.fileno())
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_size > limit:
        raise ValueError
    _mode(s, modes)
    return s.st_size


def _read(name, limit, modes=(0o400, 0o600)):
    path = ROOT / name
    if path.resolve(strict=True) != path:
        raise ValueError
    # NFS close-to-open consistency. Check permissions on the opened descriptor.
    with path.open("rb") as f:
        size = _file(f, limit, modes)
        raw = f.read(limit + 1)
        if len(raw) != size or (not raw and name != ".upload.bin"):
            raise ValueError
        return raw


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError
    return value


def _number(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError
    return number


def _object(raw):
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                       parse_constant=_number, parse_float=_number)
    if not isinstance(value, dict):
        raise ValueError
    return value


def _write(name, raw, exclusive=False):
    path = ROOT / name
    tmp = ROOT / (".incoming-" + uuid4().hex)
    try:
        with tmp.open("xb") as f:
            os.chmod(tmp, 0o600)
            f.write(raw)
            f.flush()
            if exclusive and os.name == "posix":
                os.fchmod(f.fileno(), 0o400)
            os.fsync(f.fileno())
        if exclusive:
            # Never replace another pending job, even if it appeared mid-upload.
            try:
                os.link(tmp, path)
            except FileExistsError:
                reject(409, BUSY)
        else:
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _admin(request, actor):
    if not actor:
        reject(401, "请先登录公司账号。")
    user = actor.get("user_no") if isinstance(actor, dict) else None
    if (os.getenv("AUTH_MODE", "iam_direct").lower() != "iam_direct"
            or os.getenv("IAM_IDENTITY_MODE") != "sso_tokenkey"
            or getattr(request.state, "trusted_actor", None) is not None
            or not request.cookies.get(iam_oauth.SESSION_COOKIE)
            or not isinstance(user, str) or not re.fullmatch("M[0-9]{8}", user)
            or actor.get("auth_provider") != "iam_direct" or actor.get("account_no") != user):
        reject(403, "仅指定的人力管理员可以更新。")
    _root()
    if _object(_read("admin.json", 4096, (0o400,))) != {"admin": user}:
        reject(403, "仅指定的人力管理员可以更新。")
    return user


async def show_link(request):
    # The public department index bypasses the normal middleware. Never rely on
    # a cookie's presence, or fail the ordinary directory if IAM is unavailable.
    actor = getattr(request.state, "hr_portal_actor", None)
    try:
        return bool(await run_in_threadpool(_admin, request, actor))
    except Exception:
        return False


def _now():
    return datetime.now(timezone.utc).isoformat()


def _status():
    try:
        state = _object(_read("status.json", 16384))
    except FileNotFoundError:
        state = dict(status="idle", progress=0, message="可以提交新数据。", updated=_now())
    if (state.get("status") not in STATES or type(state.get("progress")) is not int
            or not 0 <= state["progress"] <= 100
            or not isinstance(state.get("message"), str) or len(state["message"]) > 512
            or not isinstance(state.get("updated"), str)):
        raise ValueError
    datetime.fromisoformat(state["updated"].replace("Z", "+00:00"))
    if state["status"] != "processing":
        try:
            info = (ROOT / "ready.json").lstat()
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(info.st_mode):
                raise ValueError
            return dict(status="queued", progress=0, message="数据已提交，等待校验。",
                        updated=datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat())
    return {key: state[key] for key in ("status", "progress", "message", "updated")}


def _available():
    if _status()["status"] in ("queued", "processing"):
        reject(409, BUSY)


def _ticket():
    try:
        return _object(_read(".upload.json", 4096, (0o600,)))
    except FileNotFoundError:
        return {}


def _save(ticket):
    _write(".upload.json", json.dumps(ticket, separators=(",", ":")).encode())


def _start(user, data):
    try:
        obj = _object(data)
    except (ValueError, RecursionError, OverflowError):
        reject()
    if (set(obj) != {"size", "sha256"} or type(obj["size"]) is not int or obj["size"] < 1
            or not isinstance(obj["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", obj["sha256"])):
        reject()
    if obj["size"] > LIMIT:
        reject(413, "文件不能超过 32 MiB。")
    _available()
    current = _ticket()
    if (current.get("state") == "open" and current["owner"] == user and current["expires"] > time.time()
            and all(current[k] == obj[k] for k in obj)):
        return {"id": current["id"], "chunk": CHUNK}
    # Invalidate the old ticket before replacing its staging area.
    if current:
        _save(dict(current, state="expired"))
    ticket = dict(obj, id=uuid4().hex, owner=user, state="open", expires=int(time.time()) + TTL)
    _write(".upload.bin", b"")
    _save(ticket)
    return {"id": ticket["id"], "chunk": CHUNK}


def _chunk(ticket, index, data):
    if not re.fullmatch("0|[1-9][0-9]?", index):
        reject()
    offset = int(index) * CHUNK
    if offset >= ticket["size"] or len(data) != min(CHUNK, ticket["size"] - offset):
        reject()
    path = ROOT / ".upload.bin"
    if path.resolve(strict=True) != path:
        raise ValueError
    with path.open("r+b") as f:
        position = _file(f, ticket["size"], (0o600,))
        f.seek(offset)
        # A short write may survive an interrupted request. Only append the
        # missing suffix after verifying every byte already present.
        existing = min(position - offset, len(data))
        if existing < 0 or f.read(existing) != data[:existing]:
            reject(409, "分片顺序或内容不一致，请重新上传。")
        if existing < len(data):
            if f.write(data[existing:]) != len(data) - existing:
                raise ValueError
            f.flush()
            os.fsync(f.fileno())
    return {"ok": True}


def _finish(ticket):
    _available()
    raw = _read(".upload.bin", ticket["size"], (0o600,))
    if len(raw) != ticket["size"]:
        reject(409, "文件尚未上传完成。")
    if sha256(raw).hexdigest() != ticket["sha256"]:
        _save(dict(ticket, state="expired"))
        reject(422, "文件校验失败，请重新上传。")
    try:
        value = _object(raw)
        if ({"meta", "dims", "rows", "movementDims", "movements"} != value.keys()
                or not isinstance(value["meta"], dict)
                or {"months", "latestMonth", "baselineMonth"} != value["meta"].keys()
                or not isinstance(value["dims"], dict) or not isinstance(value["movementDims"], dict)
                or not isinstance(value["rows"], list) or not value["rows"]
                or not isinstance(value["movements"], list) or not value["movements"]):
            raise ValueError
    except (ValueError, RecursionError, OverflowError):
        _save(dict(ticket, state="expired"))
        reject(422)
    # Seal before publication. If interrupted after handoff, this ID cannot
    # enqueue another copy after the worker has already moved the accepted job.
    _save(dict(ticket, state="sealed"))
    _available()
    _write("ready.json", raw, exclusive=True)
    _save(dict(ticket, state="submitted"))
    (ROOT / ".upload.bin").unlink(missing_ok=True)
    return {"status": "queued"}


def _handle(request, action, key="", index="", data=b""):
    try:
        actor = getattr(request.state, "user", None)
        user = _admin(request, actor)
        if action == "page":
            return html_response(_read("admin.html", 2*1024**2))
        if request.headers.getlist("x-maimi-hr") != ["1"] or request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
            reject(403, "请从人力数据更新页面操作。")
        if action == "current":
            return Response(_read("current.json", LIMIT), media_type="application/json", headers=SAFE)
        if action == "status":
            return JSONResponse(_status(), headers=SAFE)
        origin = os.getenv("IAM_PUBLIC_ORIGIN", "").strip().rstrip("/")
        if not origin or request.headers.getlist("origin") != [origin]:
            reject(403, "请从人力数据更新页面操作。")
        if action == "authorize":
            return
        with locked():
            _admin(request, actor)
            if action == "start":
                result = _start(user, data)
            else:
                ticket = _ticket()
                if (not re.fullmatch("[0-9a-f]{32}", key) or ticket.get("id") != key
                        or ticket.get("owner") != user or ticket["expires"] <= time.time()):
                    reject(409, GONE)
                if action == "finish" and ticket.get("state") == "submitted":
                    return JSONResponse({"status": "queued"}, headers=SAFE)
                if ticket.get("state") != "open":
                    reject(409, GONE)
                result = _chunk(ticket, index, data) if action == "chunk" else _finish(ticket)
        return JSONResponse(result, headers=SAFE)
    except HTTPException:
        raise
    except Exception:
        reject(503, "更新服务暂不可用，请稍后重试。")


@router.get(PREFIX)
def page(request: Request):
    return _handle(request, "page")


@router.get(PREFIX + "current")
def current(request: Request):
    return _handle(request, "current")


@router.get(PREFIX + "status")
def status(request: Request):
    return _handle(request, "status")


async def _post(request, action, key="", index=""):
    await run_in_threadpool(_handle, request, "authorize")
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if request.headers.get("content-encoding", "identity") != "identity":
        reject(415)
    if ((action == "chunk" and content_type != "application/octet-stream")
            or (action == "start" and content_type != "application/json")):
        reject(415)
    cap = {"start": 2048, "chunk": CHUNK, "finish": 0}[action]
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > cap:
            reject(413, "提交内容过大。")
        raw.extend(chunk)
    return await run_in_threadpool(_handle, request, action, key, index, bytes(raw))


@router.post(PREFIX + "start")
async def start(request: Request):
    return await _post(request, "start")


@router.post(PREFIX + "chunk/{key}/{index}")
async def chunk(request: Request, key: str, index: str):
    return await _post(request, "chunk", key, index)


@router.post(PREFIX + "finish/{key}")
async def finish(request: Request, key: str):
    return await _post(request, "finish", key)
