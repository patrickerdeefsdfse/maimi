"""Exercise the web renderer's sent-card controls without an employee session."""
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import subprocess
from unittest import TestCase, skipUnless

MODULE = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'worker' / 'patch-native-chat.py'))
CLIENT = os.getenv('MAIMI_TEST_CHAT_RENDERER')
NODE = shutil.which('node')


@skipUnless(NODE, 'Node.js required for DSH controls')
class SentCards(TestCase):
    def test_actions_use_exact_native_reference_and_session(self):
        source = MODULE['SENT_ACTIONS'].decode('utf-8')
        program = source + r'''
const assert=require("node:assert/strict");
const calls=[], jsx=(type,props)=>({type,props});
const react_jsx_runtime={jsx,jsxs:jsx},sessionFileAddress=(session,path)=>({session,path});
const ctx={sidebarRight:{openResource:ref=>calls.push(ref)}};
const session="session-11111111-2222-3333-4444-555555555555",digest="ab".repeat(32);
for (const ext of ["pdf","docx","xlsx","txt","zip"]) {
 const name="合成 & 1."+ext, file={name,attachmentId:"sha256:"+digest};
 const [preview,download]=maimiSentActions(ctx,session,file).props.children;
 const url=new URL(download.props.href,"https://example.test");
 const path="/state/dsh/attachments/v1/files/ab/"+digest+"/"+name;
 assert.equal(url.pathname,"/v1/personal-cloud/web/file");
 assert.equal(url.searchParams.get("session_id"),session);
 assert.equal(url.searchParams.get("path"),path);
 assert.equal(download.props.download,name);
 if(ext!=="zip"){
  assert.equal(preview.type,"button");
  preview.props.onClick({stopPropagation(){}});
  assert.deepEqual(calls.at(-1),{session,path});
 }else assert.equal(preview,null);
 assert.equal(maimiSentActions(ctx,null,file),null);
 assert.equal(maimiSentActions(ctx,session,{name}),null);
 assert.equal(maimiSentActions(ctx,session,{...file,name:"dir/file.txt"}),null);
}
assert.equal(calls.length,4);
'''
        subprocess.run([NODE, '-'], input=program.encode('utf-8'), check=True, timeout=20)

    @skipUnless(CLIENT, 'Set MAIMI_TEST_CHAT_RENDERER to a locked 0.4.0-rc.1/rc.2 Linux chat renderer')
    def test_locked_renderer_accepts_patch_and_renders_controls_only_on_sent_files(self):
        upstream = Path(CLIENT).read_bytes()
        original = hashlib.sha256(upstream).hexdigest()
        self.assertIn(original, (MODULE['RC401'], MODULE['RC402']))
        body = MODULE['render'](upstream)
        self.assertEqual(hashlib.sha256(body).hexdigest(), MODULE['SENT_RELEASES'][MODULE['RENDERERS'][original]])
        self.assertEqual(MODULE['render'](body), body)
        subprocess.run([NODE, '--check', '-'], input=body, check=True, timeout=20)
        raw = body.decode()

        def part(first, after):
            start = raw.index(first)
            return raw[start:raw.index(after, start)]

        # Invoke the exact patched node, bubble, card, and URI code. The
        # JSX runtime and sidebar are stubs, not a live DSH browser.
        program = '''
const assert=require("node:assert/strict"),opened=[];
const react={useMemo:f=>f(),useCallback:f=>f};
const jsx=(type,props)=>typeof type==="function"?type(props):({type,props});
const react_jsx_runtime={jsx,jsxs:jsx}, MessageItem_module_css_default={};
const _deepseek_ai_dsh_client_ui_primitives_client={fileExtension:()=>"txt",fileSizeText:()=>"4 B"};
const EMPTY_LABELS=[], EMPTY_TEXT_FACTS={}, MessageIconActions="actions", NS="chat";
const ctx={sidebarRight:{openResource:ref=>opened.push(ref)}};
''' + '\n'.join([
            part('const FILE_ADDRESS_PREFIX=', 'function resolveWorkingDirectory('),
            part('function contentParts(', 'function retrySeconds('),
            part('function maimiSentActions(', 'var StatsPills_module_css_default='),
            part('function UserStyleBubble(', 'function PendingSteeringBubble('),
            part('function UserMessageNodeView(', ');const ContextMessageNodeView='),
            'const slot={' + part('key:`user`,locale:NS,inject:sessionId=>({maimiActions', ',children:') + '};',
        ]) + r'''
const sid="session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee";
const entries=["a","b"].map(ch=>({type:"file",attachment:{name:"same.txt",bytes:4,attachmentId:"sha256:"+ch.repeat(64)}}));
const node={kind:"user",data:{content:entries}};
const renderFactorySlot=(name,props)=>UserContent({...props,t:x=>x});
const view=UserMessageNodeView({node,renderFactorySlot,renderSlotChain:()=>null,...slot.inject(sid)});
const cards=view.props.children[1].props.children[0].props.children;
assert.equal(cards.length,2);
for(const [index,card] of cards.entries()){
 const actions=card.props.children.at(-1);
 const [preview,download]=actions.props.children;
 preview.props.onClick({stopPropagation(){}});
 const url=new URL(download.props.href,"https://example.test");
 const path=url.searchParams.get("path");
 assert.equal(url.searchParams.get("session_id"),sid);
 assert.ok(path.includes(entries[index].attachment.attachmentId.slice(7)));
 assert.ok(opened[index].includes(sid));
 assert.ok(opened[index].endsWith(path));
}
assert.notEqual(opened[0],opened[1]);
'''
        subprocess.run([NODE, '-'], input=program.encode('utf-8'), check=True, timeout=20)
