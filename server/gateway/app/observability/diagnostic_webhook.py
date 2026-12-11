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

def _claim():
    with connect() as c:
        if not c.execute('SELECT pg_try_advisory_xact_lock(1010627) AS held').fetchone()['held']:
            return
        now=c.execute('SELECT floor(extract(epoch FROM clock_timestamp()))::bigint AS ts').fetchone()['ts']
        lease=c.execute("SELECT value FROM maimi_monitor.state WHERE name='webhook:claim_until'").fetchone()
        if lease and lease['value']>now:
            return
        recent=c.execute('SELECT max(delivered_at) AS last FROM maimi_monitor.diagnostic_alerts').fetchone()
        if recent['last'] is not None and recent['last']>now-300:
            return
        row=c.execute("""SELECT id,code,scope FROM maimi_monitor.diagnostic_alerts
            WHERE level='ERROR' AND resolved_at IS NULL AND acknowledged_at IS NULL AND delivered_at IS NULL
            AND (notification_at IS NULL OR notification_at<=%s)
            ORDER BY notification_at NULLS FIRST,first_seen,id LIMIT 1 FOR UPDATE SKIP LOCKED""",
            (now-60,)).fetchone()
        if not row:
            return
        lease_until=now+45
        c.execute("""INSERT INTO maimi_monitor.state(name,value) VALUES ('webhook:claim_until',%s)
            ON CONFLICT(name) DO UPDATE SET value=excluded.value""",(lease_until,))
        c.execute('UPDATE maimi_monitor.diagnostic_alerts SET notification_at=%s WHERE id=%s',(now,row['id']))
        return row,now,lease_until

def _send(config,row):
    kind,host,port,path=config
    message='麦米运行告警 · '+TITLES.get(row['code'],'巡检告警')+' · '+row['scope']
    body={'msgtype':'text','text':{'content':message}} if kind!='generic' else {
        'kind':'alert','id':row['id'],'code':row['code'],'scope':row['scope'],'summary':message}
    conn=http.client.HTTPSConnection(host,port,timeout=4)
    try:
        conn.request('POST',path,body=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
        response=conn.getresponse()
        if not 200<=response.status<300:
            return False
        if kind!='generic':
            data=response.read(4097)
            if len(data)>4096:
                return False
            payload=json.loads(data)
            if not isinstance(payload,dict) or type(payload.get('errcode')) is not int or payload['errcode']!=0:
                return False
        return True
    finally:
        conn.close()

def deliver():
    config=configuration()
    claim=_claim() if config else None
    if not claim:
        return
    row,attempt,lease_until=claim
    success=False
    try:
        success=_send(config,row)
    except (OSError,http.client.HTTPException,ValueError):
        pass
    finally:
        with connect() as c:
            if success:
                c.execute("""UPDATE maimi_monitor.diagnostic_alerts
                    SET delivered_at=floor(extract(epoch FROM clock_timestamp()))::bigint
                    WHERE id=%s AND notification_at=%s AND delivered_at IS NULL""",(row['id'],attempt))
            c.execute("DELETE FROM maimi_monitor.state WHERE name='webhook:claim_until' AND value=%s",(lease_until,))

