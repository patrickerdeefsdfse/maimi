"""Role-scoped gateway workbench. Its views use the existing, separately gated APIs."""
import os
from html import escape
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from .builtin_skill_grants import BUNDLED, PROJECT_NAMES, READONLY_CONNECTORS, bundled_skills_for_workspace
from .observability.cluster_monitor import ASSETS as MONITOR_DIR, monitor_readers
from .plugin_admin import ASSETS as PLUGIN_DIR, PROJECTS, employee_identity, lookup_role
from .plugin_distribution import list_for_employee
from .portal_assets import ADMIN, MONITOR, PLUGIN, asset_response, version_links

from . import mcp_platform

router = APIRouter()
router.include_router(mcp_platform.router)
DIR = Path(__file__).with_name('admin_assets')
HEADERS = {
    'Cache-Control': 'private, no-store',
    'Vary': 'Cookie',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'same-origin',
    'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
}
TITLES = {'monitor': '运行监控', 'logs': '日志与告警', 'skills': '技能与权限', 'mcp': 'MCP 接入', 'system': '系统与版本'}
EMPLOYEE_TITLES = {'monitor': '运行看板', 'skills': '插件中心', 'mcp': 'MCP 接入'}
VIEW_CAPS = {'monitor': 'cluster_monitor', 'skills': 'plugin_admin'}
SKILL_NAMES = {**BUNDLED, **READONLY_CONNECTORS, **{skill: PROJECTS[key] for key, skill in PROJECT_NAMES.items()}}
ICONS = {
    'mcp': '<path d="M8 7V3m8 4V3M5 7h14v3a7 7 0 0 1-7 7v4m0-4a7 7 0 0 1-7-7Z"/>',
    'monitor': '<path d="M3 12h4l2-6 4 12 2-6h6"/>',
    'logs': '<path d="M5 3h11l3 3v15H5zM8 9h7M8 13h8M8 17h5"/>',
    'skills': '<path d="m4 7 8-4 8 4v9l-8 5-8-5zM4 7l8 5 8-5M12 12v9"/>',
    'system': '<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8m-4-4v4"/>',
}


def capabilities(employee, get_role=lookup_role):
    return {
        'plugin_admin': get_role(employee)['role'] in ('owner', 'manager'),
        'cluster_monitor': employee in monitor_readers(os.environ),
    }


@lru_cache(maxsize=2)
def existing_panel(view):
    """Mount the original functional panel on one page; no nested frame or duplicate scripts."""
    folder, prefix = (MONITOR_DIR, MONITOR) if view == 'monitor' else (PLUGIN_DIR, PLUGIN)
    html = (folder / 'index.html').read_text('utf8')
    start = html.index('<main>')
    end = html.index('</body>', start)
    return html[start:end], prefix


def section(view):
    if view == 'mcp':
        return '<main>' + (DIR / 'mcp.html').read_text('utf8') + '</main>', ''
    if view not in ('monitor', 'skills'):
        return (DIR / (view + '.html')).read_text('utf8'), ''
    return existing_panel(view)


def browser_navigation(request):
    if request.headers.get('authorization') or request.headers.get('sec-fetch-mode', 'navigate') != 'navigate':
        return False
    for entry in request.headers.get('accept', '').lower().split(','):
        media, *args = entry.split(';')
        if media.strip() == 'text/html':
            params = dict(arg.split('=', 1) for arg in args if '=' in arg)
            weight = next((v for k, v in params.items() if k.strip() == 'q'), '1')
            try:
                return 0 < float(weight) <= 1
            except ValueError:
                return False
    return False


