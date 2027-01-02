"""Monotonic Redis failover gated by PostgreSQL and authenticated Sentinel quorum.

The expiring cache stores only routing hints. Every result is fenced against the
authoritative epoch and acknowledged replication offset before it leaves the gateway.
"""
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import re
import threading
import time

import psycopg
from psycopg_pool import PoolTimeout, TooManyRequests
import redis

from . import db_pool
from .shared_redis import METHODS, SharedStateUnavailable

_probes=ThreadPoolExecutor(max_workers=16,thread_name_prefix="maimi-sentinel")
_calls=ThreadPoolExecutor(max_workers=5,thread_name_prefix="maimi-redis")
_pending=threading.BoundedSemaphore(32)
_id=re.compile(r'[a-f0-9]{40}')
_table='platform.redis_security_watermark'
_read=f'SELECT * FROM {_table} WHERE cluster_name=%s'

def fail():
    raise SharedStateUnavailable('shared_state_primary_unverified')

@dataclass(frozen=True)
class Target:
    epoch:int
    host:str
    port:int
    process:str

def vote(item,allowed):
    if not isinstance(item,dict) or item.get('is_sdown') or item.get('is_odown') or not item.get('is_master'):
        return None
    host=item.get('ip')
    epoch,port,process=item.get('config-epoch'),item.get('port'),item.get('runid')
    if not isinstance(host,str) or (host.lower(),port) not in allowed or type(epoch) is not int or epoch<0 or not isinstance(process,str) or not _id.fullmatch(process):
        return None
    return Target(epoch,host.lower(),port,process)

class Quorum:
    def __init__(self,clients,config):
        self.clients=clients
        self.config=config
        self.lock=threading.Lock()
        self.cached=None
        self.expires=0

    def invalidate(self):
        with self.lock:self.expires=0

    def discover(self,fresh=False):
        with self.lock:
            if not fresh and self.cached and time.monotonic()<self.expires:
                return self.cached
            pending=[_probes.submit(c.sentinel_master,self.config['name']) for c in self.clients]
            votes=Counter()
            try:
                for job in as_completed(pending):
                    try:found=vote(job.result(),self.config['allowed'])
                    except (redis.RedisError,OSError):continue
                    if found:
                        votes[found]+=1
                        if votes[found]>len(self.clients)//2:
                            self.cached=found
                            self.expires=time.monotonic()+.75
                            return found
            finally:
                for job in pending:job.cancel()
            fail()

def proof(client,target):
    info=client.execute_command('INFO','server','replication')
    if info.get('run_id')!=target.process or info.get('role')!='master':
        fail()
    repl=info.get('master_replid')
    if not isinstance(repl,str) or not _id.fullmatch(repl):
        fail()
    offset=info.get('master_repl_offset')
    if type(offset) is not int or offset<0:
        fail()
    return repl,offset,info.get('master_replid2'),info.get('second_repl_offset',-1)

def identity(row):
    return Target(row['config_epoch'],row['host'],row['port'],row['process_id']) if row else None

def precedes(row,target,observed):
    repl,offset,previous,limit=observed
    if target.epoch<=row['config_epoch'] or offset<row['confirmed_offset']:
        return False
    # Redis's secondary offset is the next stream byte after the common history.
    return repl==row['replication_id'] or (previous==row['replication_id'] and type(limit) is int and limit>row['confirmed_offset'])

