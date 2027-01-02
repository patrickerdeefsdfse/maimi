"""Produce a portable Kustomize base and render an explicit, site-private overlay."""
import argparse
import hashlib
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
GATEWAY = 'maimi-production/Deployment/gateway'
ENTRY_PEERS = 'MAIMI_ENTRY_PEERS'
DSH_RUNTIME = '0.3.0-rc.5'
CLOUD_DSH_RUNTIME = '0.4.0-rc.2'
MANAGERS = {
    'chat': 'maimi-production/Deployment/personal-cloud-manager',
    'execution': 'maimi-production-execution/Deployment/execution-manager',
}
GATEWAY_POLICY = 'maimi-production/NetworkPolicy/gateway'
MODEL_CIDR = '/spec/egress/12/to/0/ipBlock/cidr'
MATERIAL_POLICY = 'maimi-production/NetworkPolicy/gateway-to-ew-material-https-145'
MATERIAL_ORIGIN = 'MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN'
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
            if ident == GATEWAY:
                check_entry_peers(template['spec']['template']['spec'], bound)
            if ident == GATEWAY_POLICY:
                check_model_egress(canonical['spec'])
                for i, peer in enumerate(template['spec']['egress'][12]['to']):
                    peer['ipBlock']['cidr'] = f'192.0.2.{3+i}/32'
            if ident == EW_POLICY:
                check_ew_address(bound[EW_CIDR])
                template['spec']['egress'][0]['to'][0]['ipBlock']['cidr']='192.0.2.1/32'
            if ident == MATERIAL_POLICY:
                check_material_address(bound[EW_CIDR])
                template['spec']['egress'][0]['to'][0]['ipBlock']['cidr']='192.0.2.2/32'
                # A deployment-specific creation receipt belongs only in private values.
                template['metadata']['annotations'] = {}
                bound.setdefault('/metadata/annotations', {})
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
    try:
        endpoint = ipaddress.IPv4Network(value)
    except (ValueError, TypeError):
        raise ValueError('EW egress must specify a single routable IPv4 address with /32') from None
    ip = endpoint.network_address
    if (endpoint.prefixlen != 32 or value != str(endpoint) or ip.is_unspecified or ip.is_loopback
            or ip.is_link_local or ip.is_multicast or ip.is_reserved):
        raise ValueError('EW egress must specify a single routable IPv4 address with /32')


def check_public_worker_egress(settings):
    cidr = settings.get('/spec/egress/0/to/0/ipBlock/cidr')
    exceptions = settings.get('/spec/egress/0/to/0/ipBlock/except')
    try:
        base_net = ipaddress.IPv4Network(cidr)
    except (ValueError, TypeError):
        raise ValueError('invalid public worker egress cidr') from None
    if cidr != str(base_net) or not isinstance(exceptions, list) or not exceptions:
        raise ValueError('public worker egress requires explicit IPv4 except ranges')
    for item in exceptions:
        try:
            net = ipaddress.IPv4Network(item)
        except (ValueError, TypeError):
            raise ValueError('invalid public worker egress except cidr') from None
        if item != str(net):
            raise ValueError('invalid public worker egress except cidr')


def check_material_address(value):
    try:
        net = ipaddress.IPv4Network(value)
    except (ValueError, TypeError):
        raise ValueError('invalid material HTTPS destination') from None
    ip = net.network_address
    if (net.prefixlen != 32 or value != str(net) or ip.is_unspecified or ip.is_loopback
            or ip.is_link_local or ip.is_multicast or ip.is_reserved):
        raise ValueError('material HTTPS egress requires a single routable IPv4 /32')


