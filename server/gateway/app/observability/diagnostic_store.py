"""Shared, metadata-only log/incident ledger for the two gateway replicas."""
import re
import time
from .diagnostic_events import MESSAGES, SOURCES, SECTIONS, GATEWAY_SOURCES, pending
from .. import request_trace
from .history_store import connect, owner_key
from .alert_catalog import ALERT_TITLES, GUIDES

DAY = 86400
LEVELS = ('INFO','WARN','ERROR')
TITLES = {**ALERT_TITLES, **MESSAGES, **request_trace.TITLES,
    'DATABASE_CONNECTIONS_HIGH':'数据库连接数偏高','QUEUE_WAIT_HIGH':'工作区排队时间偏长',
    'QUEUE_METRICS_UNAVAILABLE':'工作区排队指标不可用','WORKER_OUTCOME_UNCERTAIN':'工作区状态待核实',
    'DATABASE_METRICS_UNAVAILABLE':'数据库采样不可用','STORAGE_METRICS_UNAVAILABLE':'存储采样不可用',
    'OWNER_METRICS_UNAVAILABLE':'工作区采样不可用','COLLECTOR_UNAVAILABLE':'采集器不可用',
    'COLLECTOR_STALE':'采集结果过期','OTHER_MONITOR_ALERT':'其他巡检告警'}
SCOPES = frozenset(('A1','A2','B1','B2','C','AP1','AP2','all','vip','domain','entry','database','storage',
                   'nas','cluster','k3s','chat','execution','users','collector','backup','production','redis','B1/B2','A1/A2',
                   'ew-material','ew-kb','ew-material-login'))
def observations(view):
    found = {}
    for a in (view.get('alerts') or [])[:256]:
        if not isinstance(a,dict):
            continue
        code = a.get('code')
        if not isinstance(code,str) or not re.fullmatch('[A-Z][A-Z_0-9]{1,60}',code):
            continue
        scope = a.get('scope')
        if scope == 'NAS':
            scope = 'nas'
        # Owner-specific queue entries can contain personal identifiers. Only aggregate queues qualify.
        if code == 'QUEUE_WAIT_HIGH' and scope not in ('chat','execution'):
            continue
        scope = scope if isinstance(scope,str) and scope in SCOPES else 'cluster'
        if code not in TITLES:
            code = 'OTHER_MONITOR_ALERT'
        key = (code,scope)
        level = {'critical':'ERROR','error':'ERROR','info':'INFO'}.get(a.get('severity'),'WARN')
        if key not in found or LEVELS.index(level)>LEVELS.index(found[key]):
            found[key] = level
    return found

def add_events(c, rows):
    if not rows:
        return
    with c.cursor() as cur:
        cur.executemany('''INSERT INTO maimi_monitor.diagnostic_events(observed,source,scope,level,code,occurrences)
          VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(observed,source,scope,code) DO UPDATE
          SET occurrences=greatest(maimi_monitor.diagnostic_events.occurrences,excluded.occurrences)
          WHERE maimi_monitor.diagnostic_events.occurrences<excluded.occurrences''', rows)

def marker(c, source, now):
    c.execute('''INSERT INTO maimi_monitor.state(name,value) VALUES (%s,%s)
        ON CONFLICT(name) DO UPDATE SET value=greatest(maimi_monitor.state.value,excluded.value)''',
        ('diagnostic:'+source,now))

def monitor_alerts(c, view, now):
    found = observations(view)
    existing = {(r['code'],r['scope']):r for r in c.execute(
        'SELECT id,code,scope,last_seen FROM maimi_monitor.diagnostic_alerts WHERE resolved_at IS NULL')}
    events = []
    for (code,scope),level in found.items():
        previous = existing.get((code,scope))
        # Older gateways recorded a collective NAS observation as "cluster".
        # Keep the open incident's ID, acknowledgements and event references.
        if not previous and (code,scope) == ('NAS_BACKUP_UNKNOWN','nas'):
            previous = existing.pop((code,'cluster'),None)
        if previous:
            c.execute('UPDATE maimi_monitor.diagnostic_alerts SET last_seen=%s,level=%s,scope=%s WHERE id=%s',
                      (now,level,scope,previous['id']))
        else:
            row = c.execute('''INSERT INTO maimi_monitor.diagnostic_alerts(code,scope,level,first_seen,last_seen)
                VALUES(%s,%s,%s,%s,%s) RETURNING id''',(code,scope,level,now,now)).fetchone()
            events.append((now,'monitor','alert-'+str(row['id']),level,'ALERT_OPENED',1))
    fresh = view.get('freshness',{}).get('state')=='fresh'
    observers_ok = all(view.get('observers',{}).get(role,{}).get('status')=='observed' for role in ('A1','A2'))
    hosts_map = view.get('hosts',{})
    all_hosts_ok = all(hosts_map.get(role,{}).get('status')=='observed' for role in ('A1','A2','B1','B2','C'))
    db_ok = view.get('database',{}).get('status')=='available'
    storage_ok = view.get('storage',{}).get('status')=='available'
    def can_resolve(code, scope):
        if not fresh:
            return False
        if scope in ('A1','A2','B1','B2','C'):
            return hosts_map.get(scope,{}).get('status')=='observed'
        if code.startswith('PG_') or scope == 'database':
            return db_ok and hosts_map.get('B1',{}).get('status')=='observed'
        if code.startswith('NAS_') or scope in ('nas','storage'):
            return storage_ok
        if code.startswith(('EW_','QUEUE_','GATEWAY_','HTTP_')):
            return observers_ok
        return observers_ok and all_hosts_ok and db_ok and storage_ok
    for key,r in existing.items():
        if key not in found and now-r['last_seen'] >= 90 and can_resolve(key[0], key[1]):
            c.execute('UPDATE maimi_monitor.diagnostic_alerts SET resolved_at=%s WHERE id=%s',(now,r['id']))
            events.append((now,'monitor','alert-'+str(r['id']),'INFO','ALERT_RESOLVED',1))
    add_events(c,events)

