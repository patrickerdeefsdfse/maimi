"""Observe slow-query fingerprints and timings only. Never selects SQL, parameters or identities."""
import json, os, sys, time

from datetime import datetime,timezone
from pathlib import Path
import psycopg2
from psycopg2 import OperationalError

DSN="connect_timeout=3 application_name=maimi_slow_observer options='-c default_transaction_read_only=on -c statement_timeout=1500'"
SQL="""SELECT pid, query_start, query_id,
            (extract(epoch from statement_timestamp() - query_start)*1000)::bigint
       FROM pg_stat_activity
       WHERE datname=current_database() AND backend_type='client backend' AND state='active'
         AND pid<>pg_backend_pid() AND query_start<=statement_timestamp()-interval '500 milliseconds'
       ORDER BY query_start LIMIT 256"""
state=Path('/var/lib/maimi-slow-observer');path=state/'latest.json'
os.umask(0o077)
def flush(counts, polls, began):
    target=state/'latest.new'
    obj=dict(start_utc=began,end_utc=datetime.now(timezone.utc).isoformat(),polls=polls,
             threshold_ms=500,period_ms=250,observed_executions=sum(g[0] for g in counts.values()),
             fingerprints=[{'query_id':key,'count':n,'max_observed_ms':ms} for key,(n,ms) in sorted(counts.items(),key=lambda v:-v[1][1])[:20]])
    target.write_text(json.dumps(obj,separators=(',',':'))+'\n')
    os.replace(target,path)
    # Only the safe aggregate is logged. The bounded local journal retains these minute snapshots.
    if obj['observed_executions']:print(json.dumps(obj,separators=(',',':')),flush=True)

def main():
    counts={};active=set();polls=0;last_flush=time.monotonic()
    began=datetime.now(timezone.utc).isoformat();connection=None
    while True:
        try:
            if connection is None:connection=psycopg2.connect(DSN, host=os.environ["MAIMI_POSTGRES_SOCKET"], dbname=os.environ["MAIMI_POSTGRES_DATABASE"]);connection.autocommit=True
            with connection.cursor() as cur:
                cur.execute(SQL);rows=cur.fetchall()
            seen=set();polls+=1
            for pid,start,query_id,ms in rows:
                key=(pid,start);seen.add(key)
                fingerprint=str(query_id) if query_id is not None else 'unavailable'
                group=counts.setdefault(fingerprint,[0,0]);group[1]=max(group[1],ms)
                if key not in active:group[0]+=1
            active=seen
        except psycopg2.Error:
            if connection is not None:connection.close()
            connection=None
            time.sleep(2)
        if time.monotonic()-last_flush>=60:
            flush(counts,polls,began)
            counts={};polls=0;began=datetime.now(timezone.utc).isoformat();last_flush=time.monotonic()
        time.sleep(.25)
if __name__=='__main__':main()
