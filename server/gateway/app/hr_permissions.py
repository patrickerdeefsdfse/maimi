"""IAM-only HR viewer grants. No operation can assign the two administrative roles."""
import asyncio
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
from threading import BoundedSemaphore
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from . import ai_hr, hr_refresh as api, iam_oauth, performance_publish

router = APIRouter(include_in_schema=False)
ROOT = Path("/mnt/maimi-objects/.hr-access-v1")
PREFIX = "/maimi/ai/hr/permissions/"
SCOPES = frozenset(f"s{i:02d}" for i in range(1, 36))
DEPARTMENT = re.compile(r"d[a-f0-9]{16}")
CONFLICT = "权限已变更，请刷新后核对，再重新提交。"
DENIED = "仅指定的 HR 权限管理员可访问。"
MULTI_PENDING = "多范围授权暂未启用，请稍后刷新再试。单个范围仍可正常授权。"
PAGE = Path(__file__).with_name("portal_theme") / "hr_permissions.html"
EXCEL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_EXPORT = BoundedSemaphore(1)


def require(condition):
    if not condition:
        raise ValueError


def _read(name, limit=2*1024*1024):
    directory = ROOT.lstat()
    require(stat.S_ISDIR(directory.st_mode) and ROOT.resolve(strict=True) == ROOT)
    api._mode(directory, {0o700})
    path = ROOT / name
    require(path.resolve(strict=True) == path)
    with path.open("rb") as f:
        length = api._file(f, limit, (0o400,))
        data = f.read(limit + 1)
        require(0 < length == len(data))
        return data


def _catalog():
    c = api._object(_read("catalog.json", 64*1024))
    require(set(c) == {"managers", "scopes"} and isinstance(c["managers"], list)
            and len(c["managers"]) == len(set(c["managers"])) == 2
            and all(ai_hr.EMPLOYEE.fullmatch(k) for k in c["managers"])
            and isinstance(c["scopes"], dict) and set(c["scopes"]) == SCOPES
            and all(isinstance(t, str) and 0 < len(t) <= 256 for t in c["scopes"].values()))
    return c


def _name_map(raw):
    names = api._object(raw)
    require(isinstance(names, dict) and all(
        ai_hr.EMPLOYEE.fullmatch(k) and isinstance(v, str) and 0 < len(v) <= 128
        and v.isprintable() and v.strip() == v and not ai_hr.EMPLOYEE.fullmatch(v)
        for k, v in names.items()))
    return names


def _names():
    # These optional, private projections are for display only. A performance
    # assignment never grants BI rights, and a BI name wins on disagreement.
    names = {}
    unavailable = False
    limit = 4 * 1024 * 1024
    for read, path in ((performance_publish.read, performance_publish.ROOT / "names.json"),
                       (_read, "names.json")):
        try:
            names.update(_name_map(read(path, limit)))
        except (OSError, ValueError, RuntimeError, OverflowError):
            # Discard the whole bad projection, never individual rows. Keep
            # policy, department and grant parsing outside this fallback.
            unavailable = True
    return names, unavailable


def _multi_enabled():
    # Older replicas can read only string grants. Require the deployment
    # marker for new multi-grants, never for single grants or revocations.
    try:
        return _read("multi-v1.enabled", 1) == b"1"
    except (OSError, ValueError, RuntimeError):
        return False


def _departments(scopes):
    """Enable children only when the entire published set matches the separate access catalog."""
    require(isinstance(scopes, dict) and SCOPES <= scopes.keys()
            and all(isinstance(d, str) and ai_hr.HASH.fullmatch(d) for d in scopes.values())
            and len(set(scopes.values())) == len(scopes))
    if scopes.keys() == SCOPES:
        return {}  # Original v2 generation. Pre-staged departments are not grantable yet.
    departments = api._object(_read("departments.json", 1024*1024))
    require(isinstance(departments, dict) and departments.keys() == scopes.keys() - SCOPES)
    for key, label in departments.items():
        require(DEPARTMENT.fullmatch(key) and isinstance(label, str) and len(label) <= 512
                and label.isprintable() and label.count(" / ") == 1
                and all(v and v.strip() == v for v in label.split(" / "))
                and key == "d" + sha256(label.encode("utf-8")).hexdigest()[:16])
    return departments


def _snapshot():
    manifest = ai_hr._manifest()
    require(set(manifest) == {"version", "scopes"} and type(manifest["version"]) is int
            and manifest["version"] == 2)
    labels = {**_catalog()["scopes"], **_departments(manifest["scopes"])}
    return labels, manifest["scopes"]


