"""Small signed-out entry page and immutable representations of fixed browser programs."""
import base64
import gzip
import hashlib
from functools import lru_cache
from fastapi.responses import HTMLResponse, Response
from .portal_assets import accepts_gzip

LOGIN = '/v1/iam/login?return_to=%2Fmaimi%2Fweb%2F'
# Share the per-tab guard with the existing recovery/expired-session flow.
_AUTO = """(()=>{try {
  const key='megmeet.web.iam-attempt.v1', raw=sessionStorage.getItem(key), now=Date.now();
  if(raw!==null && Number.isFinite(Number(raw)) && now-Number(raw)<120000)return;
  sessionStorage.setItem(key,String(now));
  if(sessionStorage.getItem(key)===String(now))location.replace('/v1/iam/login?return_to=%2Fmaimi%2Fweb%2F');
}catch{}})();"""
_STYLE = """*{box-sizing:border-box}
html{color-scheme:dark;--page:#191d20;--panel:#22272a;--ink:#edf3f3;--muted:#b3bdbf;--line:#3c4548;--accent:#59dfbe;--solid:#37d5af;--on:#07110e;--halo:#19584c4d}
html:has(input:checked){color-scheme:light;--page:#fff;--panel:#fff;--ink:#192625;--muted:#51615f;--line:#dbe3e2;--accent:#006c57;--solid:#00775f;--on:#fff;--halo:#b8eee34d}
body{margin:0;background:radial-gradient(ellipse 65% 55% at 50% 40%,var(--halo),transparent),var(--page);color:var(--ink);font:16px/1.65 "Segoe UI Variable","Microsoft YaHei UI",sans-serif;min-height:100vh;min-height:100svh;display:grid;place-items:center}
main{width:min(calc(100% - 32px),28rem);margin:16px 0;padding:clamp(22px,6vw,36px);background:var(--panel);border:1px solid var(--line);border-radius:20px;box-shadow:0 12px 40px -16px #08121026}
header{display:flex;align-items:center;justify-content:space-between;gap:10px}
strong{color:var(--accent);font:800 18px "Segoe UI",sans-serif;letter-spacing:.07em}
label{display:none;align-items:center;gap:6px;font-size:13px;min-height:40px;color:var(--muted);cursor:pointer}
@supports selector(html:has(input:checked)){label{display:flex}}
input{accent-color:var(--solid);margin:0;width:16px;height:16px;cursor:pointer}
@media(forced-colors:none){
 input{appearance:none;width:32px;height:18px;border:1px solid var(--muted);border-radius:10px;background:radial-gradient(circle at 8px 50%,var(--muted) 5px,transparent 6px)}
 input:checked{background:radial-gradient(circle at 22px 50%,var(--on) 5px,transparent 6px),var(--solid);border-color:var(--solid)}
}
h1{font-size:clamp(1.38rem,6vw,1.7rem);margin:.6em 0 .25em;letter-spacing:.02em}
p{margin:.4em 0 1.5em;color:var(--muted);font-size:15px;text-wrap:pretty}
a{display:block;text-align:center;color:var(--on);background:var(--solid);border-radius:10px;padding:11px;font-weight:600;text-decoration:none}
a:hover{filter:brightness(.94)}
:focus-visible{outline:3px solid var(--accent);outline-offset:4px}
@media(forced-colors:active){a{border:1px solid LinkText}}"""

def _csp_hash(text):
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"

@lru_cache(maxsize=2)
def _signed_out_view(auto):
    script='<script>'+_AUTO+'</script>' if auto else ''
    title='正在进入麦米' if auto else '登录麦米办公助手'
    msg='正在连接公司登录页。若未跳转，请点击下方按钮。' if auto else '通过公司账号进入个人工作区。'
    # Keep the manual fallback script-free. The CSS checkbox affects this document only.
    html=('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'+script
          +'<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="dark">'
          +'<title>'+title+'</title><style>'+_STYLE+'</style></head><body><main>'
          +'<header><strong>MEGMEET</strong><label><input type="checkbox" role="switch">白色背景</label></header><h1>'+title+'</h1><p>'+msg
          +'</p><a href="'+LOGIN+'">通过公司账号登录</a></main></body></html>')
    policy=("default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
            +"style-src "+_csp_hash(_STYLE)+"; script-src "+(_csp_hash(_AUTO) if auto else "'none'"))
    return html,policy

def signed_out_view(auto, headers):
    html,policy=_signed_out_view(auto)
    return HTMLResponse(html,headers={**headers,'Content-Security-Policy':policy})

@lru_cache(maxsize=5)
def _program(text):
    raw=text.encode()
    return hashlib.sha256(raw).hexdigest()[:24],raw,gzip.compress(raw,compresslevel=4,mtime=0)

def program_url(name,text):
    return '/maimi/web/'+name+'.js?v='+_program(text)[0]

def program_response(request,text,headers):
    version,raw,zipped=_program(text)
    headers=dict(headers)
    if list(request.query_params.multi_items())==[('v',version)]:
        headers={k:v for k,v in headers.items() if k.lower() not in ('cache-control','pragma')}
        headers['Cache-Control']='private, max-age=31536000, immutable'
    headers['Vary']='Accept-Encoding'
    if not request.headers.get('range') and accepts_gzip(request.headers.get('accept-encoding','')):
        headers['Content-Encoding']='gzip'
        raw=zipped
    headers['Content-Length'] = str(len(raw))
    return Response(b'' if request.method == 'HEAD' else raw,media_type='text/javascript',headers=headers)
