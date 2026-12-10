"""Operations supplies a Secret. No credentials, URLs or payload text enter diagnostics."""
import http.client
import json
import os
import time
from urllib.parse import urlsplit
from .history_store import connect
from .diagnostic_store import TITLES

def configuration():
    kind=os.getenv('MAIMI_DIAGNOSTICS_WEBHOOK_KIND','generic')
    value=os.getenv('MAIMI_DIAGNOSTICS_WEBHOOK_URL','')
    if not value:
        return None
    try:
        target=urlsplit(value)
        if (len(value)>4096 or kind not in ('generic','dingtalk','wecom') or target.scheme!='https'
                or not target.hostname or target.username or target.password or target.fragment or not target.path
                or any(ord(ch)<33 for ch in value)):
            return None
        return kind,target.hostname,target.port or 443,target.path+('?' +target.query if target.query else '')
    except ValueError:
        return None

def deliver():
    config=configuration()
    if not config:
        return
    now=int(time.time())
    # Claim before sending. Two gateways cannot notify simultaneously.
    with connect() as c:
        if not c.execute('SELECT pg_try_advisory_xact_lock(1010627) AS held').fetchone()['held']:
            return
        row=c.execute("""SELECT id,code,scope FROM maimi_monitor.diagnostic_alerts
            WHERE level='ERROR' AND resolved_at IS NULL AND acknowledged_at IS NULL AND delivered_at IS NULL
            AND coalesce(notification_at,0)<%s ORDER BY first_seen,id LIMIT 1 FOR UPDATE SKIP LOCKED""",
            (now-1800,)).fetchone()
        recent=c.execute('SELECT max(notification_at) AS last FROM maimi_monitor.diagnostic_alerts').fetchone()
        if not row or (recent['last'] or 0)>now-300:
            return
        c.execute('UPDATE maimi_monitor.diagnostic_alerts SET notification_at=%s WHERE id=%s',(now,row['id']))
    kind,host,port,path=config
    message='麦米运行告警 · '+TITLES.get(row['code'],'巡检告警')+' · '+row['scope']
    body={'msgtype':'text','text':{'content':message}} if kind!='generic' else {
        'kind':'alert','id':row['id'],'code':row['code'],'scope':row['scope'],'summary':message}
    conn=http.client.HTTPSConnection(host,port,timeout=4)
    try:
        conn.request('POST',path,body=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
        response=conn.getresponse()
        if not 200<=response.status<300:
            return
        if kind!='generic':
            data=response.read(4097)
            if len(data)>4096 or json.loads(data).get('errcode')!=0:
                return
    finally:
        conn.close()
    with connect() as c:
        c.execute('UPDATE maimi_monitor.diagnostic_alerts SET delivered_at=%s WHERE id=%s',(now,row['id']))

