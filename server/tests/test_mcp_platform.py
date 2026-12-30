"""Synthetic Streamable HTTP requests. No real credentials, storage or network."""
import os
import tempfile
import time
import unittest
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app import admin_console, auth_middleware, mcp_platform as mcp

ORIGIN = 'https://test.invalid'
USER = ('M' + str(90_000_001))
WRITE = {'origin':ORIGIN, 'X-Maimi-MCP':'1'}


class Memory:
    def __init__(self):
        self.records = {}
        self.ttls = {}

    def set(self,key,val,ex=None):
        self.records[key] = val
        self.ttls[key] = ex
        return True

    def get(self,key):
        return self.records.get(key)

    def exists(self,key):
        return key in self.records

    def delete(self,key):
        return self.records.pop(key,None) is not None

    def eval(self,script,n,key,*args):
        assert script==mcp.CONSUME and n in (1,2)
        if n == 2:
            grant,raw,link=args
            if self.get(grant)!=link:
                return 0
        else:
            raw,=args
        return int(self.get(key)==raw and self.delete(key))

    @contextmanager
    def context(self):
        yield self


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ,AUTH_MODE='iam_direct',IAM_IDENTITY_MODE='sso_tokenkey',
                                     MAIMI_DEPLOYMENT_MODE='production-ha', IAM_PUBLIC_ORIGIN=ORIGIN))
        self.cache = Memory()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / 'grants'
        self.enterContext(patch.object(mcp,'GRANTS',self.root))
        self.enterContext(patch.object(mcp,'grant_lock',lambda sid: nullcontext()))
        self.enable(True)
        self.session, self.idle = mcp.web_idle.keys('synthetic')
        self.cache.set(self.session,'active')
        self.enterContext(patch.object(mcp,'store',self.cache.context))
        self.actor = self.enterContext(patch.object(auth_middleware,'authenticate_request',
                  AsyncMock(return_value=dict(auth_provider='iam_direct',user_no=USER))))
        self.caps = self.enterContext(patch.object(admin_console,'capabilities',
                    return_value=dict(cluster_monitor=False,plugin_admin=False)))
        self.checks = {}
        for sid,(_,_,api) in mcp.PLATFORMS.items():
            self.checks[sid] = self.enterContext(patch.object(api,'check_access',return_value=None))
        self.ce = self.enterContext(patch.object(mcp.mcp_ce,'call',return_value={'canApply':True,'rows':[]}))
        self.write = self.enterContext(patch.object(mcp.mcp_ce,'apply_confirmed',return_value={'ok':True}))
        self.enterContext(patch.object(mcp.mcp_hr,'call',return_value={'months':[]}))
        app = FastAPI()
        app.include_router(admin_console.router)
        app.add_middleware(auth_middleware.PlatformAuthMiddleware)
        self.browser = await self.enterAsyncContext(AsyncClient(transport=ASGITransport(app=app),base_url=ORIGIN,
                           cookies={mcp.iam_oauth.SESSION_COOKIE:'synthetic'}))
        self.host = await self.enterAsyncContext(AsyncClient(transport=ASGITransport(app=app),base_url=ORIGIN))

    def enable(self, value):
        flag = mcp.grant_root() / 'enabled.json'
        if flag.exists():
            flag.chmod(0o600)
            flag.unlink()
        if value is not None:
            flag.write_text(mcp.encode(dict(version=2, enabled=value)))
            flag.chmod(0o400)

    async def issue(self,service='ce',client='dsh',permanent=True):
        body = dict(service=service,client=client)
        if permanent:
            body['permanent']=True
        r = await self.browser.post(mcp.ADMIN+'/issue',json=body,headers=WRITE)
        self.assertEqual(r.status_code,200)
        self.assertIn('no-store',r.headers['cache-control'])
        self.assertEqual(r.json()['permanent'],permanent)
        self.assertEqual(r.json()['expires'] is None,permanent)
        return {'Authorization':'Bearer '+r.json()['token']}

    async def call(self,h,method='ping',params=None,service='ce'):
        return await self.host.post(mcp.BASE+service,headers=h,
               json=dict(jsonrpc='2.0',id=1,method=method,params=params or {}))

    async def preview(self,h):
        msg = await self.call(h,'tools/call',dict(name='ce_preview',arguments={}))
        data = msg.json()['result']['structuredContent']
        self.assertTrue(data['review_url'].endswith('#review-'+data['id']))
        return mcp.ADMIN+'/review/'+data['id']

    async def test_authenticated_management_and_connectors_are_separate(self):
        self.actor.return_value=None
        for path in (mcp.ADMIN+'/catalog',mcp.BASE+'ce',mcp.BASE+'hr',mcp.BASE+'materials',mcp.BASE+'heatsink'):
            r=await self.browser.get(path)
            self.assertEqual(r.status_code,401)
        r=await self.browser.get(mcp.PAGE,headers={'Accept':'text/html'})
        self.assertEqual(r.status_code,303)
        self.assertIn('mcp',r.headers['location'])

    async def test_iam_employee_and_admin_can_open_details(self):
        for flag in (False,True):
            self.caps.return_value['plugin_admin']=flag
            doc=await self.browser.get(mcp.PAGE,headers={'Accept':'text/html'})
            self.assertEqual(doc.status_code,200)
            self.assertIn('id="mcp-center"',doc.text)
            self.assertIn('admin.js?',doc.text)
            self.assertIn('class="admin-console"' if flag else 'class="employee-view"',doc.text)

    async def test_catalog_has_both_native_templates_no_token(self):
        h=await self.issue('hr')
        r=await self.browser.get(mcp.ADMIN+'/catalog')
        self.assertEqual(len(r.json()['services']),4)
        self.assertNotIn(h['Authorization'][7:],r.text)
        for item in r.json()['services']:
            k='maimi-'+item['id']
            conf=item['configs']
            self.assertEqual(conf['dsh']['servers'][k]['transport'],'streamable-http')
            self.assertEqual(conf['workbuddy']['mcpServers'][k]['url'],item['url'])
            self.assertIn('credential:MAIMI_',conf['cordis'])

    async def test_handshake_notifications_and_list(self):
        for service in mcp.PLATFORMS:
            h=await self.issue(service)
            for version in mcp.VERSIONS:
                r=await self.call(h,'initialize',dict(protocolVersion=version),service)
                self.assertEqual(r.json()['result']['protocolVersion'],version)
            r=await self.host.post(mcp.BASE+service,headers=h,json=dict(jsonrpc='2.0',method='notifications/initialized'))
            self.assertEqual((r.status_code,r.content),(202,b''))
            r=await self.call(h,'tools/list',service=service)
            self.assertEqual(r.json()['result']['tools'],mcp.tools(service))
            self.assertEqual((await self.host.get(mcp.BASE+service,headers=h)).status_code,405)

    async def test_credential_lifecycle_independent_by_client_and_service(self):
        first=await self.issue('hr')
        other=await self.issue('hr','workbuddy')
        renewed=await self.issue('hr')
        self.assertEqual((await self.call(first,service='hr')).status_code,401)
        self.assertEqual((await self.call(renewed,service='hr')).status_code,200)
        self.assertEqual((await self.call(other,service='ce')).status_code,401)
        await self.browser.post(mcp.ADMIN+'/revoke',json=dict(service='hr',client='dsh'),headers=WRITE)
        self.assertEqual((await self.call(renewed,service='hr')).status_code,401)
        rpc=await self.call(other,'tools/call',dict(name='hr_summary'),'hr')
        self.assertEqual(rpc.json()['result']['structuredContent'],{'months':[]})
        self.assertNotIn('review_status',str(mcp.tools('hr')))

    async def test_permanent_grant_survives_logout_and_cache_loss_but_not_lost_access(self):
        h=await self.issue()
        self.checks['ce'].side_effect=HTTPException(403,'denied')
        self.assertEqual((await self.call(h)).status_code,403)
        self.checks['ce'].side_effect=None
        self.cache.set(self.idle,str(int(time.time())-1))
        self.assertEqual((await self.call(h)).status_code,200)
        r=await self.browser.post(mcp.ADMIN+'/issue',json=dict(service='ce',client='dsh',permanent=True),headers=WRITE)
        self.assertEqual(r.status_code,401)
        self.cache.records.clear()
        with patch.object(mcp.time,'time',return_value=time.time()+5*365*86400):
            self.assertEqual((await self.call(h)).status_code,200)
        self.checks['ce'].side_effect=HTTPException(403,'denied')
        self.assertEqual((await self.call(h)).status_code,403)

    async def test_legacy_never_migrates_on_use_and_obeys_deadlines(self):
        self.enable(None)
        h=await self.issue(permanent=False)
        self.enable(True)
        self.assertEqual((await self.call(h)).status_code,200)
        r=await self.browser.get(mcp.ADMIN+'/catalog')
        self.assertTrue(r.json()['permanentEnabled'])
        self.assertFalse(r.json()['services'][0]['clients']['dsh']['permanent'])
        self.assertEqual((await self.browser.post(mcp.ADMIN+'/issue',headers=WRITE,
                         json=dict(service='ce',client='dsh'))).status_code,409)
        path=await self.preview(h)
        self.assertEqual((await self.browser.post(path,headers=WRITE,json=dict(decision='reject'))).status_code,200)
        with patch.object(mcp.time,'time',return_value=time.time()+mcp.LEGACY_LIMIT+1):
            self.assertEqual((await self.call(h)).status_code,401)
        self.cache.set(self.idle,str(int(time.time())-1))
        self.assertEqual((await self.call(h)).status_code,401)
        self.cache.delete(self.idle)
        self.cache.delete(self.session)
        self.assertEqual((await self.call(h)).status_code,401)

    async def test_rotation_revoke_and_redis_restore_never_revive_legacy(self):
        self.enable(False)
        old=await self.issue(permanent=False)
        restored=dict(self.cache.records)
        self.enable(True)
        h=await self.issue()
        self.assertEqual((await self.call(old)).status_code,401)
        self.assertEqual(set(self.cache.records),{self.session})
        self.cache.records.update(restored)
        self.assertEqual((await self.call(old)).status_code,401)
        self.enable(False)
        self.assertEqual((await self.call(h)).status_code,200)
        body=dict(service='ce',client='dsh')
        self.assertEqual((await self.browser.post(mcp.ADMIN+'/issue',json=body,headers=WRITE)).status_code,409)
        self.checks['ce'].side_effect=HTTPException(403,'denied')
        self.assertEqual((await self.browser.post(mcp.ADMIN+'/revoke',json=body,headers=WRITE)).status_code,200)
        self.checks['ce'].side_effect=None
        self.cache.records.update(restored)
        self.enable(True)
        for key in (h,old):
            self.assertEqual((await self.call(key)).status_code,401)

    async def test_all_platforms_store_verifier_only_and_recheck_permissions(self):
        handles=[]
        for service in mcp.PLATFORMS:
            for client in mcp.CLIENTS:
                h=await self.issue(service,client)
                token=h['Authorization'][7:]
                path=mcp.grant_path(mcp.slot(USER,service,client))
                saved=path.read_text()
                self.assertIn(mcp.sha(token),saved)
                for item in (token,token.split('.')[-1],self.session,'synthetic','binding'):
                    self.assertNotIn(item,saved)
                if os.name=='posix':
                    self.assertEqual(path.stat().st_mode & 0o777,0o400)
                handles.append((service,h))
        self.cache.records.clear()
        for service,h in handles:
            self.assertEqual((await self.call(h,service=service)).status_code,200)
            self.checks[service].side_effect=HTTPException(403,'denied')
            self.assertEqual((await self.call(h,service=service)).status_code,403)
            self.checks[service].side_effect=None

    async def test_corruption_and_failed_writes_fail_closed(self):
        h=await self.issue()
        with patch.object(mcp.os,'replace',side_effect=OSError('temporary')):
            r=await self.browser.post(mcp.ADMIN+'/issue',headers=WRITE,
                 json=dict(service='ce',client='dsh',permanent=True))
        self.assertEqual(r.status_code,503)
        self.assertNotIn('token',r.text)
        self.assertEqual(list(self.root.glob('.pending-*')),[])
        self.assertEqual((await self.call(h)).status_code,200)
        path=mcp.grant_path(mcp.slot(USER,'ce','dsh'))
        path.chmod(0o600)
        path.write_text('{}')
        path.chmod(0o400)
        self.assertEqual((await self.call(h)).status_code,503)

    async def test_review_deadline_and_stale_in_flight_preview(self):
        h=await self.issue()
        path=await self.preview(h)
        sid=mcp.slot(USER,'ce','dsh')
        self.assertEqual(self.cache.ttls[mcp.PREFIX+'review:'+sid],600)
        with patch.object(mcp.time,'time',return_value=time.time()+601):
            self.assertEqual((await self.call(h)).status_code,200)
            r=await self.browser.post(path,headers=WRITE,json=dict(decision='approve'))
            self.assertEqual(r.status_code,404)
        self.write.assert_not_called()
        stale=mcp.grant(self.cache,sid)
        new=await self.issue()
        latest=await self.preview(new)
        with self.assertRaises(HTTPException):
            mcp.prepare(self.cache,sid,stale,{},self.ce.return_value)
        self.assertEqual((await self.browser.get(latest)).status_code,200)

    async def test_review_bound_to_browser_and_exact_preview(self):
        h=await self.issue()
        path=await self.preview(h)
        self.write.assert_not_called()
        self.assertIn(path.split('/')[-1],(await self.browser.get(mcp.ADMIN+'/catalog')).text)
        self.actor.return_value['user_no']=('M' + str(90_000_002))
        self.assertEqual((await self.browser.get(path)).status_code,404)
        self.actor.return_value['user_no']=USER
        self.assertEqual((await self.browser.get(path)).status_code,200)
        r=await self.browser.post(path,headers=WRITE,json=dict(decision='approve'))
        self.assertEqual(r.status_code,200)
        self.assertEqual((await self.browser.post(path,headers=WRITE,json=dict(decision='approve'))).status_code,404)
        self.write.assert_called_once_with(USER,{},self.ce.return_value)
        status=await self.call(h,'tools/call',dict(name='review_status',arguments={'id':path.split('/')[-1]}))
        self.assertEqual(status.json()['result']['structuredContent']['status'],'approved')

    async def test_replacing_rejecting_and_revoking_preview(self):
        h=await self.issue()
        old,new=await self.preview(h),await self.preview(h)
        self.assertEqual((await self.browser.get(old)).status_code,404)
        self.assertEqual((await self.browser.post(new,headers=WRITE,json=dict(decision='reject'))).status_code,200)
        ticket=await self.preview(h)
        await self.issue()
        self.assertEqual((await self.browser.post(ticket,headers=WRITE,json=dict(decision='approve'))).status_code,404)
        self.write.assert_not_called()

    async def test_preview_conflict_no_change_and_error(self):
        h=await self.issue()
        path=await self.preview(h)
        self.ce.return_value={'canApply':False}
        self.assertEqual((await self.browser.get(path)).status_code,409)
        params=dict(name='ce_preview',arguments={})
        r=await self.call(h,'tools/call',params)
        self.assertNotIn('review_url',r.text)
        self.ce.side_effect=HTTPException(409,'请刷新。')
        self.assertTrue((await self.call(h,'tools/call',params)).json()['result']['isError'])
        self.write.assert_not_called()

    async def test_material_review(self):
        h=await self.issue('materials')
        with patch.object(mcp.mcp_materials,'call',return_value={'action':'create'}), \
             patch.object(mcp.mcp_materials,'apply_confirmed',return_value={'applied':True}) as apply:
            r=await self.call(h,'tools/call',dict(name='materials_preview',arguments={}),service='materials')
            path=mcp.ADMIN+'/review/'+r.json()['result']['structuredContent']['id']
            r=await self.browser.post(path,headers=WRITE,json=dict(decision='approve'))
            self.assertTrue(r.json()['result']['applied'])
            apply.assert_called_once()

    async def test_method_and_connection_errors(self):
        h=await self.issue()
        self.assertEqual((await self.call(h,'tools/call',dict(name='missing'))).json()['error']['code'],-32602)
        self.assertEqual((await self.call(h,'other')).json()['error']['code'],-32601)
        self.assertEqual((await self.call(dict(h,origin='https://other.invalid'))).status_code,403)
        self.assertEqual((await self.browser.post(mcp.ADMIN+'/issue',json={},headers={'origin':ORIGIN})).status_code,403)
        self.assertEqual((await self.host.post(mcp.BASE+'ce',headers=h,content=b'xx')).status_code,415)
