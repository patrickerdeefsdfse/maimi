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
store('maimi_ops_health.py',module)
head=" if role in ('B1','B2'):result['postgres']=observed(postgres)"
replace('host_collect.py',head,head+"""
 from maimi_ops_health import redis_memory, search_egress
 try:
  if role in ('B1','B2'):
   result['redis_memory']=redis_memory(HOSTS[role][1])
  else:
   result['search_egress']=search_egress()
 except Exception:
  result['redis_memory' if role in ('B1','B2') else 'search_egress']={'status':'unavailable'}
""",hostsum)
if role in ('A1','A2'):
    hook=" out['alerts']=alerts(out)"
    replace('aggregate.py',hook,hook+"\n from maimi_ops_health import diagnostic_alerts\n out['alerts'].extend(diagnostic_alerts(out['hosts']))",aggsum)
def run(*args):return subprocess.check_output(args,stderr=subprocess.PIPE,timeout=45)
run('systemctl','start','maimi-monitor-host.service')
sample=json.loads((root/'host.json').read_bytes())
result=sample.get('redis_memory') or sample.get('search_egress')
assert result and result.get('status') in ('reachable','unreachable','observed','unavailable')
print(json.dumps(dict(sample=result,applied_sha=hashlib.sha256(module).hexdigest(),threshold_tests=3)))
