"""Owner-bound EW review pages. Only a browser confirmation can claim a durable write."""
import asyncio
from contextlib import contextmanager
import hashlib
import html
import json
import re
import threading
import time
from urllib.parse import parse_qsl
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.routing import APIRoute
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error as DatabaseError

from . import ew_credentials as settings
from . import ew_kb_write as upstream
from .ew_access import AUTHORING
from .history_store import _connect

class ReviewRoute(APIRoute):
    def get_route_handler(self):
        route = super().get_route_handler()
        async def guarded(request):
            from .enterprise_connectors import ConnectorFailure
            try:
                return await route(request)
            except ConnectorFailure as err:
                raise HTTPException(err.status,err.code,headers=settings.HEADERS) from None
        return guarded


router = APIRouter(route_class=ReviewRoute)
INDEX = "/v1/connectors/ew/reviews"
DETAIL = "/v1/connectors/ew/review/"
TTL = 1800
LIMIT = 32
CLAIM_SLOTS = threading.BoundedSemaphore(2)
CLAIM_WAIT = 12
SKILL = "enterprise-knowledge"  # Binding namespace, never the write entitlement.
LABELS = {"basic_document":"新建文档", "blueprint":"解析并写入知识库", "insert_rows":"新增数据行"}
STATUS = {"pending":"待本人确认", "submitting":"已发送或正在提交，等待核对，请勿重复提交",
          "unknown":"结果待核对，请到 EW 确认", "completed":"EW 已返回成功回执", "rejected":"EW 写入未完成"}


def hashed(value):
    return hashlib.sha256(value.encode()).hexdigest()


