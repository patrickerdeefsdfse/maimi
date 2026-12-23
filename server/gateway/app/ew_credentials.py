"""Browser-only, employee-owned EW credentials. Responses expose binding status only."""
import asyncio
import hashlib
import html
import os
from urllib.parse import parse_qsl, urlsplit

from fastapi import HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse

from . import enterprise_tasks as cloud
from . import ew_access, ew_tokenkey
from .builtin_skill_grants import READONLY_CONNECTORS, granted_readonly_connectors
from .ew_readonly import valid_personal_key
from .iam_oauth import SESSION_COOKIE

PATH = "/v1/connectors/ew/credentials"
HEADERS = {
    "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
}
STYLE = """
body{margin:0;background:#edf3ee;color:#20392f;font:16px/1.6 system-ui,sans-serif}
main{max-width:38rem;margin:3rem auto;padding:0 1rem}h1{font-size:1.65rem}h2{font-size:1.1rem;margin:0}
section{padding:1.2rem;margin:1rem 0;border:1px solid #c4d3c9;border-radius:.65rem;background:#fff}
p{margin:.5rem 0}form{margin:.65rem 0 0}label{display:block}
input,button{font:inherit;padding:.4rem .6rem;border:1px solid #789486;border-radius:.35rem}
input{width:min(95%,24rem);margin:.2rem .3rem .45rem 0}button{background:#245844;color:#fff;cursor:pointer}
button.secondary{color:#244138;background:#fff}
"""


def fingerprint(value):
    return hashlib.sha256((value or "").encode()).hexdigest()


def company_link(path, *, required=True):
    origin = os.getenv("IAM_PUBLIC_ORIGIN","").strip()
    try:
        url = urlsplit(origin)
        if (url.scheme == "https" and url.hostname and not (url.username or url.password or url.query or url.fragment)
                and url.path in {"","/"} and not any(c in origin for c in ("\\","\n","\r","\t"))
                and path.startswith("/v1/connectors/ew/")):
            return url.scheme + "://" + url.netloc + path
    except ValueError:
        pass
    if required:
        raise HTTPException(503,"麦米个人操作入口暂未配置。")
    return None


def platform_guide():
    label = "EW 工作台"
    configured = os.getenv("MAIMI_EW_PORTAL_URL", "").strip()
    try:
        url = urlsplit(configured)
        if (url.scheme == "https" and url.hostname and not (url.username or url.password or url.query or url.fragment)
                and not any(c in configured for c in ("\\", "\n", "\r", "\t"))):
            label = f'<a href="{html.escape(configured, quote=True)}" rel="noreferrer">{label}</a>'
    except ValueError:
        pass
    if ew_tokenkey.enabled(ew_access.MATERIAL):
        return f"物料查询使用麦米登录身份，已有的个人绑定优先。首次开通 EW 和知识库授权请到{label}办理。"
    return f"公司已开通的公共查询可直接使用。如需个人权限，可从{label}进入对应平台的接口中心获取个人 API Key。绑定后优先使用个人身份。"


async def browser_actor(request):
    if request.headers.get("authorization") or not request.cookies.get(SESSION_COOKIE):
        raise HTTPException(401, "请在浏览器登录麦米后管理个人密钥。")
    if request.method == "POST" and (request.headers.get("sec-fetch-site") == "cross-site"
            or not os.getenv("IAM_PUBLIC_ORIGIN") or request.headers.get("origin") != os.getenv("IAM_PUBLIC_ORIGIN")):
        raise HTTPException(403, "请在麦米个人密钥页面操作。")
    return await cloud._actor(request)


async def read_form(request):
    if request.url.query or request.headers.get("content-type","").split(";",1)[0].lower() != "application/x-www-form-urlencoded":
        raise HTTPException(400, "请选择有效的密钥操作。")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 16384:
            raise HTTPException(413, "输入内容过长。")
        data.extend(chunk)
    try:
        fields = parse_qsl(data.decode("ascii"), keep_blank_values=True, strict_parsing=True, max_num_fields=4, errors="strict")
        form = dict(fields)
        expected = {"connector","revision","action"}
        if form.get("action") == "bind": expected.add("key")
        if (len(fields) != len(form) or form.keys() != expected or form["action"] not in {"bind","remove"}
                or form.get("connector") not in ew_access.SOURCES or len(form["revision"]) > 2048):
            raise ValueError()
        if "key" in form and not valid_personal_key(form["key"]):
            raise ValueError()
        return form
    except (ValueError, UnicodeError):
        raise HTTPException(400, "密钥或提交格式有误，请重新输入。") from None