def collect(view, now=None):
    now = int(time.time() if now is None else now)
    with connect() as c:
        add_events(c,pending(now))
        add_events(c,request_trace.recent(now))
        # Coverage measures collection of gateway events, not upstream health.
        for source in GATEWAY_SOURCES:
            marker(c,source,now)
        if not c.execute('SELECT pg_try_advisory_xact_lock(1010626) AS held').fetchone()['held']:
            return
        last = c.execute("SELECT value FROM maimi_monitor.state WHERE name='diagnostic:monitor'").fetchone()
        if last and now-last['value']<40:
            return
        marker(c,'monitor',now)
        monitor_alerts(c,view,now)
        for source,schema in (('personal-cloud-manager','platform'),('execution-manager','execution')):
            try:
                with c.transaction():
                    data = c.execute(f'''SELECT (extract(epoch FROM created_at)::bigint / 60)*60 AS bucket,
                        event_type AS code,count(*) AS n FROM (SELECT created_at,event_type
                        FROM {schema}.worker_runtime_events ORDER BY event_id DESC LIMIT 4096) AS recent
                        WHERE created_at > to_timestamp(%s) AND event_type IN ('READY','UNCERTAIN','RELEASED','STOPPING')
                        GROUP BY 1,2''',(now-600,))
                    add_events(c, [(r['bucket'],source,'cluster','WARN' if r['code']=='UNCERTAIN' else 'INFO',r['code'],r['n']) for r in data])
                    marker(c,source,now)
            except Exception:
                pass  # A source permission failure must not erase other evidence or claim coverage.
        try:
            with c.transaction():
                slow=c.execute('SELECT maimi_monitor.slow_active_count() AS n').fetchone()['n']
                if slow:
                    add_events(c,[(now//60*60,'postgres','database','WARN','PG_ACTIVE_SLOW',slow)])
                marker(c,'postgres',now)
        except Exception:
            pass
        backup_rows=[]
        for role,backup in view.get('database_backup_hosts',{}).items():
            if role not in ('B1','B2') or not isinstance(backup,dict):
                continue
            for key,code in [('last_success_at','BACKUP_OK'),('restore_verified_at','RESTORE_VERIFIED'),
                             ('last_attempt_at','BACKUP_FAILED')]:
                value=backup.get(key)
                if type(value) not in (int,float) or not now-30*DAY <= value <= now+5:
                    continue
                if key=='last_attempt_at' and backup.get('status')!='failed':
                    continue
                if key=='restore_verified_at' and backup.get('restore_status')!='verified':
                    continue
                backup_rows.append((int(value),'backup',role,'ERROR' if code=='BACKUP_FAILED' else 'INFO',code,1))
        add_events(c,backup_rows)
        if any(b.get('status') in ('available','failed','stale') for b in view.get('database_backup_hosts',{}).values() if isinstance(b,dict)):
            marker(c,'backup',now)
        if not last or now//300!=last['value']//300:
            c.execute('DELETE FROM maimi_monitor.diagnostic_events WHERE observed<%s',(now-30*DAY,))
            c.execute('DELETE FROM maimi_monitor.diagnostic_alerts WHERE resolved_at<%s',(now-30*DAY,))
            c.execute('''DELETE FROM maimi_monitor.diagnostic_events WHERE id IN
                (SELECT id FROM maimi_monitor.diagnostic_events ORDER BY observed DESC,id DESC OFFSET 30000)''')

def acknowledge(identifier, employee):
    now = int(time.time())
    with connect() as c:
        r=c.execute('SELECT id,acknowledged_at,resolved_at FROM maimi_monitor.diagnostic_alerts WHERE id=%s FOR UPDATE',
                    (identifier,)).fetchone()
        if not r:
            return None
        if r['acknowledged_at'] is None and r['resolved_at'] is None:
            c.execute('UPDATE maimi_monitor.diagnostic_alerts SET acknowledged_at=%s,acknowledged_by=%s WHERE id=%s',
                      (now,owner_key(employee),identifier))
            add_events(c,[(now,'monitor','alert-'+str(identifier),'INFO','ALERT_ACKNOWLEDGED',1)])
            r['acknowledged_at']=now
        return r

def read(*, alerts, source, level, status, keyword, since, until, page, page_size):
    # Both search and pagination see the same incident as the returned row,
    # including events written before this join existed. A missing incident
    # still has a visible lifecycle event, with its original reference.
    scope = """CASE WHEN a.code='NAS_BACKUP_UNKNOWN' AND a.scope='cluster'
                    THEN 'nas' ELSE a.scope END"""
    if alerts:
        table=f"""(SELECT a.id,a.level,a.code,{scope} AS scope,a.first_seen,a.last_seen,
                   a.acknowledged_at,a.resolved_at FROM maimi_monitor.diagnostic_alerts a) AS entries"""
    else:
        table=f"""(SELECT e.id,e.level,e.code,e.scope,e.observed,e.source,e.occurrences,
                   a.code AS alert_code,{scope} AS alert_scope
                   FROM maimi_monitor.diagnostic_events e
                   LEFT JOIN maimi_monitor.diagnostic_alerts a
                   ON e.source='monitor' AND e.scope='alert-' || a.id::text) AS entries"""
    ts = 'last_seen' if alerts else 'observed'
    clauses,params=[ts+' BETWEEN %s AND %s'],[since,until]
    if level!='all':
        clauses.append('level=%s'); params.append(level)
    if not alerts and source!='all':
        clauses.append('source=%s'); params.append(source)
    if alerts and status!='all':
        clauses.append({'open':'resolved_at IS NULL AND acknowledged_at IS NULL',
                        'acknowledged':'resolved_at IS NULL AND acknowledged_at IS NOT NULL',
                        'resolved':'resolved_at IS NOT NULL'}[status])
    if keyword:
        # Literal substrings, including non-English titles; '%' and '_' cannot expand a scan.
        codes=[code for code,label in TITLES.items() if keyword.casefold() in (code+' '+label).casefold()]
        matches=['code=ANY(%s::text[])','strpos(lower(scope),lower(%s))>0']
        params.extend([codes,keyword])
        if not alerts:
            matches.extend(['strpos(lower(source),lower(%s))>0','alert_code=ANY(%s::text[])',
                            'strpos(lower(alert_scope),lower(%s))>0'])
            params.extend([keyword,codes,keyword])
        clauses.append('('+' OR '.join(matches)+')')
    fields=('id,scope,code,level,first_seen,last_seen,acknowledged_at,resolved_at' if alerts else
            'id,observed AS time,scope,code,level,source,occurrences,alert_code,alert_scope')
    predicate=' WHERE '+' AND '.join(clauses)
    with connect() as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        total=c.execute('SELECT count(*) AS n FROM '+table+predicate,params).fetchone()['n']
        data=list(c.execute(f'SELECT {fields} FROM '+table+predicate+f' ORDER BY {ts} DESC,id DESC LIMIT %s OFFSET %s',
                            [*params,page_size,(page-1)*page_size]))
        markers={r['name'][11:]:r['value'] for r in c.execute(
            "SELECT name,value FROM maimi_monitor.state WHERE name LIKE 'diagnostic:%'")}
    for row in data:
        row['summary']=TITLES.get(row['code'],'运行状态待检查')
        row['section']=SECTIONS.get(row.get('source'),'alert')
        if alerts:
            row['status']='resolved' if row['resolved_at'] else 'acknowledged' if row['acknowledged_at'] else 'open'
        incident = row['code'] if alerts else row.get('alert_code')
        if incident:
            if not alerts:
                row['summary'] += ' · ' + TITLES.get(incident,'巡检告警')
            if incident in GUIDES:
                row['suggested_action'] = GUIDES[incident][1]
    now=int(time.time())
    coverage={s:{'sampled_at':markers.get(s),'status':'observed' if now-markers.get(s,0)<=180 else
                  'stale' if s in markers else 'unavailable'} for s in SOURCES}
    return {'items':data,'total':total,'page':page,'page_size':page_size,'coverage':coverage}

