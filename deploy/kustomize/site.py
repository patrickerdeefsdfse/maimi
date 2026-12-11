"""Produce a portable Kustomize base and render an explicit, site-private overlay."""
import argparse
import ipaddress
import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path, PurePosixPath


NAMESPACES = ('maimi-production', 'maimi-production-execution')
EW_POLICY = 'maimi-production/NetworkPolicy/gateway-to-ew-readonly'
EW_CIDR = '/spec/egress/0/to/0/ipBlock/cidr'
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
    if isinstance(value,dict) and len(parts)>=2 and parts[-2]=='env' and any(
        value == {'name':f'MAIMI_EW_{service.upper()}_API_KEY_FILE','value':f'/run/maimi-ew/{service}/api-key'}
        for service in ('material','kb')
    ):
        return value  # Constant projected mount paths contain no site addresses or key material.
    if len(parts) >= 3 and parts[-3] == 'matchExpressions' and key == 'key' and value == 'maimi.megmeet.com/network-mode':
        return value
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
            if ident == EW_POLICY:
                check_ew_address(bound[EW_CIDR])
                template['spec']['egress'][0]['to'][0]['ipBlock']['cidr']='192.0.2.1/32'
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


HISTORICAL_SQL = PurePosixPath("/app/migrations/004_tokenkey_default_model.sql")
BRAND_DIRECTORY = PurePosixPath("/app/app/plugin_admin_assets")


def check_gateway_mounts(pod_spec):
    volumes = {volume["name"]: volume for volume in pod_spec["volumes"]}
    gateway, = [c for c in pod_spec["containers"] if c["name"] == "gateway"]
    legacy = 0
    artwork = 0
    for mount in gateway.get("volumeMounts", []):
        path = PurePosixPath(mount["mountPath"])
        if (not path.is_absolute() or ".." in path.parts or path == PurePosixPath("/") or
                path.anchor != "/" or str(path) != mount["mountPath"]):
            raise ValueError("invalid gateway mount path")
        if not path.is_relative_to("/app"):
            continue
        volume = volumes[mount["name"]]
        if not mount.get("readOnly") or not mount.get("subPath") or mount.get("subPathExpr"):
            raise ValueError("application file mount must use a read-only fixed subPath")
        if path == HISTORICAL_SQL:
            items = volume.get("secret", {}).get("items", [])
            if len(items) != 1 or items[0]["path"] != mount["subPath"]:
                raise ValueError("historical migration requires single-key projection")
            legacy += 1
        elif (path.parent == BRAND_DIRECTORY and
              re.fullmatch(r"[a-zA-Z0-9_.-]+\.(?:jpg|jpeg|png|webp)", path.name) and
              "persistentVolumeClaim" in volume):
            artwork += 1
        else:
            raise ValueError("volume overlays a gateway application path")
    if legacy > 1:
        raise ValueError("duplicate historical migration mount")
    return {"code_overlays": 0, "historical_sql_mounts": legacy, "artwork_mounts": artwork}


def check_ew_address(value):
    endpoint = ipaddress.ip_network(value)
    if endpoint.version != 4 or endpoint.prefixlen != 32:
        raise ValueError('EW egress must specify a single IPv4 address with /32')


def render(source, site_values, target):
    if os.name=='posix' and stat.S_IMODE(site_values.stat().st_mode)&0o077:
        raise ValueError('site values must be readable only by their owner')
    schema=json.loads((source/'bindings.json').read_bytes())
    values=json.loads(site_values.read_bytes())
    if set(schema)!=set(values) or any(set(paths)!=set(values[ident]) for ident,paths in schema.items()):
        raise ValueError('site values do not match template bindings')
    if EW_POLICY in schema:
        check_ew_address(values[EW_POLICY][EW_CIDR])
    gateway = 'maimi-production/Deployment/gateway'
    gateway_path = source/'base'/ (gateway + '.json')
    if gateway_path.is_file():
        deployment = json.loads(gateway_path.read_bytes())
        for pointer, value in values.get(gateway, {}).items():
            cursor = deployment
            parts = [p.replace('~1','/').replace('~0','~') for p in pointer[1:].split('/')]
            for part in parts[:-1]:
                cursor = cursor[int(part)] if isinstance(cursor,list) else cursor[part]
            cursor[int(parts[-1]) if isinstance(cursor,list) else parts[-1]] = value
        check_gateway_mounts(deployment['spec']['template']['spec'])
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
