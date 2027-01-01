"""Employee environment checks. Only report status for the authenticated person."""
import asyncio
import os
import re
from functools import lru_cache
from html import escape
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from . import personal_cloud as cloud
from . import personal_model_proxy as models
from .iam_oauth import IAMFailure

router = APIRouter()
ASSETS = Path(__file__).with_name("employee_help_assets")
NO_STORE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


async def ew_configuration(employee, visible):
    """Check only the local configuration for granted skills. Do not query EW."""
    from . import enterprise_connectors, ew_access
    from .builtin_skill_grants import READONLY_CONNECTORS
    if not visible:
        return {}
    rows = {key: {"name": READONLY_CONNECTORS[key], "status": "unknown"} for key in visible}
    try:
        async with asyncio.timeout(3):
            store = enterprise_connectors.service().store
            bindings = await ew_access.binding_flags(store, employee, visible)
            issues = await asyncio.to_thread(ew_access.setup_issues, visible, bindings)
    except Exception:
        # A failed configuration check does not erase the actual grants.
        return rows
    states = {
        "": "configured",
        ew_access.EwFailure("ew_user_key_missing").message: "binding_required",
        ew_access.EwFailure("ew_public_scope_missing").message: "scope_required",
        ew_access.EwFailure("ew_configuration_missing").message: "service_required",
        ew_access.EwFailure("ew_review_missing").message: "review_required",
    }
    for key, row in rows.items():
        sources = {source: states.get(issues.get((key, source)), "unknown")
                   for source in ew_access.sources_for(key)}
        if not sources:
            continue
        ready = sum(value == "configured" for value in sources.values())
        row["sources"] = sources
        if ready == len(sources):
            row["status"] = "configured"
        elif ready:
            row["status"] = "partial"
        elif "unknown" not in sources.values():
            row["status"] = "not_configured"
    return rows


@router.get("/v1/personal-cloud/self-check/{check}", include_in_schema=False)
async def employee_status(request: Request, check: str):
    if os.getenv('MAIMI_DEPLOYMENT_MODE') != 'production-ha' or check not in {"session", "models", "workspace", "ew-skills"}:
        raise HTTPException(404)
    actor = await cloud.actor_for(request)
    if check == "ew-skills":
        from .builtin_skill_grants import READONLY_CONNECTORS, granted_readonly_connectors
        try:
            async with asyncio.timeout(4):
                keys = await asyncio.to_thread(granted_readonly_connectors, actor.user_no)
            visible = sorted(READONLY_CONNECTORS.keys() & set(keys))
            configuration = await ew_configuration(actor.user_no, visible)
            return JSONResponse({"check": check, "status": "grants_checked", "granted": visible,
                                 "configuration": configuration}, headers=NO_STORE)
        except Exception:
            return JSONResponse({"check": check, "status": "unavailable"}, status_code=503, headers=NO_STORE)
    status, http = "ready", 200
    try:
        async with asyncio.timeout(6):
            if check == "models":
                catalog = await models.get_broker().models(actor)
                if not catalog.get("data"):
                    status = "empty"
            elif check == "workspace":
                # This GET validates the existing lease without opening or touching the host.
                await cloud.manager("GET", "/v1/hosts/" + cloud.owner_key(actor))
    except IAMFailure as exc:
        if check == "workspace" and exc.status == 409 and exc.code == "personal_cloud_open_required":
            status = "inactive"
        else:
            status, http = "unavailable", 503
    except TimeoutError:
        status, http = "unavailable", 503
    return JSONResponse({"check": check, "status": status}, status_code=http, headers=NO_STORE)


@lru_cache(maxsize=4)
def asset(name):
    return (ASSETS / name).read_text(encoding="utf8")


def help_page(request, view):
    # Only fixed, packaged public files can be addressed. No arbitrary path lookup.
    headers = {**NO_STORE, "Referrer-Policy": "no-referrer", "X-Maimi-Service": "gateway"}
    if view in {"check-js", "help-css"}:
        mime, filename = {"check-js": ("text/javascript", "check.js"),
                          "help-css": ("text/css", "help.css")}[view]
        data = asset(filename).encode("utf8")
        return Response(data if request.method == "GET" else b"", media_type=mime,
                        headers={**headers, "Content-Length": str(len(data))})
    title = "环境自检" if view == "check" else "3 分钟上手指南"
    if view == "check":
        body = ('<p>检查公司网络、当前登录、模型目录、云端工作区以及物料与知识库技能。检查过程不会发送聊天消息。</p>'
                '<noscript>请启用 JavaScript 后刷新页面，再开始自检。</noscript>'
                '<p class="actions"><button type="button" id="run">开始自检</button> '
                '<button type="button" id="copy" hidden>复制诊断摘要</button></p>'
                '<p role="status" id="status"></p><ul id="checks"></ul>'
                '<textarea aria-label="可复制的诊断摘要" readonly hidden></textarea>'
                '<script defer src="?view=check-js"></script>')
    else:
        body = guide_html(asset("quick-start.md"))
    guide_active = ' aria-current="page"' if view == 'guide' else ''
    check_active = ' aria-current="page"' if view == 'check' else ''
    data = ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>'
            + title + ' · 麦米</title><link rel="stylesheet" href="?view=help-css"></head>'
            '<body><header><a class="wordmark" href="/maimi/" aria-label="麦格米特 · 麦米首页">MEGMEET</a>'
            '<a href="/maimi/">返回首页</a><label><input type="checkbox" role="switch">白色背景</label></header>'
            '<main><nav aria-label="帮助导航">'
            '<a href="?view=guide"' + guide_active + '>使用指南</a>'
            '<a href="?view=check"' + check_active + '>环境自检</a>'
            '<a href="/maimi/download">下载客户端</a><a href="/maimi/web/">麦米对话</a></nav>'
            '<article><h1>' + title + '</h1>' + body + '</article></main></body></html>').encode()
    headers["Content-Length"] = str(len(data))
    headers["Content-Security-Policy"] = ("default-src 'none'; style-src 'self'; script-src 'self'; "
                                          "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
    return HTMLResponse(data if request.method == "GET" else b"", headers=headers)


def guide_html(markdown):
    def inline(text):
        return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>",
                      re.sub(r"`([^`]+)`", r"<code>\1</code>", escape(text)))

    output, in_table, in_list = [], False, False
    for line in [*markdown.splitlines(), ""]:
        value = line.strip()
        if in_table and not value.startswith("|"):
            output.append("</tbody></table></div>")
            in_table = False
        if in_list and not value.startswith("- "):
            output.append("</ul>")
            in_list = False
        if not value or value.startswith("# "):
            continue
        if value.startswith("|"):
            cells = [part.strip() for part in value.strip("|").split("|")]
            if all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
                continue
            if not in_table:
                output.append('<div class="table-scroll"><table><thead><tr>' +
                              "".join(f"<th scope='col'>{inline(cell)}</th>" for cell in cells)
                              + "</tr></thead><tbody>")
                in_table = True
            else:
                output.append("<tr>" + "".join(f"<td>{inline(cell)}</td>" for cell in cells) + "</tr>")
        elif value.startswith("- "):
            if not in_list:
                output.append("<ul>")
                in_list = True
            output.append(f"<li>{inline(value[2:])}</li>")
        elif value.startswith("## "):
            output.append(f"<h2>{inline(value[3:])}</h2>")
        else:
            output.append(f"<p>{inline(value)}</p>")
    return "".join(output)
