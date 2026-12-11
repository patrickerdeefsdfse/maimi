import os
import re
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI

from app import enterprise_connectors as connectors
from app import ew_credentials as settings
from app import ew_readonly as ew
from app.desktop_auth import TrustedActor


class MemoryBindings:
    def __init__(self):
        self.rows = {}
        self.budget = AsyncMock()

    async def ew_binding(self, owner, connector):
        return self.rows.get((owner,connector))

    async def change_ew_binding(self, owner, connector, expected, replacement):
        if self.rows.get((owner,connector)) != expected: return False
        if replacement is None: self.rows.pop((owner,connector),None)
        else: self.rows[owner,connector] = replacement
        return True


class PersonalKeys(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = MemoryBindings()
        self.svc = connectors.ConnectorService(self.store,Fernet(Fernet.generate_key()))
        self.actor = TrustedActor('employee-A','fixture','fixture',(),'synthetic-session-A')
        self.key = 'synthetic-employee-key'
        self.grants = {ew.MATERIAL,ew.KNOWLEDGE}
        for module,name,value in [(connectors,'service',lambda:self.svc),
                (connectors.cloud,'_actor',AsyncMock(side_effect=lambda req:self.actor)),
                (connectors,'granted_readonly_connectors',lambda owner:self.grants),
                (settings,'granted_readonly_connectors',lambda owner:self.grants)]:
            self.enterContext(patch.object(module,name,value))
        self.enterContext(patch.dict(os.environ, IAM_PUBLIC_ORIGIN='https://test.invalid',
            MAIMI_EW_MATERIAL_ORIGIN='http://ew.test', MAIMI_EW_KB_ORIGIN='http://kb.test'))
        app = FastAPI(); app.include_router(connectors.router)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='https://test.invalid')
        self.client.cookies.set(settings.SESSION_COOKIE,'synthetic')
        self.addAsyncCleanup(self.client.aclose)
        self.request = connectors.InvokeRequest(connector=ew.MATERIAL,action='categories',request_id=uuid4())

    async def form(self, connector=ew.MATERIAL):
        page=await self.client.get(settings.PATH)
        self.assertEqual(page.status_code,200)
        self.assertIn('no-store',page.headers['cache-control'])
        self.assertNotIn(self.key,page.text)
        return {'connector':connector,'action':'bind','key':self.key,
            'revision':re.search(f'name="connector" value="{connector}"><input type="hidden" name="revision" value="([^"]+)"',page.text)[1]}

    async def save(self, form, origin='https://test.invalid'):
        return await self.client.post(settings.PATH, data=form, headers={'Origin':origin})

    async def test_bind_replace_revoke_without_shared_credentials(self):
        blocked=(await self.svc.catalog(self.actor))['items'][1]
        self.assertEqual(blocked['connect_url'],settings.PATH)
        self.assertEqual(blocked['status'],'not_configured')
        first=await self.form()
        self.assertEqual((await self.save(first)).status_code,303)
        encrypted=await self.store.ew_binding(self.actor.user_no,ew.MATERIAL)
        self.assertNotIn(self.key,encrypted)
        self.assertEqual((await self.svc.catalog(self.actor))['items'][1]['status'],'ready')
        self.assertEqual((await self.save(first)).status_code,409)
        with patch.object(ew,'invoke_ew',new_callable=AsyncMock,return_value={'items':[]}) as upstream:
            await self.svc.invoke(self.actor,self.request)
            self.assertEqual(upstream.await_args.kwargs['personal_key'],self.key)
            other=replace(self.actor,user_no='employee-B')
            with self.assertRaises(connectors.ConnectorFailure):await self.svc.invoke(other,self.request)
            self.assertEqual(upstream.await_count,1)
        changed=await self.form(); changed['key']='another-synthetic-employee-key'
        self.assertEqual((await self.save(changed)).status_code,303)
        removal=await self.form(); removal.update(action='remove'); removal.pop('key')
        self.grants.clear()  # A revoked employee can still delete their own binding.
        self.assertEqual((await self.save(removal)).status_code,303)
        self.assertFalse(self.store.rows)
        self.grants.add(ew.MATERIAL)
        with patch.object(ew,'_configuration',side_effect=AssertionError('no shared key fallback')):
            with self.assertRaises(connectors.ConnectorFailure):await self.svc.invoke(self.actor,self.request)

    async def test_stale_form_cross_site_and_cross_account(self):
        form=await self.form()
        self.assertEqual((await self.save(form,'https://elsewhere.invalid')).status_code,403)
        self.assertEqual((await self.save({**form,'connector':ew.KNOWLEDGE})).status_code,409)
        self.actor=replace(self.actor,auth_session_id='later-login')
        self.assertEqual((await self.save(form)).status_code,409)
        self.actor=replace(self.actor,user_no='employee-B')
        self.assertEqual((await self.save(form)).status_code,403)
        self.assertFalse(self.store.rows)
        self.assertEqual((await self.client.get(settings.PATH,headers={'Authorization':'Bearer synthetic'})).status_code,401)
        response=await self.save({**form,'action':'x','extra':self.key})
        self.assertEqual(response.status_code,400)
        self.assertNotIn(self.key,response.text)

    async def test_change_during_lookup_discards_rows(self):
        await self.save(await self.form())
        async def in_flight(*args,**kwargs):
            self.store.rows.clear(); return {'items':['private-fixture']}
        with patch.object(ew,'invoke_ew',in_flight), self.assertRaises(connectors.ConnectorFailure) as error:
            await self.svc.invoke(self.actor,self.request)
        self.assertEqual(error.exception.status,409)

    async def test_upstream_uses_only_employee_key_and_public_published_scope(self):
        calls=[]
        def upstream(r):
            calls.append(r.headers['x-api-key'])
            return httpx.Response(200,json={'code':0,'data':{'public':[
                {'code':'published','name':'Sample'}, {'code':'draft','status':'draft'},
                {'code':'hidden','visibility':'private'}], 'shared':[{'code':'team'}], 'mine':[{'code':'personal'}]}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            with patch.object(ew,'_pool',return_value=client), patch.dict(os.environ, MAIMI_EW_KB_PUBLIC_CODES='',
                    MAIMI_EW_KB_API_KEY_FILE='no-site-key'):
                res=await ew.invoke_ew(ew.KNOWLEDGE,'list_repos',{},personal_key=self.key)
                self.assertEqual([r['code'] for r in res['items']],['published'])
                with self.assertRaises(ew.EwFailure):
                    await ew.invoke_ew(ew.KNOWLEDGE,'search_kb',{'code':'personal','keyword':'test'},personal_key=self.key)
        self.assertEqual(calls,[self.key,self.key])