class SecureRedis:
    def __init__(self,config,data_options,sentinel_options,transaction=db_pool.fence_transaction):
        self.config=config
        self.transaction=transaction
        self.sentinels=[redis.Redis(host=h,port=p,**sentinel_options) for h,p in config['sentinels']]
        self.quorum=Quorum(self.sentinels,config)
        self.nodes={(h,p):redis.Redis(host=h,port=p,**data_options) for h,p in config['allowed']}

    def _lock(self,conn,exclusive):
        key='maimi.redis.fence.'+self.config['name']
        fn='pg_advisory_xact_lock' if exclusive else 'pg_advisory_xact_lock_shared'
        conn.execute("SET LOCAL lock_timeout = '2s'")
        conn.execute("SET LOCAL synchronous_commit = on")
        conn.execute('SELECT '+fn+'(hashtextextended(%s,0))',(key,))

    def _advance(self,target):
        name=self.config['name']
        with self.transaction() as conn:
            self._lock(conn,True)
            if self.quorum.discover(fresh=True)!=target:fail()
            row=conn.execute(_read,(name,)).fetchone()
            if identity(row)==target:return
            with self.nodes[(target.host,target.port)].client() as client:
                observed=proof(client,target)
            repl,offset=observed[:2]
            vals=(target.epoch,target.host,target.port,target.process,repl,offset)
            if row is None:
                if target.epoch!=self.config['epoch'] or target.process!=self.config['run_id']:
                    fail()
                conn.execute(f'INSERT INTO {_table}(cluster_name,config_epoch,host,port,process_id,replication_id,confirmed_offset) VALUES (%s,%s,%s,%s,%s,%s,%s)',(name,*vals))
            else:
                if not row['rotation_enabled'] or not precedes(row,target,observed):fail()
                conn.execute(f'UPDATE {_table} SET (config_epoch,host,port,process_id,replication_id,confirmed_offset)=(%s,%s,%s,%s,%s,%s) WHERE cluster_name=%s',(*vals,name))

    def invoke(self,method,*args,**kwargs):
        if method not in METHODS:raise AttributeError(method)
        name=self.config['name']
        try:
            target=self.quorum.discover()
            for attempt in range(2):
                with self.transaction() as conn:
                    self._lock(conn,False)
                    row=conn.execute(_read,(name,)).fetchone()
                    if identity(row)==target:
                        with self.nodes[(target.host,target.port)].client() as client:
                            before=proof(client,target)
                            if before[0]!=row['replication_id'] or before[1]<row['confirmed_offset']:fail()
                            # Never retry the user command after issuing it.
                            value=getattr(client,method)(*args,**kwargs)
                            after=proof(client,target)
                        if after[0]!=before[0] or after[1]<before[1]:fail()
                        if after[1]>row['confirmed_offset']:
                            conn.execute(f'UPDATE {_table} SET confirmed_offset=%s WHERE cluster_name=%s AND confirmed_offset<%s',(after[1],name,after[1]))
                        return value
                if attempt==0:self._advance(target)
            fail()
        except (SharedStateUnavailable,redis.RedisError,psycopg.Error,OSError,PoolTimeout,TooManyRequests):
            self.quorum.invalidate()
            raise SharedStateUnavailable('shared_state_primary_unverified') from None

    def __getattr__(self,name):
        if name not in METHODS:raise AttributeError(name)
        return lambda *a,**kw:self.invoke(name,*a,**kw)

    def close(self):
        for client in [*self.sentinels,*self.nodes.values()]:client.close()

class AsyncSecureRedis:
    def __init__(self,client):
        self.client=client
        self.pending=set()

    def __getattr__(self,name):
        if name not in METHODS:raise AttributeError(name)
        async def call(*args,**kwargs):
            if not _pending.acquire(blocking=False):
                raise SharedStateUnavailable('shared_state_capacity')
            def bounded():
                try:return self.client.invoke(name,*args,**kwargs)
                finally:_pending.release()
            try:future=_calls.submit(bounded)
            except BaseException:
                _pending.release()
                raise
            # The operation owns its slot through completion even if the HTTP
            # request is cancelled; the connection cannot be reused in flight.
            wrapped = asyncio.wrap_future(future)
            self.pending.add(wrapped)
            wrapped.add_done_callback(self.pending.discard)
            return await asyncio.shield(wrapped)
        return call

    async def aclose(self):
        if self.pending:
            await asyncio.gather(*tuple(self.pending),return_exceptions=True)
        await asyncio.to_thread(self.client.close)