def check_model_egress(spec):
    """The dedicated model rule may include a second peer during an address change."""
    rules = spec.get('egress', [])
    if len(rules) <= 12 or rules[12].get('ports') != [{'protocol': 'TCP', 'port': 443}]:
        raise ValueError('review the model HTTPS rule before rendering')
    peers = rules[12].get('to') or []
    if len(peers) not in (1, 2):
        raise ValueError('expected one or two model service addresses')
    seen = set()
    for peer in peers:
        value = peer.get('ipBlock', {}).get('cidr')
        if not isinstance(value, str) or peer != {'ipBlock': {'cidr': value}} or value in seen:
            raise ValueError('invalid or repeated model service peer')
        try:
            check_material_address(value)
        except ValueError as exc:
            raise ValueError('model HTTPS egress requires an approved IPv4 /32') from exc
        seen.add(value)


def material_options(source, schema, values):
    """Only the material origin and its policy are optional. Keep other pointers stable."""
    gateway = source/'base'/(GATEWAY+'.json')
    enabled = False
    remove_env = None
    if gateway.is_file():
        containers = json.loads(gateway.read_bytes())['spec']['template']['spec']['containers']
        for index, container in enumerate(containers):
            if container['name'] != 'gateway':
                continue
            env = container.get('env', [])
            for i, entry in enumerate(env):
                if entry['name'] != MATERIAL_ORIGIN:
                    continue
                base = f'/spec/template/spec/containers/{index}/env'
                path = f'{base}/{i}/value'
                if ([v['name'] for v in env[i+1:]] not in ([], [ENTRY_PEERS])
                        or path not in schema.get(GATEWAY, [])):
                    raise ValueError('unexpected settings after the material origin')
                data = values.get(GATEWAY, {})
                origin = data.get(path, '')
                if origin == '':
                    # Legacy values have no such pointer. Remove the entire env entry on render.
                    schema[GATEWAY].remove(path)
                    data.pop(path, None)
                    remove_env = f'{base}/{i}'
                    continue
                label = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
                match = re.fullmatch(rf'https://((?:{label}\.)+[a-z]{{2,63}})(?::443)?/?', origin) if isinstance(origin,str) else None
                if not match or len(match[1]) > 253 or match[1].endswith('.localhost'):
                    raise ValueError('material origin must be a reviewed HTTPS hostname on port 443')
                modes = [data.get(f'{base}/{j}/value') for j, item in enumerate(env) if item['name']=='IAM_IDENTITY_MODE']
                if modes != ['sso_tokenkey']:
                    raise ValueError('material login requires IAM sso_tokenkey')
                enabled = True
    if MATERIAL_POLICY not in values:
        return remove_env, schema.pop(MATERIAL_POLICY, None) is not None
    if not enabled or MATERIAL_POLICY not in schema:
        raise ValueError('material HTTPS egress requires an enabled gateway origin')
    settings = values[MATERIAL_POLICY]
    if not isinstance(settings, dict):
        raise ValueError('invalid material egress values')
    check_material_address(settings.get(EW_CIDR))
    if '/metadata/annotations' in schema[MATERIAL_POLICY]:
        annotations = settings.setdefault('/metadata/annotations', {})
        if not isinstance(annotations, dict) or not all(isinstance(v,str) for v in annotations.values()):
            raise ValueError('invalid material policy metadata')
    return remove_env, False


def release_env(pod, container_name, setting):
    containers = [c for c in pod['containers'] if c['name'] == container_name]
    if len(containers) != 1:
        raise ValueError('expected one release container')
    entries = [e for e in containers[0]['env'] if e['name'] == setting]
    if len(entries) != 1 or not isinstance(entries[0].get('value'), str):
        raise ValueError(f'missing or ambiguous {setting}')
    return entries[0]['value']


def bound_pod(source, ident, values):
    deployment = json.loads((source/'base'/(ident+'.json')).read_bytes())
    for path, value in values.get(ident, {}).items():
        cursor = deployment
        parts = [p.replace('~1','/').replace('~0','~') for p in path[1:].split('/')]
        for part in parts[:-1]:
            cursor = cursor[int(part)] if isinstance(cursor,list) else cursor[part]
        cursor[int(parts[-1]) if isinstance(cursor,list) else parts[-1]] = value
    return deployment['spec']['template']['spec']


