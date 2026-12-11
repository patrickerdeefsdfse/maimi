"""Archive superseded immutable worker ConfigMaps after a completed manager rollout.

Run on the cluster administration host. Default mode only inventories. --apply
requires an explicit name and a private archive directory on persistent storage.
Archived manifests remain usable with kubectl create -f for older offline restores.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import quote

NAMESPACES = {'chat': 'maimi-production', 'execution': 'maimi-production-execution'}
CONSUMERS = 'deployments,replicasets,statefulsets,daemonsets,jobs,cronjobs,pods,replicationcontrollers,roles'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pool', choices=NAMESPACES)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--name', action='append', default=[])
    parser.add_argument('--archive', type=Path)
    args = parser.parse_args()
    ns = NAMESPACES[args.pool]
    pattern = re.compile(r'maimi-native-' + args.pool + r'-[0-9a-f]{16}')
    if args.apply and (not args.name or not args.archive or not args.archive.is_absolute()):
        parser.error('--apply requires --name and an absolute --archive directory')
    if any(not pattern.fullmatch(name) for name in args.name):
        parser.error('unexpected worker configuration name')
    command = json.loads(os.environ.get('MAIMI_KUBECTL_JSON', '["kubectl"]'))

    def kube(*options, body=None):
        return subprocess.check_output(command + list(options), input=body, timeout=90)

    def inventory():
        maps = json.loads(kube('-n', ns, 'get', 'configmaps', '-o', 'json'))['items']
        workloads = json.loads(kube('-n', ns, 'get', CONSUMERS, '-o', 'json'))['items']
        uses = []
        for obj in workloads:
            spec = obj.get('spec', obj.get('rules', []))
            uses.append((obj['kind'], obj['metadata']['name'], json.dumps(spec)))
            if obj['kind'] == 'Deployment':
                status = obj.get('status', {})
                desired = spec.get('replicas', 1)
                if (status.get('observedGeneration') != obj['metadata']['generation'] or
                        status.get('readyReplicas', 0) != desired or status.get('updatedReplicas', 0) != desired):
                    raise RuntimeError('Retry after all deployments in the namespace are stable')
        uses.extend(('ConfigMap', cm['metadata']['name'], json.dumps(cm.get('data', {}))) for cm in maps)
        return {cm['metadata']['name']: (cm, [kind + '/' + owner for kind, owner, spec in uses
                if owner != cm['metadata']['name'] and cm['metadata']['name'] in spec])
                for cm in maps if pattern.fullmatch(cm['metadata']['name'])}

    configs = inventory()
    if not args.apply:
        print(json.dumps({name: refs for name, (_, refs) in configs.items()}))
        return
    args.archive.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.archive.is_symlink() or args.archive.stat().st_mode & 0o077:
        raise PermissionError('The archive directory must be private')
    for name in args.name:
        cm, refs = inventory()[name]
        if refs or not cm.get('immutable'):
            raise RuntimeError(f'{name} is in use or mutable')
        meta = cm['metadata']
        manifest = {k: cm[k] for k in ('apiVersion','kind','immutable','data','binaryData') if k in cm}
        manifest['metadata'] = {k: meta[k] for k in ('name','namespace','labels') if k in meta}
        data = (json.dumps(manifest, sort_keys=True) + '\n').encode()
        archive = args.archive / (name + '.json')
        if not archive.exists():
            with open(archive, 'xb', opener=lambda p,f: os.open(p,f,0o600)) as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
        if archive.is_symlink() or archive.read_bytes() != data:
            raise RuntimeError('Archived configuration differs')
        # A UID/resourceVersion precondition protects a same-name replacement.
        path = '/api/v1/namespaces/' + quote(ns) + '/configmaps/' + quote(name)
        options = json.dumps({'apiVersion':'v1','kind':'DeleteOptions',
                              'preconditions':{key:meta[key] for key in ('uid','resourceVersion')}}).encode()
        latest, refs = inventory()[name]
        if refs or latest['metadata']['resourceVersion'] != meta['resourceVersion']:
            raise RuntimeError('References or version changed during archive')
        kube('delete', '--raw', path, '-f', '-', body=options)
        print(json.dumps({'archived':name,'namespace':ns}))


if __name__ == '__main__':
    main()
