"""Produce a portable Kustomize base and render an explicit, site-private overlay."""
import argparse
import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path


NAMESPACES = ('maimi-production', 'maimi-production-execution')
KINDS = 'deployments,services,networkpolicies,poddisruptionbudgets,configmaps'
KUSTOMIZATION = {'apiVersion': 'kustomize.config.k8s.io/v1beta1', 'kind': 'Kustomization'}
RUNTIME_ANNOTATIONS = {
    'kubectl.kubernetes.io/last-applied-configuration', 'deployment.kubernetes.io/revision',
    'kubectl.kubernetes.io/restartedAt', 'objectset.rio.cattle.io/applied',
}


def write(path, obj):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)+'\n', encoding='utf8')


def kubectl(*args):
    command = json.loads(os.environ.get('MAIMI_KUBECTL_JSON', '["kubectl"]'))
    return subprocess.check_output([*command,*args], timeout=120, stderr=subprocess.DEVNULL)


def clean(resource):
    meta = resource['metadata']
    canonical = {k: v for k,v in resource.items() if k not in ('metadata','status')}
    canonical['metadata'] = {k:meta[k] for k in ('name','namespace','labels') if k in meta}
    for obj in (canonical['metadata'], canonical.get('spec',{}).get('template',{}).get('metadata',{})):
        original = meta.get('annotations',{}) if obj is canonical['metadata'] else obj.pop('annotations',{})
        kept = {k:v for k,v in original.items() if k not in RUNTIME_ANNOTATIONS}
        if kept: obj['annotations'] = kept
        obj.pop('creationTimestamp',None)
    return canonical


def pointer(parts):
    return '/'+'/'.join(str(p).replace('~','~0').replace('/','~1') for p in parts)


def redact(value, parts, bindings):
    key = parts[-1] if parts else None
    shape = None
    if key in ('data','binaryData') and len(parts)==1:
        shape = {}
    elif key in ('command','args') and isinstance(value,list):
        shape = ['sh'] if key=='command' else ['-c','true']
    elif len(parts)>2 and parts[-3]=='env' and key=='value':
        shape = 'site-value'
    elif key in ('clusterIP','clusterIPs'):
        shape = '10.0.0.10' if key=='clusterIP' else ['10.0.0.10']
    elif key in ('cidr','except'):
        shape = '192.0.2.0/24' if key=='cidr' else ['192.0.2.128/25']
    elif key=='path' and 'hostPath' in parts:
        shape = '/srv/site-config'
    elif key=='annotations' and isinstance(value,dict):
        shape = {k:'site-managed' for k in value}
    elif isinstance(value,str) and re.search(r'(?:\b(?:\d{1,3}\.){3}\d{1,3}\b|(?:https?|ssh)://|\bcsjd-|\bM\d{8}\b|\.megmeet\.com\b|\bBEGIN [A-Z ]+\b|\b[A-Za-z0-9+/]{100,}={0,2})',value,re.I):
        shape = 'site-value'
    if shape is not None:
        bindings[pointer(parts)] = value
        return shape
    if isinstance(value,dict):
        return {k:redact(v,parts+[k],bindings) for k,v in value.items()}
    if isinstance(value,list):
        return [redact(v,parts+[i],bindings) for i,v in enumerate(value)]
    return value


def workspace_resource(resource):
    """Per-workspace services are reconciled by the manager and can outlive their Pod."""
    metadata = resource.get('metadata', {})
    return ('maimi.megmeet.com/owner' in metadata.get('labels', {}) or
            bool(re.fullmatch(r'mmw-[0-9a-f]{32}-g[0-9]+', metadata.get('name', ''))))


def capture(destination, site_values=None):
    """List only managed resource kinds. Secret objects are never selected."""
    resources = []
    bindings = {}
    private = {}
    controllers = {}
    for ns in NAMESPACES:
        data = json.loads(kubectl('-n',ns,'get',KINDS,'-o','json'))['items']
        for r in data:
            if workspace_resource(r):
                continue
            name,kind = r['metadata']['name'],r['kind']
            ident='/'.join((ns,kind,name))
            if kind=='ConfigMap' and name=='kube-root-ca.crt':
                controllers[ident]='Kubernetes root CA publisher'
                continue
            if r['metadata'].get('ownerReferences'):
                controllers[ident]='controller-owned object'
                continue
            canonical = clean(r)
            if kind=='ConfigMap' and name.startswith('maimi-host-sample-'):
                canonical.pop('data',None)
                canonical.pop('binaryData',None)
                controllers[ident+'/data']='node telemetry writer'
            bound = {}
            template = redact(canonical,[],bound)
            relative = ident+'.json'
            resources.append(relative)
            write(destination/'base'/relative,template)
            if bound:
                bindings[ident] = sorted(bound)
                if site_values is not None: private[ident]=bound
    write(destination/'base/kustomization.yaml',{**KUSTOMIZATION,'resources':sorted(resources)})
    write(destination/'bindings.json',bindings)
    write(destination/'controllers.json',controllers)
    write(destination/'overlays/fixture/kustomization.yaml',{**KUSTOMIZATION,'resources':['../../base']})
    if site_values is not None:
        write(site_values,private)
    return len(resources)


def render(source, site_values, target):
    if os.name=='posix' and stat.S_IMODE(site_values.stat().st_mode)&0o077:
        raise ValueError('site values must be readable only by their owner')
    schema=json.loads((source/'bindings.json').read_bytes())
    values=json.loads(site_values.read_bytes())
    if set(schema)!=set(values) or any(set(paths)!=set(values[ident]) for ident,paths in schema.items()):
        raise ValueError('site values do not match template bindings')
    target.mkdir(mode=0o700,parents=True,exist_ok=False)
    shutil.copytree(source/'base',target/'base')
    patches=[]
    for ident,paths in sorted(schema.items()):
        ns,kind,name=ident.split('/')
        operations=[{'op':'replace','path':p,'value':values[ident][p]} for p in paths]
        # Kustomize matches names as regex; quote dots and all other metacharacters.
        patches.append({'target':{'namespace':re.escape(ns),'kind':kind,'name':re.escape(name)},'patch':json.dumps(operations)})
    write(target/'overlays/production/kustomization.yaml',{**KUSTOMIZATION,'resources':['../../base'],'patches':patches})


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    group=parser.add_subparsers(dest='operation',required=True)
    snap=group.add_parser('capture')
    snap.add_argument('output',type=Path)
    snap.add_argument('--private-values',type=Path)
    make=group.add_parser('render')
    make.add_argument('--base',type=Path,default=Path(__file__).resolve().parent)
    make.add_argument('--values',type=Path,required=True)
    make.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.operation=='capture':
        if args.output.exists(): raise ValueError('capture destination must be new')
        if args.private_values and (args.private_values.exists() or args.private_values.resolve().is_relative_to(args.output.resolve())):
            raise ValueError('use a new private values path outside the source tree')
        print(capture(args.output,args.private_values))
    else:
        render(args.base,args.values,args.output)


if __name__=='__main__':
    main()