def image_digest(image):
    match = re.fullmatch(r'[^@\s]+@sha256:([0-9a-f]{64})', image) if isinstance(image, str) else None
    if not match:
        raise ValueError('expected a digest-pinned release image')
    return match[1]


def check_entry_peers(pod, bindings):
    """Require a private binding for the one or two actual transport peers."""
    matches = [(i, j, entry) for i, container in enumerate(pod['containers'])
               if container['name'] == 'gateway' for j, entry in enumerate(container.get('env', []))
               if entry.get('name') == ENTRY_PEERS]
    if len(matches) != 1:
        raise ValueError('expected one MAIMI_ENTRY_PEERS entry')
    i, j, entry = matches[0]
    path = f'/spec/template/spec/containers/{i}/env/{j}/value'
    if entry != {'name': ENTRY_PEERS, 'value': 'site-value'} or path not in bindings:
        raise ValueError('MAIMI_ENTRY_PEERS requires a private site binding')
    raw = bindings[path]
    if not isinstance(raw, str) or len(raw) > 128 or not 1 <= len(raw.split(',')) <= 2:
        raise ValueError('MAIMI_ENTRY_PEERS requires one or two addresses')
    examples = tuple(ipaddress.ip_network(prefix) for prefix in (
        '192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24', '2001:db8::/32'))
    peers = set()
    try:
        for item in raw.split(','):
            value = item.strip()
            if '%' in value or len(value) > 45:
                raise ValueError
            address = ipaddress.ip_address(value)
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
            if (address in peers or address.is_loopback or address.is_unspecified or address.is_multicast
                    or address.is_link_local or address.is_reserved or any(address in net for net in examples)):
                raise ValueError
            peers.add(address)
    except ValueError:
        raise ValueError('invalid or duplicate MAIMI_ENTRY_PEERS address') from None


def check_release(source, values):
    if (source/'base'/(GATEWAY+'.json')).is_file():
        template = json.loads((source/'base'/(GATEWAY+'.json')).read_bytes())
        check_entry_peers(template['spec']['template']['spec'], values.get(GATEWAY, {}))
        pod = bound_pod(source, GATEWAY, values)
        check_gateway_mounts(pod)
        build = release_env(pod, 'gateway', 'MAIMI_GATEWAY_BUILD')
        image = next(c['image'] for c in pod['containers'] if c['name'] == 'gateway')
        if build != 'sha256:' + image_digest(image)[:12]:
            raise ValueError('MAIMI_GATEWAY_BUILD does not match gateway image')
        if release_env(pod, 'gateway', 'MAIMI_DSH_BASELINE') != DSH_RUNTIME:
            raise ValueError('MAIMI_DSH_BASELINE does not match release runtime')
        for init_c in pod.get('initContainers', []):
            if init_c.get('name') == 'private-config':
                if init_c.get('image') != image:
                    raise ValueError('gateway private-config initContainer image does not match gateway image')

    orders_ident = 'maimi-production/Deployment/sales-orders'
    if (source/'base'/(orders_ident+'.json')).is_file():
        orders_pod = bound_pod(source, orders_ident, values)
        orders_image = next(c['image'] for c in orders_pod['containers'] if c['name'] == 'sales-orders')
        image_digest(orders_image)
        release_file = source.parent.parent / 'server' / 'release.json'
        if release_file.is_file():
            expected_orders = json.loads(release_file.read_bytes()).get('deployed_components', {}).get('orders', {}).get('image')
            if expected_orders and orders_image != expected_orders:
                raise ValueError('sales-orders Deployment image does not match server/release.json')

    # Only the mounted admission is active. Historical ConfigMaps can describe older releases.
    for role, ident in MANAGERS.items():
        if not (source/'base'/(ident+'.json')).is_file():
            continue
        pod = bound_pod(source, ident, values)
        manager, = [c for c in pod['containers'] if c['name'] == 'manager']
        image_digest(manager['image'])
        name, = [v['configMap']['name'] for v in pod['volumes'] if v['name'] == 'config']
        cm = ident.split('/')[0] + '/ConfigMap/' + name
        template = json.loads((source/'base'/(cm+'.json')).read_bytes())
        if (template.get('immutable') is not True or template.get('kind') != 'ConfigMap'
                or template['metadata'].get('name') != name
                or template['metadata'].get('namespace') != ident.split('/')[0]):
            raise ValueError(f'{role} admission requires its immutable ConfigMap')
        try:
            raw = values[cm]['/data']['image-admission.json']
            if not isinstance(raw, str):
                raise TypeError
            admission = json.loads(raw)
        except (KeyError, TypeError, ValueError):
            raise ValueError(f'invalid {role} image admission') from None
        if not isinstance(admission, dict) or admission.get('runtime') != CLOUD_DSH_RUNTIME:
            raise ValueError(f'{role} admission does not match release runtime')
        digest = image_digest(admission.get('worker_image'))
        prefix = 'maimi-native-chat-' if role == 'chat' else 'maimi-task-execution-'
        if name != prefix + digest[:16]:
            raise ValueError(f'{role} worker image does not match active ConfigMap')
        expected = release_env(pod, 'manager', 'PERSONAL_CLOUD_K8S_IMAGE_ADMISSION_SHA256')
        if hashlib.sha256(raw.encode('utf8')).hexdigest() != expected:
            raise ValueError(f'{role} admission SHA-256 does not match manager')


