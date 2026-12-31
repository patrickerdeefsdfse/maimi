"""Fixed production entry page; identity and metrics remain behind IAM."""
import base64
import hashlib
import os
import re
from html import escape
from urllib.parse import urlsplit
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from .cosmic_entry import LANDING_HTML
router=APIRouter()
from .portal_assets import version_links
from .plugin_admin import employee_identity, lookup_role
from .observability.cluster_monitor import monitor_readers
from .distribution import router as distribution_router, current_release, PREFIX, VERSION
from .plugin_admin import router as plugin_admin_router
from .employee_self_check import help_page, router as employee_self_check_router
router.include_router(employee_self_check_router)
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

def installer_info(*, include_reference=False):
    company_file = dingtalk_share(os.getenv('MAIMI_WINDOWS_INSTALLER_SHARE_URL', ''))
    if company_file:
        # Only identify shared file versions explicitly attested by the publisher.
        version = os.getenv('MAIMI_WINDOWS_DOWNLOAD_SHARE_VERSION', '')
        verified = bool(re.fullmatch(VERSION, version) and matching_download_share(version) == company_file)
        release = current_release() if verified or include_reference else None
        size = release[2] if verified and release and release[0] == version else None
        info = dict(url=company_file, version=version if verified else None, bytes=size, shared=True)
        # The reference never selects a download URL or attests a shared file.
        if include_reference:
            info['update_version'] = release[0] if release else None
        return info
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
async def home(request: Request):
    enabled()
    # This page is identical for all employees. Never hydrate identity, model
    # grants or workspace state until the employee explicitly requests them.
    link = 'aria-disabled="true"'
    description = '知识库入口尚未配置'
    address = os.getenv('MAIMI_EW_PORTAL_URL', '').strip()
    try:
        target = urlsplit(address)
        if (target.scheme == 'https' and target.hostname and target.port in (443, None)
                and target.username is None and target.password is None
                and not target.query and not target.fragment and '\\' not in address
                and all(32 < ord(c) != 127 for c in address)):
            link = f'href="{escape(address, quote=True)}" target="_blank" rel="noopener noreferrer"'
            description = '检索企业文档与技术资料'
    except ValueError:
        pass
    body = LANDING_HTML.replace('{{knowledgeDescription}}', description).replace('{{knowledgeLink}}', link).encode()
    return HTMLResponse(body if request.method == 'GET' else b'', headers={
        'Cache-Control': 'no-store', 'Content-Length': str(len(body)),
        'Referrer-Policy': 'no-referrer', 'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; "
                                   "img-src 'self'; media-src 'self'; connect-src 'self'; "
                                   "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    })

@router.get('/v1/personal-cloud/web/navigation', include_in_schema=False)
def navigation(request: Request):
    enabled()
    employee = employee_identity(request)
    role = lookup_role(employee)['role']
    return JSONResponse({'capabilities': {'plugin_admin': role in ('manager','owner'),
        'cluster_monitor': employee in monitor_readers(os.environ)}, 'windows': installer_info()},
        headers={'Cache-Control':'private, no-store','Vary':'Cookie'})

# Keep these overrides specific to the download page. The shared workbench
# stylesheet is also loaded by the administration and sign-in flows.
_DOWNLOAD_STYLE = """
:root{color-scheme:dark}
.mm-download{background:radial-gradient(ellipse at top,#103528,#07110e 76%);color:#eefbf5}
.mm-download .download-card{background:#0e211b;border-color:#28483e;border-top-color:#46dba3;width:min(560px,calc(100% - 28px));margin:16px 0;padding:clamp(20px,4vw,32px)}
.mm-download .download-specs,.mm-download nav{border-color:#28483e}
.mm-download p,.mm-download dt,.mm-download .download-features span{color:#b7cfc4}
.mm-download .wordmark,.mm-download a:not(.primary){color:#6ce1b0}
.mm-download h1{margin-top:16px}
.mm-download .download-platform{margin-bottom:16px}
.mm-download .primary{border-radius:10px;font-weight:600;background:#52dfaa;color:#042b1d}
.mm-download .primary:hover{background:#94f3c9}
.mm-download .back{display:inline-flex;align-items:center;min-height:44px;justify-content:center}
.mm-download a:focus-visible{outline:3px solid currentColor;outline-offset:4px}
.mm-download .primary:focus-visible{outline-color:#6ce1b0}
.mm-download .download-check{background:#12392c;color:#defbef;border-color:#52dfaa}
.mm-download .install-tip{margin:0 0 16px;font-size:14px}
.mm-download .download-features{margin:18px 0}
@media(max-width:450px){.mm-download .back{margin-top:4px}}
@media(forced-colors:active){.mm-download .primary{border:1px solid LinkText}}
"""
_DOWNLOAD_HASH = base64.b64encode(hashlib.sha256(_DOWNLOAD_STYLE.encode()).digest()).decode('ascii')


@router.api_route('/maimi/download', methods=['GET','HEAD'], include_in_schema=False)
def download(request: Request):
    enabled()
    view = request.query_params.get('view') if request.scope.get('query_string') else None
    if view in {'check', 'guide', 'check-js', 'help-css'}:
        return help_page(request, view)
    info = installer_info(include_reference=True)
    source = '钉钉网盘' if info['shared'] else '公司更新服务'
    version_label = '钉钉文件版本' if info['shared'] else '安装包版本'
    version = escape(info['version']) if info['version'] else ('未核实' if info['shared'] else '待发布')
    reference = info.get('update_version')
    check = ''
    if info['shared'] and not info['bytes']:
        detail_label = '公司更新源版本'
        detail = escape(reference) if reference else '暂时无法获取'
        if not reference:
            note = '请先向管理员确认本次发布的版本，再安装钉钉文件。'
        elif info['version']:
            note = '钉钉文件与公司更新源版本不同。请先向管理员确认，再安装。'
        else:
            note = '请与上方公司更新源版本核对。版本不同或看不到版本号时，请先联系管理员。'
        check = ('<p class="download-check"><strong>安装前核对版本</strong>'
                 '在 Windows 中右键单击下载的文件，打开“属性”中的“详细信息”，查看“产品版本”。'
                 + note + '</p>')
    else:
        detail_label = '文件大小'
        detail = f"{info['bytes']/1024**2:.1f} MiB" if info['bytes'] else '待发布'
    action = (f'<a class="primary" href="{escape(info["url"], quote=True)}" '
              + ('target="_blank" rel="noopener noreferrer"' if info['shared'] else 'download')
              + '>下载安装包</a>') if info['url'] else '<p role="status">安装包暂未发布。</p>'
    tip = ('<p class="install-tip">请用当前 Windows 账号双击安装，无需选择“以管理员身份运行”。如遇权限提示或拦截，请联系 IT。</p>'
           if info['url'] else '')
    body = version_links('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>下载 Windows 版 · 麦米</title>'
        '<link rel="stylesheet" href="/maimi/plugins/assets/workbench.css"><style>' + _DOWNLOAD_STYLE + '</style></head>'
        '<body class="mm-entry mm-download"><main class="download-card"><span class="wordmark">MEGMEET</span>'
        '<h1>麦米办公助手</h1><p class="download-platform">Windows x64 · ' + source + '</p>'
        '<dl class="download-specs"><div><dt>' + version_label + '</dt><dd>' + version + '</dd></div>'
        '<div><dt>' + detail_label + '</dt><dd>' + detail + '</dd></div></dl>'
        + check + tip + action + '<a class="back" href="/maimi/web/">返回麦米对话</a>'
        + ('<p class="download-note">下载后可在安装包属性中查看产品版本，与公司发布记录核对。</p>'
           if info['url'] and not check else '')
        + '<ul class="download-features"><li><strong>本机文档</strong><span>直接添加文档，预览内容、提取文字和核对表格。</span></li>'
        '<li><strong>终端与插件</strong><span>在本机工作区运行命令，按需启用桌面插件。</span></li></ul>'
        '<nav aria-label="员工帮助"><a href="?view=guide">员工使用指南</a><a href="?view=check">环境自检</a><a href="/maimi/admin/?view=skills">插件中心</a></nav>'
        + '</main></body></html>')
    return HTMLResponse(body if request.method == 'GET' else '', headers={'Cache-Control':'no-store',
        'Content-Length':str(len(body.encode())), 'Referrer-Policy':'no-referrer',
        'Content-Security-Policy':f"default-src 'none'; style-src 'self' 'sha256-{_DOWNLOAD_HASH}'; "
                                  "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"})