def _labels():
    return _snapshot()[0]


def _scope_ids(value):
    return [value] if isinstance(value, str) else value


def _valid_ids(ids, allowed, minimum):
    return (isinstance(ids, list) and minimum <= len(ids) <= len(allowed)
            and all(isinstance(key, str) and key in allowed for key in ids)
            and len(ids) == len(set(ids)))


def _acl(allowed=None):
    if allowed is None:
        allowed = _labels()
    raw = _read("access.json")
    state = api._object(raw)
    require(set(state) == {"serial", "grants"} and type(state["serial"]) is int and state["serial"] >= 1)
    grants = state["grants"]
    require(isinstance(grants, dict) and all(
        ai_hr.EMPLOYEE.fullmatch(k) and (v in allowed if isinstance(v, str) else _valid_ids(v, allowed, 2))
        for k, v in grants.items()))
    return state, sha256(raw).hexdigest()


def resolve(scopes):
    """The data publisher writes only chart digests. It cannot restore old grants."""
    _departments(scopes)
    grants = _acl(scopes)[0]["grants"]
    return {employee: scopes[value] if isinstance(value, str) else tuple(scopes[s] for s in value)
            for employee, value in grants.items()}


def choices(user):
    """Return only the authenticated user's scope labels and current immutable digests."""
    if not isinstance(user, str) or not ai_hr.EMPLOYEE.fullmatch(user):
        return {}
    labels, pins = _snapshot()
    value = _acl(labels)[0]["grants"].get(user, [])
    return {key: (labels[key], pins[key]) for key in _scope_ids(value)}


def _manager(request, actor):
    if not actor:
        api.reject(401, "请先登录公司账号。")
    user = actor.get("user_no") if isinstance(actor, dict) else None
    if (os.getenv("MAIMI_DEPLOYMENT_MODE") != "production-ha"
            or os.getenv("AUTH_MODE", "iam_direct").lower() != "iam_direct"
            or os.getenv("IAM_IDENTITY_MODE") != "sso_tokenkey"
            or getattr(request.state, "trusted_actor", None) is not None
            or not request.cookies.get(iam_oauth.SESSION_COOKIE)
            or not isinstance(user, str) or not ai_hr.EMPLOYEE.fullmatch(user)
            or actor.get("auth_provider") != "iam_direct" or actor.get("account_no") != user
            or user not in _catalog()["managers"]):
        api.reject(403, DENIED)
    return user


async def show_link(request):
    try:
        return bool(await run_in_threadpool(_manager, request, getattr(request.state, "hr_portal_actor", None)))
    except Exception:
        return False


@contextmanager
def locked():
    from .db_pool import transaction
    with transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(165202612, 2517002)")
        yield


def _view(doc, revision, labels, name_source):
    names, unavailable = name_source
    keys = sorted(SCOPES) + sorted(labels.keys() - SCOPES, key=labels.get)
    grants = []
    for employee, value in sorted(doc["grants"].items()):
        selected = _scope_ids(value)
        grants.append(dict(employee=employee, name=names.get(employee, ""), scope=selected[0], scopes=selected))
    view = dict(revision=revision, scopes=[dict(id=k, name=labels[k]) for k in keys],
                grants=grants, multiEnabled=_multi_enabled())
    if unavailable and any(not item["name"] for item in grants):
        view["nameWarning"] = True
    return view


def _encode(doc):
    return json.dumps(doc, separators=(",", ":"), sort_keys=True).encode()


def _commit(doc, user, before, labels, *, multi=False):
    body = _encode(doc)
    if len(body) > 2*1024*1024:
        api.reject(413, "权限人数超过当前容量。")
    revision = sha256(body).hexdigest()
    history = ROOT / "history"
    require(history.resolve(strict=True) == history and stat.S_ISDIR(history.lstat().st_mode))
    api._mode(history.stat(), {0o700})
    # Keep the preceding state, with a verifiable link to this edit, off the web routes.
    audit = _encode(dict(actor=user, time=api._now(), previous=before, next=revision,
                         state=api._object(_read("access.json"))))
    token = uuid4().hex
    audit_path = history / (token + ".json")
    stage = ROOT / (".acl-" + token)
    committed = False
    try:
        if _labels() != labels or _acl(labels)[1] != before:
            api.reject(409, CONFLICT)
        if multi and not _multi_enabled():
            api.reject(409, MULTI_PENDING)
        for path, content in [(audit_path, audit), (stage, body)]:
            with path.open("xb") as f:
                os.chmod(path, 0o600)
                f.write(content)
                f.flush()
                if os.name == "posix":
                    os.fchmod(f.fileno(), 0o400)
                os.fsync(f.fileno())
        if _labels() != labels or _acl(labels)[1] != before:
            api.reject(409, CONFLICT)
        if multi and not _multi_enabled():
            api.reject(409, MULTI_PENDING)
        os.replace(stage, ROOT / "access.json")
        committed = True
    finally:
        stage.unlink(missing_ok=True)
        if not committed and audit_path.exists():
            try:
                os.chmod(audit_path, 0o600)
            except OSError:
                pass
            audit_path.unlink(missing_ok=True)
    return revision


