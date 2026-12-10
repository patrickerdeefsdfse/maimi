"""Role-scoped gateway workbench. Its views use the existing, separately gated APIs."""
import os
from html import escape
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from .observability.cluster_monitor import ASSETS as MONITOR_DIR, monitor_readers
from .plugin_admin import ASSETS as PLUGIN_DIR, employee_identity, lookup_role
from .portal_assets import ADMIN, MONITOR, PLUGIN, asset_response, version_links

router = APIRouter()
DIR = Path(__file__).with_name('admin_assets')
HEADERS = {
    'Cache-Control': 'private, no-store',
    'Vary': 'Cookie',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'same-origin',
    'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
}
TITLES = {'monitor': '运行监控', 'logs': '日志与告警', 'skills': '技能与权限', 'system': '系统与版本'}
ICONS = {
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
    if view not in ('monitor', 'skills'):
        return (DIR / (view + '.html')).read_text('utf8'), ''
    return existing_panel(view)


@router.api_route('/maimi/admin/', methods=['GET', 'HEAD'], include_in_schema=False)
def console(request: Request, view: str = ''):
    if os.getenv('MAIMI_DEPLOYMENT_MODE') != 'production-ha':
        raise HTTPException(404)
    caps = capabilities(employee_identity(request))
    if not any(caps.values()):
        raise HTTPException(403, 'admin_access_required', headers={'Cache-Control':'no-store'})
    available = [tab for tab in TITLES
                 if tab in ('logs', 'system') or caps['plugin_admin' if tab == 'skills' else 'cluster_monitor']]
    if view and view not in available:
        raise HTTPException(403 if view in TITLES else 404, 'admin_view_unavailable')
    selected = view or ('monitor' if caps['cluster_monitor'] else 'skills')
    links = []
    for tab in available:
        current = ' aria-current="page"' if selected == tab else ''
        links.append(f'<a href="/maimi/admin/?view={tab}#{tab}" data-tab="{tab}"{current}>'
                     f'<svg aria-hidden="true" viewBox="0 0 24 24">{ICONS[tab]}</svg>{TITLES[tab]}</a>')
    panel, prefix = section(selected)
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
