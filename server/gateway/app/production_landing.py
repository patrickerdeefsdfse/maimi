"""Fixed production entry page; identity and metrics remain behind IAM."""
import os
import re
from html import escape
from urllib.parse import urlsplit
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
router=APIRouter()
from .portal_assets import version_links
from .plugin_admin import employee_identity, lookup_role
from .observability.cluster_monitor import monitor_readers
from .distribution import router as distribution_router, current_release, PREFIX
from .plugin_admin import router as plugin_admin_router
router.include_router(plugin_admin_router)
router.include_router(distribution_router)

def dingtalk_share(url):
    if not url or '\\' in url or any(ord(c) < 33 or ord(c) == 127 for c in url):
        return None
    try:
        target = urlsplit(url)
        if (target.scheme != 'https' or target.username is not None or target.port not in (None, 443)
                or not re.fullmatch(r'(?:[a-z0-9-]+\.)*dingtalk\.com', target.hostname or '')):
            return None
    except ValueError:
        return None
    return url

def matching_download_share(version):
    if os.getenv('MAIMI_WINDOWS_DOWNLOAD_SHARE_VERSION') == version:
        return dingtalk_share(os.getenv('MAIMI_WINDOWS_DOWNLOAD_SHARE_URL', ''))

def installer_info():
    company_file = dingtalk_share(os.getenv('MAIMI_WINDOWS_INSTALLER_SHARE_URL', ''))
    if company_file:
        # Only identify shared file versions explicitly attested by the publisher.
        version = os.getenv('MAIMI_WINDOWS_DOWNLOAD_SHARE_VERSION', '')
        verified = bool(version and matching_download_share(version) == company_file)
        release = current_release() if verified else None
        size = release[2] if release and release[0] == version else None
        return dict(url=company_file, version=version if verified else None, bytes=size, shared=True)
    release = current_release()
    if not release:
        return dict(url=None, version=None, bytes=None, shared=False)
    version, filename, size = release
    share = matching_download_share(version)
    return dict(url=share or PREFIX+filename, version=version, bytes=size, shared=bool(share))

def enabled():
    if os.getenv('MAIMI_DEPLOYMENT_MODE') != 'production-ha':
        raise HTTPException(404)

@router.api_route('/', methods=['GET','HEAD'], include_in_schema=False)
@router.api_route('/maimi', methods=['GET','HEAD'], include_in_schema=False)
@router.api_route('/maimi/', methods=['GET','HEAD'], include_in_schema=False)
def redirect():
    enabled()
    return RedirectResponse('/maimi/web/', status_code=307, headers={'Cache-Control':'no-store'})

@router.get('/v1/personal-cloud/web/navigation', include_in_schema=False)
def navigation(request: Request):
    enabled()
    employee = employee_identity(request)
    role = lookup_role(employee)['role']
    return JSONResponse({'capabilities': {'plugin_admin': role in ('manager','owner'),
        'cluster_monitor': employee in monitor_readers(os.environ)}, 'windows': installer_info()},
        headers={'Cache-Control':'private, no-store','Vary':'Cookie'})

@router.api_route('/maimi/download', methods=['GET','HEAD'], include_in_schema=False)
def download(request: Request):
    enabled()
    info = installer_info()
    metadata = ['Windows x64']
    if info['version']:
        metadata.append(escape(info['version']))
    if info['bytes']:
        metadata.append(f"{info['bytes']/1024**2:.1f} MiB")
    if info['shared']:
        metadata.append('钉钉网盘')
    action = (f'<a class="primary" href="{escape(info["url"], quote=True)}" '
              + ('target="_blank" rel="noopener noreferrer"' if info['shared'] else 'download')
              + '>下载安装包</a>') if info['url'] else '<p role="status">安装包暂未发布。</p>'
    body = version_links('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>下载 Windows 版 · 麦米</title>'
        '<link rel="stylesheet" href="/maimi/plugins/assets/workbench.css"></head>'
        '<body class="mm-entry"><main class="download-card"><span class="wordmark">MEGMEET</span>'
        '<h1>麦米办公助手</h1><p>' + ' · '.join(metadata)
        + '</p><p>桌面版支持通过本机已授权的 WPS 只读打开公司加密文档。</p>'
        + action + '<a class="back" href="/maimi/web/">返回麦米对话</a></main></body></html>')
    return HTMLResponse(body if request.method == 'GET' else '', headers={'Cache-Control':'no-store',
        'Content-Length':str(len(body.encode())), 'Referrer-Policy':'no-referrer',
        'Content-Security-Policy':"default-src 'none'; style-src 'self'; base-uri 'none'; frame-ancestors 'none'"})
