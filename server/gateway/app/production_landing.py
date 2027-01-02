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
    # Warm the fixed bootstrap and its CSS/JS only. Never request login, models, or
    # workspace admission until the employee actually enters the web app.
    if request.headers.get('save-data', '').lower() != 'on':
        from .personal_cloud_web import ENTRY_PROGRAM_URL
        from .cosmic_entry import WAITING_URLS
        urls = (ENTRY_PROGRAM_URL, WAITING_URLS['waiting.css'], WAITING_URLS['waiting.js'])
        hint = ''.join('<link rel="prefetch" fetchpriority="low" href="' + url + '">' for url in urls)
        body = body.replace(b'</head>', hint.encode() + b'</head>', 1)
    else:
        body = re.sub(rb'<link rel="preload" as="image" [^>]*>', b'', body, count=1)
    return HTMLResponse(body if request.method == 'GET' else b'', headers={
        'Cache-Control': 'no-store', 'Content-Length': str(len(body)), 'Vary': 'Save-Data',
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
:root{color-scheme:dark;--page:#191d20;--panel:#22272a;--ink:#edf3f3;--muted:#b3bdbf;--line:#3c4548;--accent:#59dfbe;--solid:#37d5af;--on:#07110e;--halo:#19584c40;--warn:#ffc69b;--alert:#3b2e25}
:root:has(input:checked){color-scheme:light;--page:#fff;--panel:#fff;--ink:#192625;--muted:#51615f;--line:#dbe3e2;--accent:#006c57;--solid:#00775f;--on:#fff;--halo:#b8eee34d;--warn:#853a0c;--alert:#fff3ea}
.mm-download{display:flex;flex-direction:column;min-height:100svh;background:radial-gradient(ellipse 65% 55% at 50% 40%,var(--halo),transparent),var(--page);color:var(--ink)}
.mm-download header{display:flex;align-items:center;gap:20px;min-height:68px;width:min(90%,1180px);font-size:14px}
.mm-download a{display:inline-flex;align-items:center;justify-content:center;min-height:44px;text-decoration:none}
.mm-download .wordmark{margin-right:auto;font:800 18px "Segoe UI",sans-serif;letter-spacing:.07em}
.mm-download label{display:none;align-items:center;gap:6px;font-size:13px;min-height:44px;color:var(--muted);cursor:pointer}
@supports selector(:root:has(input:checked)){.mm-download label{display:flex}}
.mm-download input{accent-color:var(--solid);width:16px;height:16px;margin:0;cursor:pointer}
@media(forced-colors:none){
 .mm-download input{appearance:none;width:32px;height:18px;border:1px solid var(--muted);border-radius:10px;background:radial-gradient(circle at 8px 50%,var(--muted) 5px,transparent 6px)}
 .mm-download input:checked{background:radial-gradient(circle at 22px 50%,var(--on) 5px,transparent 6px),var(--solid);border-color:var(--solid)}
}
.mm-download .download-card{background:var(--panel);border:1px solid var(--line);width:min(600px,calc(100% - 32px));margin:clamp(16px,5vh,55px) auto;padding:clamp(20px,4vw,36px);box-shadow:0 16px 45px -20px #08121030}
.mm-download .download-specs,.mm-download nav{border-color:var(--line)}
.mm-download p,.mm-download dt,.mm-download .download-features span{color:var(--muted)}
.mm-download a:not(.primary){color:var(--accent)}
.mm-download header a:not(.wordmark){color:var(--ink)}
.mm-download a:not(.primary):hover{text-decoration:underline;text-underline-offset:4px}
.mm-download h1{margin:0;font-size:clamp(23px,3vw,30px);letter-spacing:.02em}
.mm-download .download-platform{margin:4px 0 20px}
.mm-download .art{float:right;width:30%;max-width:150px;color:var(--accent);pointer-events:none}
.mm-download .download-specs{clear:both}
.mm-download .download-specs dd{font-size:17px}
.mm-download .primary{border-radius:10px;padding:11px 22px;font-weight:600;background:var(--solid);color:var(--on)}
.mm-download .primary:hover{filter:brightness(.94)}
.mm-download .back{margin-left:16px}
.mm-download :focus-visible{outline:3px solid var(--accent);outline-offset:4px}
.mm-download .download-check{background:var(--alert);color:var(--warn);border-color:var(--warn);border-radius:8px}
.mm-download .install-tip{margin:0 0 16px;font-size:14px;line-height:1.75}
.mm-download .download-features{margin:22px 0}
.mm-download nav{padding-top:12px}
@media(max-width:500px){
 .mm-download header{width:calc(100% - 32px);gap:12px;min-height:60px}
 .mm-download .wordmark{font-size:16px}
 .mm-download .download-card{margin:10px auto 24px}
 .mm-download .back{margin:4px 0 0}
 .mm-download nav{font-size:14px}
 .mm-download .art{display:none}
}
@media(max-width:360px){.mm-download header{gap:8px;font-size:13px}}
@media(forced-colors:active){.mm-download .primary{border:1px solid LinkText}.mm-download .art{display:none}}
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
        '<body class="mm-entry mm-download"><header><a class="wordmark" href="/maimi/" aria-label="麦格米特 · 麦米首页">MEGMEET</a>'
        '<a href="/maimi/">返回首页</a><label><input type="checkbox" role="switch">白色背景</label></header>'
        '<main class="download-card">'
        '<svg class="art" aria-hidden="true" viewBox="0 0 160 66" fill="none" stroke="currentColor">'
        '<ellipse cx="80" cy="33" rx="73" ry="15" transform="rotate(-12 80 33)" opacity=".48"/>'
        '<ellipse cx="80" cy="33" rx="54" ry="25" transform="rotate(-8 80 33)" opacity=".5" stroke-dasharray="2 4"/>'
        '<circle cx="80" cy="33" r="24" fill="var(--panel)"/>'
        '<path d="M80 20v18m-8-8 8 8 8-8m-19 10v5h22v-5" stroke-linecap="round" stroke-linejoin="round" stroke-width="2.4"/>'
        '<path d="M38 18h10m-5-5v10m80 22h8m-4-4v8"/><circle cx="22" cy="54" r="2.5" fill="#ff925b" stroke="none"/></svg>'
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