def stable(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


@contextmanager
def _receipt_connection(op):
    if op != "claim":
        with _connect() as conn:
            yield conn
        return
    # remote_apply can still be waiting after the local commit. Keep those
    # sessions off the shared query pool. A timed-out caller must not release
    # this slot while its DB thread still owns the connection.
    from .db_pool import dedicated
    if not CLAIM_SLOTS.acquire(blocking=False):
        raise TimeoutError("ew_receipt_busy")
    try:
        uncertain = False
        def notice(diag):
            nonlocal uncertain
            if diag.sqlstate in ("57014", "57P01"):
                uncertain = True
        with dedicated() as conn:
            conn.add_notice_handler(notice)
            conn.execute("""
                SELECT set_config(name, CASE name WHEN 'statement_timeout' THEN '8s' ELSE '2s' END, true)
                FROM pg_settings WHERE name IN ('statement_timeout','lock_timeout')
                  AND (setting::bigint=0 OR setting::bigint >
                       CASE name WHEN 'statement_timeout' THEN 8000 ELSE 2000 END)
            """)
            yield conn
        if uncertain:
            raise TimeoutError("ew_claim_unconfirmed")
    finally:
        CLAIM_SLOTS.release()


def receipts(op, owner, value=None, *, job=None, draft=None, action=None, attempt=None,
             state=None, outcome=None):
    table = "platform.ew_knowledge_write_receipts"
    visible_state = "CASE WHEN state='submitting' AND changed_at<now()-interval '3 minutes' THEN 'unknown' ELSE state END AS state"
    with _receipt_connection(op) as db, db.cursor() as cur:
        if op == "recent":
            cur.execute(f"SELECT draft_id,action_code,{visible_state} FROM {table} WHERE owner_hash=%s ORDER BY changed_at DESC LIMIT %s",(owner,LIMIT))
            return cur.fetchall()
        if op in {"id","job"}:
            column = "draft_id" if op=="id" else "content_hash"
            cur.execute(f"SELECT draft_id,{visible_state},attempt,action_code,outcome FROM {table} WHERE owner_hash=%s AND {column}=%s",(owner,value))
            return cur.fetchone()
        if op == "claim":
            # The upstream write starts only after the unique claim transaction returns.
            # Preserve the claim across failover when synchronous replication is configured.
            cur.execute("SET LOCAL synchronous_commit='remote_apply'")
            if attempt == 0:
                cur.execute(f"""INSERT INTO {table}(owner_hash,content_hash,draft_id,action_code,state,attempt)
                    VALUES(%s,%s,%s,%s,'submitting',1) ON CONFLICT DO NOTHING""",(owner,job,draft,action))
            else:
                cur.execute(f"""UPDATE {table} SET state='submitting',attempt=attempt+1,outcome=NULL,changed_at=now()
                    WHERE owner_hash=%s AND content_hash=%s AND draft_id=%s AND state='rejected' AND attempt=%s""",
                    (owner,job,draft,attempt))
            return cur.rowcount == 1
        if op == "finish":
            cur.execute(f"""UPDATE {table} SET state=%s,outcome=%s,changed_at=now() WHERE
                owner_hash=%s AND draft_id=%s AND state='submitting' AND attempt=%s""",(state,outcome,owner,draft,attempt))
            if cur.rowcount != 1:
                raise RuntimeError("ew_receipt_transition_lost")
            return
        raise ValueError("invalid receipt operation")


async def ledger(op, owner, *args, **kwargs):
    try:
        async with asyncio.timeout(CLAIM_WAIT if op=="claim" else 15):
            return await asyncio.to_thread(receipts, op, hashed(owner), *args, **kwargs)
    except (TimeoutError, DatabaseError):
        # A late commit must never trigger a second upstream write.
        detail = ("写入回执暂未确认，请先到 EW 核对，避免重复提交。" if op in {"claim","finish"}
                  else "写入记录暂时不可用，请稍后再查看。")
        raise HTTPException(503,detail,headers=settings.HEADERS) from None


class Drafts:
    def __init__(self, store, owner):
        self.store = store
        self.owner = owner
        self.index = store.key("ew-kb-index", owner, "index")

    def key(self, draft):
        return self.store.key("ew-kb-review", self.owner, str(draft))

    async def load(self, draft):
        return await self.store.redis.get(self.key(draft))

    async def put(self, draft, sealed, previous=None):
        script = """
            local now=tonumber(redis.call('TIME')[1])
            local ids=cjson.decode(redis.call('GET',KEYS[2]) or '{}')
            local count=0
            for id,expires in pairs(ids) do
                if expires<=now then ids[id]=nil else count=count+1 end
            end
            local old=redis.call('GET',KEYS[1])
            if old and old~=ARGV[5] then return 1 end
            if not old and count>=tonumber(ARGV[3]) then return 0 end
            redis.call('SET',KEYS[1],ARGV[1],'EX',ARGV[2])
            ids[ARGV[4]]=now+tonumber(ARGV[2])
            redis.call('SET',KEYS[2],cjson.encode(ids),'EX',ARGV[2])
            return 1
        """
        if not await self.store.redis.eval(script,2,self.key(draft),self.index,sealed,TTL,LIMIT,str(draft),previous or ""):
            raise HTTPException(429,"待确认的知识库草稿已满，请稍后再试。")

    async def ids(self):
        ids=json.loads(await self.store.redis.get(self.index) or "{}")
        now=time.time()
        return [i for i,expires in sorted(ids.items(),key=lambda pair:pair[1],reverse=True) if expires>now][:LIMIT]


async def prepare_draft(actor, svc, action, payload, *, request_id=None):
    from .enterprise_connectors import owner_of
    owner = owner_of(actor)
    await svc.require_readonly_access(actor, AUTHORING)
    # Do not persist an orphan draft when a review link cannot be issued.
    review_list_url = settings.company_link(INDEX)
    binding = await svc.store.ew_binding(owner,SKILL)
    if not binding:
        raise HTTPException(409,"请先在麦米绑定自己的知识库密钥。")
    try:
        clean = upstream.validate_draft(action,payload)
    except upstream.KbWriteFailure as err:
        raise HTTPException(err.status,err.message) from None
    job = hashed(stable([action,clean]))
    bound = settings.fingerprint(binding)
    draft = str(UUID(bytes=bytes.fromhex(hashed(stable([owner,bound,job,str(request_id or "")])))[:16],version=4))
    row = await ledger("job",owner,job)
    state = row["state"] if row else "pending"
    if row:
        draft=str(row["draft_id"])
    if state in {"pending","rejected"}:
        sealed=svc.seal(owner,{"purpose":"ew-kb-draft","id":draft,"action":action,"payload":clean,"job":job,"binding":bound})
        drafts = Drafts(svc.store,owner)
        previous = await drafts.load(draft) if state=="rejected" else None
        if previous and svc.unseal(owner,previous).get("binding")==bound:
            previous=None
        await drafts.put(draft,sealed,previous)
    return {"status":"needs_confirmation" if state in {"pending","rejected"} else state,
            "draft_id":draft,"review_url":settings.company_link(DETAIL+draft),"review_list_url":review_list_url}


def response(title, content, status_code=200):
    return HTMLResponse('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        +'<title>'+html.escape(title)+' · 麦米</title><style>'+settings.STYLE
        +' pre{white-space:pre-wrap;overflow-wrap:anywhere;max-width:100%}section li{margin:.5rem 0}</style>'
        +'<main><h1>'+html.escape(title)+'</h1>'+content+'</main></html>',
        status_code=status_code,headers=settings.HEADERS)


def print_safe(value):
    return "<pre>"+html.escape(json.dumps(value,ensure_ascii=False,indent=2))+"</pre>"


def review_content(action, payload):
    code=html.escape(payload["code"])
    if action!="basic_document":
        return f"<p>目标知识库 <strong>{code}</strong></p>"+print_safe(payload)
    fields={"doc_title":"文档标题", "content":"正文", "file_type":"文件类型", "remark":"备注"}
    parts=[f"<p>目标知识库 <strong>{code}</strong></p>"]
    for key,label in fields.items():
        if key in payload:
            parts.append(f"<p>{label}</p><pre>{html.escape(payload[key])}</pre>")
    return "".join(parts)


async def content_for(owner, svc, draft):
    raw=await Drafts(svc.store,owner).load(draft)
    if not raw:
        return None,None
    content=svc.unseal(owner,raw)
    if not isinstance(content,dict) or content.get("purpose") != "ew-kb-draft" or content.get("id") != draft:
        raise HTTPException(409,"草稿内容有变化，请重新打开。")
    return raw,content


@router.get("/ew/reviews",include_in_schema=False)
async def review_list(request: Request):
    from .enterprise_connectors import service
    actor=await settings.browser_actor(request)
    svc=service()
    owner=actor.user_no
    durable=await ledger("recent",owner)
    entries={str(r["draft_id"]):(r["action_code"],r["state"],str(r["draft_id"])[:8]) for r in durable}
    for draft in await Drafts(svc.store,owner).ids():
        try:
            _,content=await content_for(owner,svc,draft)
        except Exception:
            continue
        if content:
            payload=content["payload"]
            brief=payload["code"]+" · "+payload.get("doc_title",payload.get("table",draft[:8]))[:90]
            state=entries[draft][1] if draft in entries else "pending"
            entries[draft]=(content["action"],state,brief)
    body=[]
    for draft,(action,state,brief) in entries.items():
        body.append(f'<li><a href="{DETAIL}{UUID(draft)}">{LABELS[action]} · {html.escape(brief)}</a> · {STATUS[state]}</li>')
    return response("我的知识库写入记录",("<ul>"+"".join(body)+"</ul>") if body else "<p>当前没有待确认草稿或写入记录。</p>")


@router.get("/ew/review/{draft_id}",include_in_schema=False)
async def review_detail(request: Request, draft_id: UUID):
    from .enterprise_connectors import service
    actor=await settings.browser_actor(request)
    owner,svc,draft=actor.user_no,service(),str(draft_id)
    raw,content=await content_for(owner,svc,draft)
    row=await ledger("id",owner,draft)
    if not content and not row:
        raise HTTPException(404,"草稿不存在或已过期。")
    action=row["action_code"] if row else content["action"]
    state=row["state"] if row else "pending"
    body=f'<p>{STATUS[state]}</p>'
    if row and row.get("outcome"):
        body+=print_safe(svc.unseal(owner,row["outcome"]))
    if content:
        body+='<section><h2>本次提交的完整内容</h2>'+review_content(action,content["payload"])+'</section>'
    if state in {"pending","rejected"} and content:
        binding=await svc.store.ew_binding(owner,SKILL)
        if settings.fingerprint(binding)==content["binding"]:
            await svc.require_readonly_access(actor, AUTHORING)
            token=svc.seal(owner,{"purpose":"ew-kb-confirm","draft":draft,"revision":settings.fingerprint(raw),
                "session":settings.fingerprint(actor.auth_session_id),"attempt":row["attempt"] if row else 0})
            body+=(f'<form method="post" action="{DETAIL}{draft}"><input type="hidden" name="revision" value="{token}">')
            if action=="blueprint":
                body+='<label>本知识库的解析令牌<input name="parse_token" type="password" autocomplete="off" required minlength="64" maxlength="64"></label>'
            body+='<button type="submit" name="decision" value="confirm">确认写入 EW</button></form>'
        else:body+='<p>个人密钥已经更换，请在麦米重新准备草稿。</p>'
    return response(LABELS[action],body+f'<p><a href="{INDEX}">返回我的写入记录</a></p>')


async def form_values(request):
    if request.url.query or request.headers.get("content-type","").split(";",1)[0].lower()!="application/x-www-form-urlencoded":
        raise HTTPException(400,"提交格式有误。")
    buf=bytearray()
    async for chunk in request.stream():
        if len(buf)+len(chunk)>4096:raise HTTPException(413,"提交内容过长。")
        buf.extend(chunk)
    try:
        parts=parse_qsl(buf.decode("ascii"),keep_blank_values=True,strict_parsing=True,max_num_fields=3,errors="strict")
        form=dict(parts)
        if (len(parts)!=len(form) or not {"decision","revision"}<=form.keys()<= {"decision","revision","parse_token"}
                or form["decision"]!="confirm" or len(form["revision"])>2048):
            raise ValueError()
    except (UnicodeError,ValueError):
        raise HTTPException(400,"提交格式有误。") from None
    return form


@router.post("/ew/review/{draft_id}",include_in_schema=False)
async def confirm(request: Request, draft_id: UUID):
    from .enterprise_connectors import service
    actor=await settings.browser_actor(request)
    owner,svc,draft=actor.user_no,service(),str(draft_id)
    form=await form_values(request)
    raw,content=await content_for(owner,svc,draft)
    redirect=RedirectResponse(DETAIL+draft,status_code=303,headers=settings.HEADERS)
    if not raw:raise HTTPException(410,"草稿已过期，请查看我的写入记录。")
    proof=svc.unseal(owner,form["revision"])
    if (not isinstance(proof,dict) or proof.get("purpose")!="ew-kb-confirm" or proof.get("draft")!=draft
            or proof.get("revision")!=settings.fingerprint(raw) or proof.get("session")!=settings.fingerprint(actor.auth_session_id)
            or type(proof.get("attempt")) is not int):
        raise HTTPException(409,"确认页面已经变更，请重新打开。")
    await svc.require_readonly_access(actor, AUTHORING)
    binding=await svc.store.ew_binding(owner,SKILL)
    if not binding or settings.fingerprint(binding)!=content["binding"]:
        raise HTTPException(409,"个人密钥已经更换，请重新准备草稿。")
    parse_binding=None
    if content["action"]=="blueprint":
        token=form.get("parse_token","")
        if not re.fullmatch(r"[0-9A-Fa-f]{64}",token):
            raise HTTPException(400,"请输入本知识库有效的 64 位解析令牌。")
        parse_binding=svc.seal(owner,{"purpose":"ew-kb-parse","connector":SKILL,"code":content["payload"]["code"],"token":token})
    elif "parse_token" in form:
        raise HTTPException(400,"此操作无需解析令牌。")
    claimed=await ledger("claim",owner,job=content["job"],draft=draft,action=content["action"],attempt=proof["attempt"])
    if not claimed:
        existing=await ledger("job",owner,content["job"])
        return RedirectResponse(DETAIL+str(existing["draft_id"]),status_code=303,headers=settings.HEADERS) if existing else redirect
    try:
        outcome=await upstream.write_confirmed(actor,svc,content["action"],content["payload"],
            parse_binding=parse_binding,binding_fingerprint=content["binding"])
        state="completed"
    except upstream.KbWriteFailure as exc:
        state="unknown" if exc.outcome_unknown else "rejected"
        outcome={"message":exc.message,"code":exc.code}
    except Exception:
        state="unknown"
        outcome={"message":"尚未取得 EW 的确定回执，请到 EW 核对。"}
    # A process failure after the claim leaves 'submitting'. Opening/replaying the form
    # then shows that durable outcome and cannot send another write upstream.
    await ledger("finish",owner,draft=draft,attempt=proof["attempt"]+1,state=state,outcome=svc.seal(owner,outcome))
    return redirect