async def page(actor, svc):
    owner = actor.user_no
    grants = await asyncio.to_thread(granted_readonly_connectors, owner)
    sections = []
    async def read_binding(source):
        try:
            async with asyncio.timeout(2.5):
                return True, await svc.store.ew_binding(owner, source)
        except Exception:
            return False, None

    # Both sources have independent settings. A timeout on either must not block the other.
    states = await asyncio.gather(*(read_binding(source) for source in ew_access.SOURCES))
    for connector, (available, stored) in zip(ew_access.SOURCES, states):
        title = READONLY_CONNECTORS[connector]
        skills = [skill for skill in grants if connector in ew_access.sources_for(skill)]
        if not available:
            if skills:
                sections.append(f'<section><h2>{html.escape(title)}</h2><p>暂时无法核实个人绑定状态，请稍后重试。</p></section>')
            continue
        if not skills and not stored:
            continue
        revision = svc.seal(owner, {"purpose":"ew-settings", "connector":connector,
                            "session":fingerprint(actor.auth_session_id), "current":fingerprint(stored)})
        hidden = f'<input type="hidden" name="connector" value="{connector}"><input type="hidden" name="revision" value="{revision}">'
        status = "已绑定" if stored else "待绑定"
        if stored is None:
            issues = await asyncio.to_thread(ew_access.setup_issues, skills, {connector: None})
            ready = [READONLY_CONNECTORS[key] for key in sorted(skills) if not issues[key, connector]]
            if ew_tokenkey.enabled(connector):
                status = ("无需另填密钥。查询时将用本人的 TokenKey 在 EW 核对工号。"
                          if ready else "物料查询入口配置不完整，请联系管理员。")
            elif ready:
                status = "公司只读查询免绑定 · " + html.escape("、".join(ready))
                if ew_access.AUTHORING in skills:
                    status += "。写入知识库仍需绑定本人身份并逐次确认。"
            elif all(ew_access.managed(key, connector) for key in skills):
                status = "公司只读查询尚未配置完整，请联系管理员。"
        section = f'<section><h2>{html.escape(title)}</h2><p>{status}</p>'
        if skills and (stored or not ew_tokenkey.enabled(connector)):
            button = "更换密钥" if stored else "保存密钥"
            section += (f'<form method="post" action="{PATH}">{hidden}<label>个人 API Key'
                        f'<input name="key" type="password" autocomplete="off" required minlength="8" maxlength="4096"></label>'
                        f'<button name="action" value="bind">{button}</button></form>')
        if stored:
            if skills and ew_tokenkey.enabled(connector):
                section += '<p>解除后，后续物料查询将使用本人麦米登录身份。</p>'
            section += f'<form method="post" action="{PATH}">{hidden}<button class="secondary" name="action" value="remove">解除绑定</button></form>'
        sections.append(section+'</section>')
    content = ''.join(sections) or '<p>当前工号还未获授权使用 EW 技能。</p>'
    return HTMLResponse(f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>EW 个人密钥 · 麦米</title><style>{STYLE}</style><main><h1>EW 个人密钥</h1>'
        f'<p>当前工号 <strong>{html.escape(owner)}</strong></p><p>{platform_guide()}</p>'
        f'{content}<a href="/maimi/web/">返回麦米</a></main></html>', headers=HEADERS)


async def change(actor, svc, form):
    owner, connector = actor.user_no, form["connector"]
    token = svc.unseal(owner, form["revision"])
    stored = await svc.store.ew_binding(owner, connector)
    if (not isinstance(token, dict) or token.get("purpose") != "ew-settings"
            or token.get("connector") != connector or token.get("session") != fingerprint(actor.auth_session_id)
            or token.get("current") != fingerprint(stored)):
        raise HTTPException(409, "账号或密钥绑定已有变化，请重新打开此页。")
    replacement = None
    if form["action"] == "bind":
        await svc.require_ew_source(actor, connector)
        replacement = svc.seal(owner, {"purpose":"ew-api-key","connector":connector,"key":form["key"]})
    if not await svc.store.change_ew_binding(owner, connector, stored, replacement):
        raise HTTPException(409, "密钥绑定已更新，请重新打开此页。")
    return RedirectResponse(PATH, status_code=303, headers=HEADERS)
