"""Brand only the fixed browser shell, never stored content or model identifiers."""
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import re

from fastapi.responses import JSONResponse, Response

LABEL = '麦格米特 MEGMEET'
ICON = '/maimi/web/cosmos/17432e1a34777091a186-maimi.png'
ICON_SIZES = {'/apple-touch-icon.png': 180, '/icon-192.png': 192, '/icon-512.png': 512,
              '/icon-maskable-512.png': 512, '/favicon-dark.svg': 96, '/favicon.svg': 96}
PRIVATE = {'Cache-Control': 'private, no-cache', 'Vary': 'Cookie',
           'X-Content-Type-Options': 'nosniff'}

# The native application resets the document title when changing panels.
# Only replace its fixed suffix. A session title is user data.
CHROME = r"""<script>(()=>{
 const label = '麦格米特 MEGMEET';
 const title = document.querySelector('title');
 const refresh = () => {
   const value = document.title;
   const next = value.replace(/(^| — )DeepSeek Harness$/i, '$1'+label);
   if(next !== value) document.title=next;
 };
 if(title) new MutationObserver(refresh).observe(title,{childList:true,characterData:true,subtree:true});
 refresh();
 // Watch only the model picker labels and settings chrome when those controls appear.
 // Keep native data attributes, the selected model, and all message text intact.
 const controls = '[data-model-id][data-provider-id], [data-slot="sidebar.brand.name"], [data-slot="settings.about"], :is(dialog,[role="dialog"]) h2[tabindex="-1"]';
 const content = '[data-chat-flow],[data-chat-flow-kind],[data-message-row],[data-message-content],[contenteditable],pre,code,textarea';
 // Recognize the informational notice independent of the upstream version.
 // Leave any changed workflow (especially forms and consent dialogs) untouched.
 function introduction(heading) {
   const dialog=heading.closest('[role="dialog"],dialog');
   const original=heading.textContent;
   if(!dialog || !['预览版说明','Preview Notice'].includes(original))return;
   if(dialog.querySelector('input,select,textarea,a,form,[contenteditable]'))return;
   const actions=dialog.querySelectorAll('button');
   if(actions.length!==1 || actions[0].textContent.trim()!==(original==='预览版说明'?'继续':'Continue'))return;
   const paragraphs=heading.nextElementSibling?.querySelectorAll('div > p');
   if(paragraphs?.length!==2 || !/^DeepSeek Harness\b/.test(paragraphs[0].textContent)
       || Array.from(paragraphs).some(p=>p.childElementCount))return;
   dialog.dataset.maimiWelcome='true';
   if(original==='预览版说明'){
     heading.textContent='欢迎使用麦米办公助手';
     paragraphs[0].textContent='在对话框中输入问题，或上传文件开始处理。点击「技能」可以查看你有权使用的企业功能。';
     paragraphs[1].textContent='麦格米特 MEGMEET 的办公助手仍在持续改进，功能和插件接口可能调整。提交订单或使用生成的文件前，请先核对关键信息。';
   }else if(original==='Preview Notice'){
     heading.textContent='Welcome to MEGMEET';
     paragraphs[0].textContent='Ask a question, upload a file or choose an available skill to get started.';
     paragraphs[1].textContent='Features and plugin APIs are still evolving. Review important details before submitting orders or using generated files.';
   }else return;
   if(dialog.getAttribute('aria-label')===original)dialog.setAttribute('aria-label',heading.textContent);
 }
 function display(node) {
   if (node.closest(content)) return;
   if(node.tagName==='H2')return introduction(node);
   const text = document.createTreeWalker(node,NodeFilter.SHOW_TEXT);
   while(text.nextNode()){
     const n = text.currentNode;
     const next = n.data.replace(/^(\s*)DeepSeek(?: Harness)?(\s*)$/i,'$1'+label+'$2')
       .replace(/^(\s*)DeepSeek[- ]+(?=v?\d|[Rr]\d)/i,'$1MEGMEET ');
     if(n.data !== next) n.data=next;
   }
 }
 function start(){
   const checked=new WeakSet();
   const bind = element => {
     if(checked.has(element))return;
     checked.add(element);
     display(element);
     if(element.tagName==='H2')return;
     new MutationObserver(()=>display(element)).observe(element,{childList:true,subtree:true,characterData:true});
   };
   document.querySelectorAll(controls).forEach(bind);
   new MutationObserver(changes=>{
     for(const event of changes){
       if(!event.addedNodes.length || event.target.closest(content))continue;
       for(const node of event.addedNodes){
         if(node.nodeType!==1 || !node.isConnected || node.matches(content))continue;
         if(node.matches(controls))bind(node);
         else if(node.childElementCount)node.querySelectorAll(controls).forEach(bind);
       }
     }
   }).observe(document.body,{childList:true,subtree:true});
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});
 else start();
})();</script>"""


def chat_document(html):
    head, sep, body = html.partition('</head>')
    head = re.sub(r'<title>\s*DeepSeek Harness\s*</title>', '<title>'+LABEL+'</title>', head, flags=re.I)
    head = head.replace('name="apple-mobile-web-app-title" content="DSH"',
                        'name="apple-mobile-web-app-title" content="麦米办公助手"')
    head = head.replace('background-color:#fff;--dsh-boot-bg:#fff', 'background-color:#eef6ed;--dsh-boot-bg:#eef6ed')
    head = re.sub(r'<link rel="(?:apple-touch-icon|icon)"[^>]*>', '', head)
    head += ('<meta name="theme-color" content="#eef6ed">'
             '<link rel="icon" type="image/png" href="'+ICON+'">'
             '<link rel="apple-touch-icon" href="/apple-touch-icon.png?v=mm1">'+CHROME)
    return head + sep + body


def manifest_response():
    return JSONResponse({'name': LABEL+' · 麦米办公助手', 'short_name': '麦米办公助手',
        'id': '/', 'start_url': '/maimi/web/', 'scope': '/', 'display': 'standalone', 'background_color': '#eef6ed',
        'theme_color': '#eef6ed', 'icons': [
            {'src': path[1:]+'?v=mm1', 'sizes': f'{size}x{size}', 'type': 'image/png',
             'purpose': 'maskable' if 'maskable' in path else 'any'}
            for path, size in ICON_SIZES.items() if path.startswith('/icon-')]},
        media_type='application/manifest+json', headers=PRIVATE)


@lru_cache(maxsize=4)
def _png(size):
    # The installation icon uses the corporate M. No native worker or employee file is needed.
    from PIL import Image
    with Image.open(Path(__file__).with_name('portal_theme') / 'logo.png', formats=('PNG',)) as image:
        result = BytesIO()
        image.convert('RGBA').resize((size, size), Image.Resampling.LANCZOS).save(result, format='PNG')
        return result.getvalue()


def icon_response(request):
    data = _png(ICON_SIZES[request.scope['path']])
    return Response(b'' if request.method == 'HEAD' else data, media_type='image/png',
                    headers={**PRIVATE, 'Content-Length': str(len(data))})
