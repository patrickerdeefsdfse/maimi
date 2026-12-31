"""Serve exactly one prefiltered report for the authenticated employee.

No report, employee grant, password, or browser-selected scope is part of the
public application. The restricted document has its own opaque browser origin.
"""
import gzip
import hashlib
from html import escape
import io
import json
import os
from pathlib import Path
import re
import stat

from fastapi import APIRouter, Request
from fastapi.responses import Response

from .portal_assets import accepts_gzip

router = APIRouter()
REPORT_PATH = "/maimi/ai/hr/"
ROOT = Path("/mnt/maimi-objects/.hr-authorized-v1")
HEADERS = {
    "Cache-Control": "private, no-store, max-age=0",
    "Vary": "Cookie, Accept-Encoding",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Content-Security-Policy": (
        "sandbox allow-scripts allow-downloads allow-modals; "
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "img-src data: blob:; font-src data:; connect-src 'none'; object-src 'none'; "
        "form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
    ),
}
EMPLOYEE = re.compile(r"M[0-9]{8}")
HASH = re.compile(r"[a-f0-9]{64}")


def _read(name, limit):
    path = ROOT / name
    if path.resolve(strict=True) != path:
        raise ValueError
    with path.open("rb") as f:
        s = os.fstat(f.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or not 0 < s.st_size <= limit
                or os.name == "posix" and (s.st_uid != os.geteuid() or stat.S_IMODE(s.st_mode) != 0o400)):
            raise ValueError
        data = f.read(limit + 1)
        if len(data) != s.st_size:
            raise ValueError
        return data


def _unique(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError
    return obj


def _manifest():
    d = ROOT.lstat()
    if (not stat.S_ISDIR(d.st_mode) or ROOT.resolve() != ROOT
            or os.name == "posix" and (d.st_uid != os.geteuid() or stat.S_IMODE(d.st_mode) != 0o700)):
        raise ValueError
    return json.loads(_read("active.json", 256*1024).decode(), object_pairs_hook=_unique)


def _grants():
    manifest = _manifest()
    if (set(manifest) == {"version", "scopes"} and type(manifest["version"]) is int
            and manifest["version"] == 2):
        from .hr_permissions import resolve
        return resolve(manifest["scopes"])
    grants = manifest["grants"]
    if (set(manifest) != {"version", "grants"} or type(manifest["version"]) is not int
            or manifest["version"] != 1 or not isinstance(grants, dict)
            or any(not EMPLOYEE.fullmatch(k) or not isinstance(v, str) or not HASH.fullmatch(v)
                   for k, v in grants.items())):
        raise ValueError
    return grants


def _report(pin, compressed):
    packed = _read(pin + ".html.gz", 8*1024**2)
    if hashlib.sha256(packed).hexdigest() != pin:
        raise ValueError
    if compressed:
        return packed
    with gzip.GzipFile(fileobj=io.BytesIO(packed)) as gz:
        raw = gz.read(24*1024**2 + 1)
    if not raw or len(raw) > 24*1024**2:
        raise ValueError
    return raw


def _message(code, title, detail):
    # All copy is fixed text. No employee, department, or policy details.
    html = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>麦米 · 人力 BI</title><style>body{color:#17372f;background:#eff6f3;'
            'margin:12vh auto;max-width:32rem;padding:24px;font:16px/1.7 system-ui}'
            'a,strong{color:#00674d}h1{font-size:24px}</style><strong>MEGMEET　/　人力 BI</strong>'
            f'<h1>{title}</h1><p>{detail}</p><a href="/maimi/ai/">返回 AI 平台</a></html>')
    return Response(html, status_code=code, headers=HEADERS, media_type="text/html")


VIEW_ID = re.compile(r"(?:s[0-9]{2}|d[0-9a-f]{16})")


def _menu(views, head):
    items = "".join(f'<a href="?view={k}">{escape(label)}<span aria-hidden="true">→</span></a>'
                    for k, (label, _) in views.items())
    html = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>选择查看范围 · 人力 BI</title>'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<style>*{box-sizing:border-box}body{background:#f3f8f6;color:#102f26;font:16px/1.6 system-ui;'
            'margin:7vh auto;padding:16px;max-width:760px}header{color:#007558;font-weight:700}'
            'h1{font-size:28px;margin-bottom:0}p{color:#48685b;margin:6px 0 24px}'
            'a{display:flex;justify-content:space-between;gap:12px;align-items:center;color:#045b46;'
            'background:white;border:1px solid #c8ded4;text-decoration:none;border-radius:12px;'
            'padding:14px 18px;margin:10px 0;overflow-wrap:anywhere}a:focus,a:hover{background:#e4f7ed}'
            'nav{margin-top:32px}span{font-size:20px}</style><header>MEGMEET　/　人力 BI</header>'
            '<main><h1>选择查看范围</h1><p>各范围单独展示。查看后，使用浏览器返回键切换到其他范围。</p>'
            + items + '<nav><a href="/maimi/ai/">返回 AI 平台</a></nav></main></html>').encode()
    return Response(b"" if head else html, media_type="text/html", headers={**HEADERS, "Content-Length": str(len(html))})


def viewer_choices(user, grant):
    from .hr_permissions import choices
    views = choices(user)
    if (not views or not all(VIEW_ID.fullmatch(key) for key in views)
            or tuple(item[1] for item in views.values()) != (grant if isinstance(grant, tuple) else (grant,))):
        raise ValueError("Authorization changed")
    return views


@router.api_route(REPORT_PATH, methods=["GET", "HEAD"], include_in_schema=False)
def dashboard(request: Request):
    query = request.scope.get("query_string", b"")
    view = re.fullmatch(rb"view=(s[0-9]{2}|d[0-9a-f]{16})", query)
    if os.getenv("MAIMI_DEPLOYMENT_MODE") != "production-ha" or (query and not view):
        return Response(status_code=404, headers=HEADERS)
    actor = getattr(request.state, "user", None)
    if not isinstance(actor, dict):
        return Response(status_code=401, headers=HEADERS)
    user = actor.get("user_no")
    denied = _message(403, "当前账号暂无看板权限", "如需查看，请联系人力行政中心核对授权范围。")
    if (os.getenv("AUTH_MODE", "iam_direct").lower() != "iam_direct"
            or os.getenv("IAM_IDENTITY_MODE") != "sso_tokenkey"
            or actor.get("auth_provider") != "iam_direct" or not isinstance(user, str)
            or not EMPLOYEE.fullmatch(user) or actor.get("account_no") != user
            or getattr(request.state, "trusted_actor", None) is not None):
        return denied
    try:
        grant = _grants().get(user)
        if not grant:
            return denied
        pin = grant
        if isinstance(grant, tuple) or view:
            views = viewer_choices(user, grant)
            if not view:
                return _menu(views, request.method == "HEAD")
            selected = view[1].decode()
            if selected not in views:
                return denied
            pin = views[selected][1]
        compressed = accepts_gzip(request.headers.get("accept-encoding", ""))
        payload = _report(pin, compressed)
        # File reads/decompression can overlap a revocation or monthly cutover.
        # Recheck the complete grant even for the direct single-report URL.
        if _grants().get(user) != grant:
            return denied
        if view and viewer_choices(user, grant) != views:
            return denied
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, EOFError):
        return _message(503, "人力看板暂时无法打开", "请稍后重试，或联系人力行政中心。")
    headers = {**HEADERS, "Content-Length": str(len(payload))}
    if compressed:
        headers["Content-Encoding"] = "gzip"
    return Response(payload if request.method == "GET" else b"", headers=headers, media_type="text/html")