def employee_skills(employee):
    # Resolve the signed-in employee's grants, never the admin inventory or client receipts.
    items, missing, packages = [], [], {}
    try:
        bundled = bundled_skills_for_workspace(employee, 'public')
    except Exception:
        bundled = []
        missing.append('内置技能')
    for skill in bundled:
        if skill in SKILL_NAMES:
            clients = '网页版、Windows 版' if skill in READONLY_CONNECTORS else '网页版'
            items.append((SKILL_NAMES[skill], '内置技能', clients, ''))
    for client, label in (('web', '网页版'), ('desktop', 'Windows 版')):
        try:
            releases = list_for_employee(employee, client)
        except Exception:
            missing.append(label + '插件')
            continue
        for row in releases:
            key = row['plugin_key'], row['version']
            _, clients = packages.setdefault(key, (row, []))
            clients.append(label)
    for row, clients in packages.values():
        items.append((row['name'], '企业插件', '、'.join(clients), row['description']))

    cards = []
    for name, kind, clients, description in items:
        note = f'<p>{escape(description)}</p>' if description else ''
        cards.append(f'<li><span class="pill">{kind}</span><h2>{escape(name)}</h2>{note}'
                     f'<span class="platforms">{clients}</span></li>')
    warning = (f'<p role="alert">暂时无法读取{"、".join(missing)}。请稍后刷新，或联系管理员核对授权。</p>'
               if missing else '')
    if not items and not missing:
        warning = '<p role="status">当前账号还没有获授权的插件或技能。</p>'
    return ('<p>这里列出当前账号已获授权的技能和插件。是否已安装或同步，请在对应客户端查看。</p>'
            + warning + '<ul class="employee-grid">' + ''.join(cards) + '</ul>'
            '<p>在麦米对话里打开「技能」或输入 <kbd>/</kbd> 查看可用命令。需要其他插件时，请联系管理员核对授权。</p>'
            '<p><a href="/maimi/web/">打开麦米对话</a> · <a href="/maimi/download">下载 Windows 版</a> · '
            '<a href="/v1/connectors/ew/credentials">EW 个人密钥</a></p>')


def employee_monitor():
    # The existing self-check script reads only the employee-safe overview and personal checks.
    return (
        '<p>查看麦米服务和排队情况，并检查当前账号的使用环境。检查不会启动工作区或发送消息。</p>'
        '<section id="service-overview" aria-label="服务概况" aria-live="polite">'
        '<dl class="employee-grid"><div><dt>应用服务</dt><dd id="app-state">待检查</dd></div>'
        '<div><dt>聊天排队</dt><dd id="chat-wait">待检查</dd></div>'
        '<div><dt>任务排队</dt><dd id="task-wait">待检查</dd></div></dl>'
        '<p id="sample">若未显示结果，请刷新页面或稍后再试。</p></section>'
        '<div class="employee-toolbar"><h2>我的环境</h2><button type="button" id="run">刷新看板</button>'
        '<button type="button" id="copy" hidden>复制自检结果</button></div>'
        '<p role="status" id="status"></p><ul id="checks"></ul>'
        '<textarea aria-label="可复制的诊断摘要" readonly hidden></textarea>'
        '<noscript>请启用 JavaScript 后刷新页面查看状态。</noscript>'
        '<script defer src="/maimi/download?view=check-js"></script>')


def employee_page(request, view, title, body, status=200):
    links = []
    for tab, text in EMPLOYEE_TITLES.items():
        current = ' aria-current="page"' if tab == view and status == 200 else ''
        links.append(f'<a href="/maimi/admin/?view={tab}"{current}>'
                     f'<svg aria-hidden="true" viewBox="0 0 24 24">{ICONS[tab]}</svg>{text}</a>')
    html = version_links(
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{title} · 麦米办公助手</title><link rel="stylesheet" href="/maimi/admin/assets/admin.css">'
        f'<script defer src="/maimi/web/web-idle.js"></script></head><body class="employee-view" data-tab="{escape(view)}">'
        '<nav aria-label="麦米导航"><a class="employee-brand" href="/maimi/">麦米首页</a>'
        + ''.join(links) + f'</nav><main><h1>{title}</h1>{body}</main>'
        '<footer><a href="/maimi/web/">麦米对话</a><a href="/maimi/download?view=guide">使用指南</a>'
        '<a href="/maimi/download?view=check">环境自检</a></footer></body></html>')
    return HTMLResponse(html if request.method == 'GET' else '', status_code=status,
                        headers={**HEADERS, 'Vary': 'Cookie, Accept, Sec-Fetch-Mode',
                                 'Content-Length': str(len(html.encode('utf8')))})