def render(source, site_values, target):
    if os.name=='posix' and stat.S_IMODE(site_values.stat().st_mode)&0o077:
        raise ValueError('site values must be readable only by their owner')
    schema=json.loads((source/'bindings.json').read_bytes())
    values=json.loads(site_values.read_bytes())
    if any(p.startswith('/spec/template/spec/hostAliases/') for p in values.get(GATEWAY, {})):
        raise ValueError('remove legacy hostAliases and review DNS and model HTTPS egress')
    remove_env, omit_policy = material_options(source, schema, values)
    if set(schema)!=set(values) or any(set(paths)!=set(values[ident]) for ident,paths in schema.items()):
        raise ValueError('site values do not match template bindings')
    if EW_POLICY in schema:
        check_ew_address(values[EW_POLICY][EW_CIDR])
    public_egress = 'maimi-production-execution/NetworkPolicy/public-worker-web-egress'
    if public_egress in schema:
        check_public_worker_egress(values[public_egress])
    if GATEWAY_POLICY in schema:
        spec = json.loads((source/'base'/(GATEWAY_POLICY+'.json')).read_bytes())['spec']
        check_model_egress(spec)
        for i, peer in enumerate(spec['egress'][12]['to']):
            path = f'/spec/egress/12/to/{i}/ipBlock/cidr'
            if path not in schema[GATEWAY_POLICY]:
                raise ValueError('missing model service address binding')
            peer['ipBlock']['cidr'] = values[GATEWAY_POLICY][path]
        check_model_egress(spec)
    check_release(source, values)
    target.mkdir(mode=0o700,parents=True,exist_ok=False)
    policy_file = MATERIAL_POLICY+'.json'
    ignore = shutil.ignore_patterns(Path(policy_file).name) if omit_policy else None
    shutil.copytree(source/'base',target/'base',ignore=ignore)
    if omit_policy:
        listing = target/'base/kustomization.yaml'
        manifest = json.loads(listing.read_bytes())
        manifest['resources'].remove(policy_file)
        write(listing, manifest)
    patches=[]
    for ident,paths in sorted(schema.items()):
        ns,kind,name=ident.split('/')
        operations=[{'op':'replace','path':p,'value':values[ident][p]} for p in paths]
        if ident == MATERIAL_POLICY:
            for op in operations:
                if op['path'] == '/metadata/annotations':
                    op['op'] = 'add'  # Kustomize may drop an empty map during normalization.
        # Apply all replacements before removing the optional setting at index 95.
        if ident == GATEWAY and remove_env:
            operations.append({'op':'remove','path':remove_env})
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
