"""Role-checked fixed-schema query API. All dates are Unix epoch seconds."""
import asyncio
import json
import time
from collections import deque
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from . import diagnostic_store as store
from . import diagnostic_webhook as webhook
from .diagnostic_events import GatewayOutcomes, SOURCES
from .monitor import actual_iam, Denied, HEADERS

def bounds(since, until):
    now=int(time.time())
    end=now if until is None else min(until,now)
    cutoff=max(0,now-30*store.DAY)
    start=cutoff if since is None else max(cutoff,since)
    if start>end or end-start>30*store.DAY or end<cutoff:
        raise HTTPException(422,'invalid_time_range')
    return start,end

def install(app, readers):
    if not readers:
        return
    app.add_middleware(GatewayOutcomes)
    router=APIRouter(prefix='/v1/developer-monitor/diagnostics')
    recent={}
    async def authorize(request):
        if request.headers.get('sec-fetch-site')=='cross-site':
            raise HTTPException(403,'cross_site_denied')
        try:
            user=await actual_iam(request)
        except Denied as err:
            raise HTTPException(err.status,err.code) from None
        if user not in readers:
            raise HTTPException(403,'monitor_permission_required')
        stamps=recent.setdefault(user,deque())
        now=time.monotonic()
        while stamps and stamps[0]<now-60:
            stamps.popleft()
        if len(stamps)>=90:
            raise HTTPException(429,'diagnostic_query_limit')
        stamps.append(now)
        return user

    async def query(request, alerts, export, source, level, status, keyword, since, until, page, page_size):
        await authorize(request)
        if source not in ('all',*SOURCES) or level not in ('all',*store.LEVELS) or status not in ('all','open','acknowledged','resolved'):
            raise HTTPException(422,'invalid_filter')
        since,until=bounds(since,until)
        try:
            result=await asyncio.to_thread(store.read,alerts=alerts,source=source,level=level,status=status,keyword=keyword.strip(),
                since=since,until=until,page=page,page_size=page_size)
        except Exception:
            return JSONResponse({'error':'diagnostics_unavailable'},status_code=503,headers=HEADERS)
        result['notification']='webhook' if webhook.configuration() else 'page_only'
        if not export:
            return JSONResponse(result,headers=HEADERS)
        payload=json.dumps(result,ensure_ascii=False,separators=(',',':')).encode()
        if len(payload)>524288:
            raise HTTPException(413,'export_too_large')
        return Response(payload,media_type='application/json',headers={**HEADERS,
            'Content-Disposition':'attachment; filename="maimi-diagnostics.json"'})

    @router.get('/events')
    async def events(request:Request,source:str='all',level:str='all',keyword:str=Query('',max_length=64),
                     since:int=None,until:int=None,page:int=Query(1,ge=1,le=30000),page_size:int=Query(50,ge=1,le=100)):
        return await query(request,False,False,source,level,'all',keyword,since,until,page,page_size)

    @router.get('/events/export')
    async def export(request:Request,source:str='all',level:str='all',keyword:str=Query('',max_length=64),
                     since:int=None,until:int=None,page:int=Query(1,ge=1,le=30000),page_size:int=Query(500,ge=1,le=500)):
        return await query(request,False,True,source,level,'all',keyword,since,until,page,page_size)

    @router.get('/alerts')
    async def alerts(request:Request,level:str='all',status:str='all',keyword:str=Query('',max_length=64),
                     since:int=None,until:int=None,page:int=Query(1,ge=1,le=30000),page_size:int=Query(50,ge=1,le=100)):
        return await query(request,True,False,'all',level,status,keyword,since,until,page,page_size)

    @router.post('/alerts/{identifier}/ack')
    async def ack(identifier:int,request:Request):
        from app.plugin_admin import require_same_origin
        actor=await authorize(request)
        require_same_origin(request)
        if not 0<identifier<2**63:
            raise HTTPException(422,'invalid_alert')
        try:
            row=await asyncio.to_thread(store.acknowledge,identifier,actor)
        except Exception:
            return JSONResponse({'error':'diagnostics_unavailable'},status_code=503,headers=HEADERS)
        if row is None:
            raise HTTPException(404,'alert_not_found')
        return JSONResponse(dict(row),headers=HEADERS)
    app.include_router(router)

