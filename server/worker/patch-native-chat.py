"""Project sales-review controls and scoped attachment actions onto pinned web clients."""

import argparse
import hashlib
from pathlib import Path


UPSTREAM_SHA256 = "eef53e82b8cd584d2f0e543a4a93395f9d90df3bba1218891bd99d07d788de5c"
RELEASE_SHA256 = "61c1664bac123ebd3227f398e9b8d7480c3fdc062cfad7ca59039a4893eef604"

RENDERERS = {
    "d8d4e6783f61f727912cf0df6cd23642040188adce3935451853ee4c95371cd2":
        "c07785f170c5a40f72f7a52c80a06bdf12986d87375ab0afaff146bdcfcbaea8",
    "06e144a1cec8444a52e6ecf34089c5d969e9e89e19f75074c6129c7ef31026ef":
        "7e7e3c3ed00a5a16bc11c87d0e281941633238920176213bbaa996d9d3b4b906",
    "e5d7810390247698b94119560f46708b095d2c3901925c7118b583634f322e7a":
        "04dbd440f34d9219c178ee02ef2021bf25c29816202cbdc7f538b94c81d04d7e",
    UPSTREAM_SHA256: RELEASE_SHA256,
    "0e4d33aef8ac8203e15a7e1c417ff21e0eff78a6501040730c47ff2c2062b501":
        "8e47ff652bad3634cfeecd7d007704f478dcd0da6efbb34845fc89d956cc38ee",
}

# Keep this projection inside AssistantMarkdown. Other message views and
# the conversation's order-card reader still receive the complete event.
PROJECTION = br'''const reviewMarker=/^[\t ]*<!-- maimi-sales-review-v1:[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12} -->[\t ]*(?:\r?\n|$)/gim;
const withoutReviewMarkers=blocks.flatMap(block=>{
  if(block.kind!=="text"||!(/<!-- maimi-sales-review-v1:/i.test(block.text)))return [block];
  const text=block.text.replace(reviewMarker,"");
  if(text===block.text)return [block];
  return text.trim()?[{...block,text}]:[];
});
if(!interrupted&&blocks.length&&!withoutReviewMarkers.length)return null;
blocks=withoutReviewMarkers;'''


# This is a web-only, digest-pinned renderer. Only actual user nodes receive
# the slot's conversation id. Never match a sent card by filename, current
# tab, or an assistant-supplied text string.
RC401 = "06e144a1cec8444a52e6ecf34089c5d969e9e89e19f75074c6129c7ef31026ef"
RC401_SENT = "874c0ac8b60714e469caa5ebcc621f4eab8ff1975c31877d965059fdb2865efe"
RC402 = "d8d4e6783f61f727912cf0df6cd23642040188adce3935451853ee4c95371cd2"
RC402_SENT = "b90a283a68a5f1c019ae51c9e69ef3a30916822a08cec89abebcf32fa153aad5"
SENT_RELEASES = {RENDERERS[RC401]: RC401_SENT, RENDERERS[RC402]: RC402_SENT}
SENT_ACTIONS = r'''function maimiSentActions(ctx,sessionId,file){
 if(typeof sessionId!=="string"||!/^(?:session-)?[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(sessionId))return null;
 const hash=/^sha256:([a-f0-9]{64})$/.exec(file?.attachmentId)?.[1],name=file?.name;
 if(!hash||typeof name!=="string"||!name||name.length>255||name==="."||name===".."||/[\\/\x00-\x1f\x7f]/.test(name))return null;
 const path="/state/dsh/attachments/v1/files/"+hash.slice(0,2)+"/"+hash+"/"+name;
 const style={color:"inherit",background:"none",border:0,padding:"2px 5px",cursor:"pointer",fontSize:12,fontWeight:500,lineHeight:"18px",whiteSpace:"nowrap",textDecoration:"underline",textUnderlineOffset:3};
 const canPreview=/\.(?:pdf|docx?|xlsx?|pptx?|txt|md|csv|png|gif|webp|jpe?g)$/i.test(name)&&typeof ctx.sidebarRight?.openResource==="function";
 return react_jsx_runtime.jsxs("span",{"data-maimi-sent-actions":true,style:{display:"flex",flexDirection:"column",flexShrink:0},children:[
  canPreview?react_jsx_runtime.jsx("button",{type:"button",style,"aria-label":"预览 "+name,onClick:event=>{event.stopPropagation();ctx.sidebarRight.openResource(sessionFileAddress(sessionId,path))},children:"预览"}):null,
  react_jsx_runtime.jsx("a",{style,"aria-label":"下载 "+name,download:name,referrerPolicy:"no-referrer",href:"/v1/personal-cloud/web/file?"+new URLSearchParams({session_id:sessionId,path}),onClick:event=>event.stopPropagation(),children:"下载"})
 ]})
}
'''.encode('utf-8')


def sent_cards(raw):
    changes = [
        (b'function UserContent({content,', SENT_ACTIONS + b'function UserContent({maimiActions,content,'),
        (b'})]})]},' + b'`file:${index}`))}),showBubble',
         b'})]}) ,maimiActions?.(attachment.file)]},' + b'`file:${index}`))}),showBubble'),
        (b'function UserStyleBubble({node,', b'function UserStyleBubble({maimiActions,node,'),
        (b'{content:prepared,loadImage,facts,interactive}', b'{maimiActions,content:prepared,loadImage,facts,interactive}'),
        (b'function UserMessageNodeView({node,', b'function UserMessageNodeView({maimiActions,node,'),
        (b'{node,renderSlotChain,content:data.content,interactive:true,',
         b'{maimiActions,node,renderSlotChain,content:data.content,interactive:true,'),
        (b'key:`user`,locale:NS,children:{"conversation.chat.user.before"',
         b'key:`user`,locale:NS,inject:sessionId=>({maimiActions:file=>maimiSentActions(ctx,sessionId,file)}),children:{"conversation.chat.user.before"'),
    ]
    for anchor, replacement in changes:
        if raw.count(anchor) != 1:
            raise ValueError("Unrecognized sent attachment renderer")
        raw = raw.replace(anchor, replacement)
    return raw


def render(raw):
    digest = hashlib.sha256(raw).hexdigest()
    if digest in SENT_RELEASES.values():
        return raw
    if digest in SENT_RELEASES:
        result = sent_cards(raw)
        if hashlib.sha256(result).hexdigest() != SENT_RELEASES[digest]:
            raise ValueError("Unexpected sent attachment controls")
        return result
    if digest in RENDERERS.values():
        return raw
    if digest not in RENDERERS:
        raise ValueError(f"Unsupported native chat SHA256 {digest}. Requalify the renderer for this DSH version.")
    start = raw.index(b"function AssistantMarkdown(")
    end = raw.index(b"const rendered=[];", start)
    region = raw[start:end]
    anchor = b"const last=blocks.length-1;"
    if region.count(anchor) != 1:
        raise ValueError("Expected exactly one block index in AssistantMarkdown")
    result = raw[:start] + region.replace(anchor, PROJECTION + anchor) + raw[end:]
    if hashlib.sha256(result).hexdigest() != RENDERERS[digest]:
        raise ValueError("Patched native chat differs from the qualified release")
    return render(result) if RENDERERS[digest] in SENT_RELEASES else result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = render(args.input.read_bytes())
    if not args.output.exists() or args.output.read_bytes() != result:
        with args.output.open("xb") as output:
            output.write(result)
    print(hashlib.sha256(result).hexdigest())


if __name__ == "__main__":
    main()