def _edit(raw, user):
    labels = _labels()
    try:
        payload = api._object(raw)
        action, ids = payload["action"], payload["employees"]
        field = "scopes" if "scopes" in payload else "scope"
        require(set(payload) == {"revision", "action", "employees", field}
                and action in ("add", "change", "remove")
                and isinstance(ids, list) and 1 <= len(ids) <= 200
                and all(isinstance(i, str) and ai_hr.EMPLOYEE.fullmatch(i) for i in ids)
                and len(set(ids)) == len(ids))
        value = payload[field]
        if action == "remove":
            require(value == ([] if field == "scopes" else ""))
            scope = None
        elif field == "scope":
            require(isinstance(value, str) and value in labels)
            scope = value
        else:
            require(_valid_ids(value, labels, 1))
            scope = value[0] if len(value) == 1 else value
    except (TypeError, ValueError, KeyError, RecursionError, OverflowError):
        api.reject(400, "请检查工号、查看范围和操作，每批最多 200 个不同工号。")
    state, revision = _acl(labels)
    if payload["revision"] != revision:
        api.reject(409, CONFLICT)
    multi = isinstance(scope, list)
    if multi and not _multi_enabled():
        api.reject(409, MULTI_PENDING)
    grants = state["grants"]
    if action == "add" and any(i in grants for i in ids):
        api.reject(409, "包含已授权工号，本批未保存。已有权限请使用修改。")
    if action != "add" and any(i not in grants for i in ids):
        api.reject(409, "包含未授权工号，本批未保存。请刷新后核对。")
    names = _names()
    if action == "change" and all(grants[i] == scope for i in ids):
        return _view(state, revision, labels, names)
    for i in ids:
        if action == "remove":
            del grants[i]
        else:
            grants[i] = scope
    state["serial"] += 1
    return _view(state, _commit(state, user, revision, labels, multi=multi), labels, names)


def _scope_cells(value, labels):
    # Leave room for Excel's per-cell limits. Repeat the employee on continuation
    # rows rather than allowing a writer to truncate long department lists.
    lines, length = [], 0
    for key in _scope_ids(value):
        label = labels[key]
        size = len(label.encode("utf-16-le")) // 2
        if lines and (len(lines) >= 254 or length + size + 1 > 32767):
            yield "\n".join(lines)
            lines, length = [], 0
        length += size + bool(lines)
        lines.append(label)
    yield "\n".join(lines)


def _workbook(rows):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment, Font, PatternFill

    book = Workbook(write_only=True)
    sheet = book.create_sheet("查看权限")
    sheet.freeze_panes = "A2"
    sheet.column_dimensions["A"].width = 20
    sheet.column_dimensions["B"].width = 24
    sheet.column_dimensions["C"].width = 56
    sheet.row_dimensions[1].height = 25
    sheet.auto_filter.ref = f"A1:C{len(rows)+1}"
    title = Font(bold=True, color="FFFFFF")
    green = PatternFill("solid", fgColor="006B4C")
    wrap = Alignment(wrap_text=True, vertical="center")

    def cell(value, header=False):
        c = WriteOnlyCell(sheet, value=value)
        # Names and scope labels are text, including leading '=' and Excel error strings.
        c.data_type = "s"
        c.alignment = wrap
        if header:
            c.font, c.fill = title, green
        return c

    sheet.append([cell("工号", True), cell("姓名", True), cell("当前查看范围", True)])
    for employee, name, scope in rows:
        sheet.append([cell(employee), cell(name) if name else None, cell(scope)])
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _prepare_export(raw):
    try:
        payload = api._object(raw)
        require(set(payload) == {"revision", "employees"})
        ids = payload["employees"]
        # null means all. An empty selection must never turn into a full export.
        require(ids is None or (isinstance(ids, list) and ids
                and all(isinstance(i, str) and ai_hr.EMPLOYEE.fullmatch(i) for i in ids)
                and len(set(ids)) == len(ids)))
    except (TypeError, ValueError, KeyError, RecursionError, OverflowError):
        api.reject(400, "请重新选择要导出的人员。")
    labels = _labels()
    doc, revision = _acl(labels)
    grants = doc["grants"]
    if revision != payload["revision"] or (ids is not None and not set(ids) <= grants.keys()):
        api.reject(409, CONFLICT)
    if not grants:
        api.reject(400, "暂无可导出的查看权限。")
    name_source = _names()
    names, _ = name_source
    employees = sorted(grants if ids is None else ids)
    rows = [(i, names.get(i, ""), cell) for i in employees
            for cell in _scope_cells(grants[i], labels)]
    return _workbook(rows), len(employees), len(rows), revision, labels, name_source


