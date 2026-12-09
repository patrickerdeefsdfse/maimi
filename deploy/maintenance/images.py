"""Conservative node-local GC of aged, unreferenced Maimi image registrations."""
import collections
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

role, mode = sys.argv[2:]
assert role in ('A1','A2','C') and mode in ('check','apply','periodic')
base=Path('/data/maimi-production')
binary=str(base/'bin/k3s')
ctr=[binary,'ctr','--address','/run/k3s/containerd/containerd.sock','--namespace','k8s.io']
cri=[binary,'crictl','--runtime-endpoint','unix:///run/k3s/containerd/containerd.sock']
k=[binary,'kubectl','--kubeconfig='+str(base/'etc/admin.kubeconfig')]
blobs=base/'k3s/agent/containerd/io.containerd.content.v1.content/blobs/sha256'
sha=re.compile(r'sha256:[0-9a-f]{64}')
business=re.compile(r'^docker\.io/library/maimi-[a-zA-Z0-9_.-]+(?:[:@].+)?$')
def run(*args):
    p=subprocess.run(args,capture_output=True,timeout=25,env={**os.environ,'K3S_DATA_DIR':str(base/'k3s')})
    if p.returncode:
        kind=next((a for a in ('images','ps','cm','deploy,rs,ds,sts,pod,job,cronjob,rc') if a in args),'unknown').split(',')[0]
        raise RuntimeError('PROBE_image_query_'+kind+'_'+str(p.returncode)+'_'+('denied' if 'forbidden' in p.stderr.decode().lower() else 'failed'))
    return p.stdout.decode()
def registry():
    groups=collections.defaultdict(set)
    for line in run(*ctr,'images','list').splitlines()[1:]:
        name,_,digest,*_=line.split()
        assert sha.fullmatch(digest)
        groups[digest].add(name)
    return groups
def pins():
    # Consume only actual image fields, plus the admission objects embedded in config maps.
    refs=run(*k,'get','deploy,rs,ds,sts,pod,job,cronjob,rc','-A','-o','jsonpath={..image}{" "}{..imageID}')
    template='go-template={{range .items}}{{with .data}}{{with index . "image-admission.json"}}{{.}}{{"\\n"}}{{end}}{{end}}{{end}}'
    adm=run(*k,'get','cm','-n','maimi-production','-o',template)
    adm+=run(*k,'get','cm','-n','maimi-production-execution','-o',template)
    assert 'maimi' in refs and 'worker_image' in adm
    # Projected config sometimes names e.g. a tool image outside the admission list.
    # Filter locally without persisting any ConfigMap payload or environment file.
    for ns in ('maimi-production','maimi-production-execution','maimi-production-runtime','maimi-production-storage'):
        objects=json.loads(run(*k,'get','cm','-n',ns,'-o','json'))
        for cm in objects['items']:
            for name,value in (cm.get('data') or {}).items():
                adm+=' '+' '.join(sha.findall(value))
                refs+=' '+' '.join(re.findall(r'(?:docker\.io/library/)?maimi-[a-z0-9_.-]+:[a-zA-Z0-9_.-]+',value))
    cs=json.loads(run(*cri,'ps','-a','-o','json'))['containers']
    pinned=set(sha.findall(refs+' '+adm))
    refnames=set(refs.split())
    refnames.update('docker.io/library/'+n for n in tuple(refnames) if n.startswith('maimi-'))
    for entry in cs:
        pinned.update(sha.findall(entry.get('imageRef','')+' '+entry['image']['image']))
        refnames.add(entry['image']['image'])
    # Approved offline operators can additionally pin pending releases by digest.
    extra=base/'ops-maintenance/image-pins'
    if extra.is_dir():
        for p in extra.glob('*.sha256'):
            pinned.update(sha.findall(p.read_text()))
    return pinned,refnames
def eligible(groups,pinned,names):
    found={}; floor=time.time()-14*86400
    for digest,aliases in groups.items():
        if digest in pinned or any(a in names or a in pinned for a in aliases):continue
        named=[a for a in aliases if not sha.fullmatch(a)]
        if not named or not all(business.fullmatch(a) for a in named):continue
        manifest=blobs/digest[7:]
        if not manifest.is_file() or manifest.stat().st_mtime>=floor:continue
        m=json.loads(manifest.read_bytes())
        if 'config' not in m or m['config']['digest'] in pinned:continue
        found[digest]=sorted(aliases)
    return found

lockdir=base/'ops-maintenance/image-gc'
lockdir.mkdir(parents=True,exist_ok=True,mode=0o700)
with (lockdir/'lock').open('a') as handle:
    fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
    groups=registry(); pinned,names=pins(); candidates=eligible(groups,pinned,names)
    start=shutil.disk_usage('/data').free
    old={d:sorted(a) for d,a in groups.items() if d in pinned or set(a)&(names|pinned)}
    changed=[]
    if mode!='check' and candidates:
        # Re-read definitions immediately before removing exact old registration names.
        now=registry(); p2,n2=pins(); final=eligible(now,p2,n2)
        selected={d:aa for d,aa in candidates.items() if final.get(d)==aa}
        if selected:
            run(*ctr,'images','remove',*[alias for aliases in selected.values() for alias in aliases])
            changed=sorted(selected)
    end=registry()
    assert all(d in end and set(aa)<=end[d] for d,aa in old.items())
    receipt=dict(role=role,mode=mode,unix=time.time(),registrations_before=sum(map(len,groups.values())),
        registrations_after=sum(map(len,end.values())),manifests_before=len(groups),manifests_after=len(end),
        eligible_manifests=len(candidates),registered_protected_groups=len(old),removed_manifests=changed,
        free_bytes_before=start,free_bytes_after=shutil.disk_usage('/data').free)
    if mode!='check':
        (lockdir/'last.json').write_text(json.dumps(receipt))
    print(json.dumps(receipt))
