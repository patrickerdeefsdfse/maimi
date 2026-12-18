import asyncio
import os
import re
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI
from app import enterprise_connectors as conn, ew_kb_drafts as d, ew_credentials as settings
from app.desktop_auth import TrustedActor


class DraftReview(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rows={}
        self.volatile={}
        class Store:
            async def ew_binding(store,owner,skill):return self.binding
        self.svc=conn.ConnectorService(Store(),Fernet(Fernet.generate_key()))
        self.actor=TrustedActor("EW-DRAFT-A","fixture","fixture",(),"test-session")
        self.binding="opaque-synthetic-employee-binding"
        class Drafts:
            def __init__(ds,store,owner):ds.owner=owner
            async def load(ds,i):return self.volatile.get((ds.owner,i))
            async def ids(ds):return [i for owner,i in self.volatile if owner==ds.owner]
            async def put(ds,i,content,previous=None):
                if previous and self.volatile.get((ds.owner,i))==previous:self.volatile[ds.owner,i]=content
                else:self.volatile.setdefault((ds.owner,i),content)
        async def ledger(op,owner,value=None,**kw):
            if op=="recent":return [r for (o,_),r in self.rows.items() if o==owner]
            if op=="id":return next((r for (o,_),r in self.rows.items() if o==owner and r["draft_id"]==value),None)
            if op=="job":return self.rows.get((owner,value))
            if op=="claim":
                key=owner,kw["job"]; row=self.rows.get(key)
                if row and (row["state"]!="rejected" or kw["attempt"]!=row["attempt"]):return False
                self.rows[key]=dict(draft_id=kw["draft"],action_code=kw["action"],state="submitting",attempt=kw["attempt"]+1,outcome=None)
                return True
            if op=="finish":
                r=await ledger("id",owner,kw["draft"]);r.update(state=kw["state"],outcome=kw["outcome"])
        for module,name,value in [(conn,"service",lambda:self.svc),(d,"Drafts",Drafts),(d,"ledger",ledger),
                (conn.cloud,"_actor",AsyncMock(side_effect=lambda _:self.actor)),
                (conn,"granted_readonly_connectors",lambda owner:{d.AUTHORING})]:
            self.enterContext(patch.object(module,name,value))
        self.enterContext(patch.dict(os.environ,IAM_PUBLIC_ORIGIN="https://company.invalid"))
        app=FastAPI();app.include_router(conn.router)
        self.http=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="https://company.invalid")
        self.http.cookies.set(settings.SESSION_COOKIE,"synthetic-cookie")
        self.addAsyncCleanup(self.http.aclose)

    async def make(self,action="basic_document",payload=None):
        return await d.prepare_draft(self.actor,self.svc,action,
            payload or {"code":"owned","doc_title":"Sample","content":"<script>only text</script>"},request_id=uuid4())

    async def form(self,url):
        page=await self.http.get(url)
        self.assertEqual(page.status_code,200)
        self.assertIn("no-store",page.headers["cache-control"])
        return {"decision":"confirm","revision":re.search(r'name="revision" value="([^"]+)"',page.text)[1]}

    async def post(self,url,form,origin="https://company.invalid"):
        return await self.http.post(url,data=form,headers={"Origin":origin})

    async def test_missing_review_origin_leaves_no_orphan_draft(self):
        from fastapi import HTTPException
        with patch.dict(os.environ, IAM_PUBLIC_ORIGIN=""):
            with self.assertRaises(HTTPException) as exc:
                await self.make()
            self.assertEqual(exc.exception.status_code, 503)
        self.assertFalse(self.volatile)
        self.assertFalse(self.rows)

    async def test_revoked_authoring_blocks_open_review_even_when_search_is_retained(self):
        url = (await self.make())["review_url"]
        form = await self.form(url)
        with patch.object(conn, "granted_readonly_connectors", return_value={d.SKILL}), \
             patch.object(d.upstream, "write_confirmed", AsyncMock()) as submit:
            self.assertEqual((await self.post(url, form)).status_code, 403)
            self.assertEqual((await self.http.get(url)).status_code, 403)
            submit.assert_not_awaited()
            self.assertFalse(self.rows)

    async def test_full_review_then_concurrent_claim_once(self):
        response=await self.make()
        url=response["review_url"]
        self.assertTrue(url.startswith("https://company.invalid/v1/connectors/ew/review/"))
        self.assertIn("&lt;script&gt;only text&lt;/script&gt;",(await self.http.get(url)).text)
        form=await self.form(url)
        entered=asyncio.Event(); release=asyncio.Event()
        async def finish(*args,**kwargs):
            self.assertEqual(kwargs["binding_fingerprint"],settings.fingerprint(self.binding))
            entered.set();await release.wait();return {"id":"created-1"}
        with patch.object(d.upstream,"write_confirmed",AsyncMock(side_effect=finish)) as submit:
            task=asyncio.create_task(self.post(url,form));await asyncio.wait_for(entered.wait(),2)
            self.assertEqual((await self.post(url,form)).status_code,303)
            release.set();self.assertEqual((await task).status_code,303)
            self.assertEqual((await self.post(url,form)).status_code,303)
            self.assertEqual(submit.await_count,1)
        self.assertIn("created-1",(await self.http.get(url)).text)
        self.assertEqual((await self.make())["status"],"completed")

    async def test_unknown_replay_other_employee_and_key_change(self):
        response=await self.make();url=response["review_url"];form=await self.form(url)
        with patch.object(d.upstream,"write_confirmed",AsyncMock(side_effect=TimeoutError)) as submit:
            self.assertEqual((await self.post(url,form,origin="https://other.invalid")).status_code,403)
            self.binding="new-binding"
            self.assertEqual((await self.post(url,form)).status_code,409)
            self.binding="opaque-synthetic-employee-binding"
            self.actor=replace(self.actor,user_no="EW-DRAFT-B")
            self.assertEqual((await self.http.get(url)).status_code,404)
            self.assertEqual((await self.post(url,form)).status_code,410)
            self.actor=replace(self.actor,user_no="EW-DRAFT-A")
            self.assertEqual((await self.http.get(url,headers={"Authorization":"Bearer sample"})).status_code,401)
            self.assertEqual((await self.post(url,form)).status_code,303)
            self.assertEqual((await self.post(url,form)).status_code,303)
            self.assertEqual(submit.await_count,1)
        self.volatile.clear()
        self.assertIn("结果待核对",(await self.http.get(url)).text)
        self.assertEqual((await self.make())["status"],"unknown")

    async def test_parse_secret_and_rejected_new_attempt_only(self):
        payload={"code":"abc","datasource_id":2,"table":"kb_fixture","fields":[
            {"name":"id","label":"ID","type":"integer"},{"name":"title","label":"Title","type":"text"}],
            "key_column":"id","title_column":"title"}
        url=(await self.make("blueprint",payload))["review_url"]
        self.assertIn('type="password"',(await self.http.get(url)).text)
        form=await self.form(url); token="a"*64
        self.assertEqual((await self.post(url,form)).status_code,400)
        form["parse_token"]=token
        denied=d.upstream.KbWriteFailure("kb_write_denied",403,"写入未获授权")
        with patch.object(d.upstream,"write_confirmed",AsyncMock(side_effect=[denied,{"id":"ok"}])) as submit:
            response=await self.post(url,form)
            self.assertEqual(response.status_code,303)
            binding=submit.await_args.kwargs["parse_binding"]
            self.assertNotIn(token,binding)
            self.assertEqual(self.svc.unseal(self.actor.user_no,binding)["code"],"abc")
            await self.post(url,form)
            self.assertEqual(submit.await_count,1)
            newform=await self.form(url)
            await self.post(url,{**newform,"parse_token":token})
            self.assertEqual(submit.await_count,2)
        self.assertNotIn(token,(await self.http.get(url)).text)