def _finish_export(prepared):
    data, employee_count, row_count, revision, labels, name_source = prepared
    try:
        changed = labels != _labels() or name_source != _names() or revision != _acl(labels)[1]
    except Exception:
        api.reject(503, "无法核对权限，请刷新后重试。")
    if changed:
        api.reject(409, CONFLICT)
    return Response(data, media_type=EXCEL, headers={
        **api.SAFE, "Content-Disposition": 'attachment; filename="hr-permissions.xlsx"',
        "X-Maimi-Employee-Count": str(employee_count),
        "X-Maimi-Row-Count": str(row_count),
    })


def _handle(req, task, raw=b""):
    try:
        actor = getattr(req.state, "user", None)
        user = _manager(req, actor)
        if req.scope.get("query_string"):
            api.reject(400)
        if task == "page":
            return api.html_response(PAGE.read_bytes())
        if (req.headers.getlist("x-maimi-hr") != ["1"]
                or req.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
            api.reject(403, DENIED)
        if task == "state":
            labels = _labels()
            return JSONResponse(_view(*_acl(labels), labels, _names()), headers=api.SAFE)
        origin = os.getenv("IAM_PUBLIC_ORIGIN", "").strip().rstrip("/")
        if not origin or req.headers.getlist("origin") != [origin]:
            api.reject(403, DENIED)
        if task == "authorize":
            return user
        if task == "export":
            return _prepare_export(raw)
        with locked():
            result = _edit(raw, _manager(req, actor))
        return JSONResponse(result, headers=api.SAFE)
    except HTTPException:
        raise
    except Exception:
        api.reject(503, "无法读取或更新权限，请刷新后重试。")


@router.get(PREFIX)
def page(request: Request):
    return _handle(request, "page")


@router.get(PREFIX + "state")
def state(request: Request):
    return _handle(request, "state")


async def _recheck_manager(request, user):
    # The original identity was resolved before the body arrived. Require
    # the same live browser identity and current manager rights at handoff.
    try:
        live = await iam_oauth.authenticate_request(request)
        if await run_in_threadpool(_manager, request, live) != user:
            api.reject(403, DENIED)
    except iam_oauth.IAMFailure as exc:
        api.reject(exc.status if exc.status in (401, 403) else 503, "请重新核对登录状态。")
    except HTTPException:
        raise
    except Exception:
        api.reject(503, "请重新核对登录状态。")


def _release_after_build(task):
    # A cancelled request cannot stop a workbook already running in a thread.
    _EXPORT.release()
    if not task.cancelled():
        task.exception()


async def _post(request, task, limit):
    user = await run_in_threadpool(_handle, request, "authorize")
    if (request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json"
            or request.headers.get("content-encoding", "identity") != "identity"):
        api.reject(415)
    raw = bytearray()
    async for block in request.stream():
        if len(raw) + len(block) > limit:
            api.reject(413)
        raw.extend(block)
    if task == "apply":
        await _recheck_manager(request, user)
        return await run_in_threadpool(_handle, request, task, bytes(raw))

    # Only a capacity permit spans awaits. No file or database lock is held.
    if not _EXPORT.acquire(blocking=False):
        api.reject(429, "正在导出另一份清单，请稍后再试。")
    build = None
    try:
        build = asyncio.create_task(run_in_threadpool(_handle, request, "export", bytes(raw)))
        prepared = await asyncio.shield(build)
        await _recheck_manager(request, user)
        return await run_in_threadpool(_finish_export, prepared)
    finally:
        if build is not None and not build.done():
            build.add_done_callback(_release_after_build)
        else:
            _EXPORT.release()


@router.post(PREFIX + "apply")
async def apply_grants(request: Request):
    return await _post(request, "apply", 16384)


@router.post(PREFIX + "export")
async def export_grants(request: Request):
    return await _post(request, "export", 2 * 1024 * 1024)