@router.api_route('/maimi/admin/', methods=['GET', 'HEAD'], include_in_schema=False)
def console(request: Request, view: str = ''):
    if os.getenv('MAIMI_DEPLOYMENT_MODE') != 'production-ha':
        raise HTTPException(404)
    employee = employee_identity(request)
    browser = browser_navigation(request) and (not view or view in TITLES)
    try:
        caps = capabilities(employee)
    except Exception:
        if not browser:
            raise
        return employee_page(request, view, '暂时无法核对权限',
                             '<p>请稍后刷新页面。如果仍然无法打开，请联系管理员。</p>', 503)
    if browser and view in VIEW_CAPS and not caps[VIEW_CAPS[view]]:
        panel = employee_skills(employee) if view == 'skills' else employee_monitor()
        return employee_page(request, view, EMPLOYEE_TITLES[view], panel)
    if view == 'mcp' and not any(caps.values()) and browser:
        body = (DIR / 'mcp.html').read_text('utf8')
        return employee_page(request, view, 'MCP 接入', body + '<script defer src="/maimi/admin/assets/admin.js"></script>')
    if not any(caps.values()):
        if browser:
            return employee_page(request, view, '此页仅向管理员开放',
                                 '<p>你可以查看运行看板和插件中心。如需管理权限，请联系管理员。</p>'
                                 '<p><a href="/maimi/">返回麦米首页</a></p>', 403)
        raise HTTPException(403, 'admin_access_required', headers={'Cache-Control':'no-store'})
    available = [tab for tab in TITLES
                 if tab in ('logs', 'system', 'mcp') or caps[VIEW_CAPS[tab]]]
    if view and view not in available:
        raise HTTPException(403 if view in TITLES else 404, 'admin_view_unavailable')
    selected = view or ('monitor' if caps['cluster_monitor'] else 'skills')
    links = []
    for tab in available:
        current = ' aria-current="page"' if selected == tab else ''
        links.append(f'<a href="/maimi/admin/?view={tab}#{tab}" data-tab="{tab}"{current}>'
                     f'<svg aria-hidden="true" viewBox="0 0 24 24">{ICONS[tab]}</svg>{TITLES[tab]}</a>')
    panel, prefix = section(selected)
    if selected == 'mcp' and caps['plugin_admin']:
        panel = panel.replace('<div id="mcp-center">', '<div id="mcp-center" data-grant-admin="true">')
    if selected == 'logs':
        if not caps['cluster_monitor']:
            panel = panel.replace('<option value="alerts">告警台账</option>', '').replace('<option value="events">运行日志</option>', '')
        if not caps['plugin_admin']:
            panel = panel.replace('<option value="audit">管理审计</option>', '')
    if selected == 'system':
        for key in ('MAIMI_GATEWAY_BUILD', 'MAIMI_DSH_BASELINE'):
            panel = panel.replace('@@' + key + '@@', escape(os.getenv(key, '')[:120] or '未登记'))
    html = (DIR / 'index.html').read_text('utf8')
    html = (html.replace('<!--SIDE-->', ''.join(links)).replace('@@TITLE@@', TITLES[selected])
            .replace('@@TAB@@', selected).replace('@@MONITOR@@', str(caps['cluster_monitor']).lower())
            .replace('<!--PANEL-->', panel)
            .replace('<!--PANEL_STYLE-->', f'<link rel="stylesheet" href="{prefix}app.css">' if prefix else '')
            .replace('<!--PANEL_SCRIPT-->', f'<script defer src="{prefix}app.js"></script>' if prefix else ''))
    html = version_links(html)
    return HTMLResponse(html if request.method == 'GET' else '', headers={**HEADERS, 'Content-Length': str(len(html.encode('utf8')))})


@router.api_route('/maimi/admin/assets/{name}', methods=['GET','HEAD'], include_in_schema=False)
def static(request: Request, name: str):
    types = {'admin.css': 'text/css', 'admin.js': 'text/javascript'}
    if name not in types:
        raise HTTPException(404)
    return asset_response(request, ADMIN + name, types[name], HEADERS)
