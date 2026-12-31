import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

role,mode,encoded,hostsum,aggsum=sys.argv[2:]
root=Path('/data/maimi-production/monitoring')
code=root/'code'
backup=Path('/data/maimi-production/ops-maintenance/round4/config-before')
assert mode=='apply'
backup.mkdir(parents=True,exist_ok=True,mode=0o700)
def store(name,data):
    path=code/name
    compile(data,str(path),'exec')
    if path.exists() and path.read_bytes()==data:return
    if path.exists() and not (backup/name).exists():
        shutil.copy2(path,backup/name)
        (backup/name).chmod(0o600)
    tmp=path.with_suffix('.round4')
    tmp.write_bytes(data)
    tmp.chmod(0o644)
    os.replace(tmp,path)
def replace(name,before,after,expected):
    path=code/name
    raw=path.read_bytes()
    if after.encode() in raw:return
    assert hashlib.sha256(raw).hexdigest()==expected and raw.count(before.encode())==1
    store(name,raw.replace(before.encode(),after.encode()))
module=base64.b64decode(encoded,validate=True)
ns={}
exec(compile(module,'maimi_ops_health.py','exec'),ns)
def fixture(used):
    return ns['diagnostic_alerts']({'B1':{'status':'observed','redis_memory':{'status':'observed','used_bytes':used,'used_percent':used,'limit_bytes':100}}})
assert not fixture(69) and fixture(70)[0]['severity']=='warning' and fixture(90)[0]['severity']=='critical'
head=" if role in ('B1','B2'):result['postgres']=observed(postgres)"
updated=head+"""
 if role in ('B1','B2'):
  from maimi_ops_health import redis_memory
  try:
   result['redis_memory']=redis_memory(HOSTS[role][1])
  except Exception:
   result['redis_memory']={'status':'unavailable'}
"""
# Replace only the exact previously installed round4 hook. Install a missing
# module before its first use, but retire the old caller before an upgrade.
host=(code/'host_collect.py').read_bytes()
before=head
if head.encode()+b"\n from maimi_ops_health import redis_memory" in host:
    start=host.index(head.encode())+len(head)
    previous=host[start:start+310]
    if hashlib.sha256(previous).hexdigest()!='9c59fdefa8e414b1c125b1a8256fb4302e221a97369bdb93f9e671534eb439ca':
        raise RuntimeError('unrecognized host monitor hook')
    before+=previous.decode()
if not (code/'maimi_ops_health.py').exists():
    store('maimi_ops_health.py',module)
replace('host_collect.py',before,updated,hostsum)
store('maimi_ops_health.py',module)
if role in ('A1','A2'):
    hook=" out['alerts']=alerts(out)"
    replace('aggregate.py',hook,hook+"\n from maimi_ops_health import diagnostic_alerts\n out['alerts'].extend(diagnostic_alerts(out['hosts']))",aggsum)
def run(*args):return subprocess.check_output(args,stderr=subprocess.PIPE,timeout=45)
run('systemctl','start','maimi-monitor-host.service')
sample=json.loads((root/'host.json').read_bytes())
assert sample.get('role')==role
result=sample.get('redis_memory')
if role in ('B1','B2'):
    assert result and result.get('status') in ('observed','unavailable')
else:
    assert result is None
print(json.dumps(dict(sample=result,applied_sha=hashlib.sha256(module).hexdigest(),threshold_tests=3)))
