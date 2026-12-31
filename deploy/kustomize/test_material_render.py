"""Offline tests using documentation addresses and a synthetic IAM deployment."""
import hashlib
import json
import re
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
SITE = runpy.run_path(str(ROOT/'site.py'))
GATEWAY, POLICY, CIDR = (SITE[k] for k in ('GATEWAY', 'MATERIAL_POLICY', 'EW_CIDR'))
ORIGIN = '/spec/template/spec/containers/0/env/95/value'
MODE = '/spec/template/spec/containers/0/env/3/value'
BUILD = '/spec/template/spec/containers/0/env/77/value'
BASELINE = '/spec/template/spec/containers/0/env/78/value'
ENTRY = '/spec/template/spec/containers/0/env/96/value'
# Synthetic network benchmark addresses used only inside these offline tests.
PEERS = '198.18.1.21,198.18.1.22'
EXAMPLE = 'https://material.example.invalid'


def load(file):
    return json.loads(file.read_bytes())


def locate(obj, pointer):
    for part in pointer.split('/')[1:]:
        key = part.replace('~1', '/').replace('~0', '~')
        parent = obj
        index = int(key) if isinstance(parent, list) else key
        obj = parent[index]
    return parent, index


def read_base(root):
    resources = load(root/'base/kustomization.yaml')['resources']
    objects = {name[:-5]: load(root/'base'/name) for name in resources}
    if len(resources) != len(objects):
        raise ValueError('duplicate resource')
    return objects


class MaterialRender(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.private = Path(folder.name)/'values.json'
        self.target = Path(folder.name)/'rendered'
        objects = read_base(ROOT)
        self.values = {}
        for ident, paths in load(ROOT/'bindings.json').items():
            self.values[ident] = {}
            for path in paths:
                parent, index = locate(objects[ident], path)
                self.values[ident][path] = parent[index]
        gateway = objects[GATEWAY]['spec']['template']['spec']['containers'][0]
        self.values[GATEWAY].update({ORIGIN: EXAMPLE, MODE: 'sso_tokenkey',
                                     BUILD: gateway['image'].split('@')[1][:19], BASELINE: '0.3.0-rc.5',
                                     ENTRY: PEERS})
        self.values[POLICY][CIDR] = '192.0.2.35/32'
        self.managers = {}
        for role, ident in SITE['MANAGERS'].items():
            pod = objects[ident]['spec']['template']['spec']
            name, = [v['configMap']['name'] for v in pod['volumes'] if v['name'] == 'config']
            cm = ident.split('/')[0] + '/ConfigMap/' + name
            config = {'runtime': '0.4.0-rc.2', 'worker_image': 'example.invalid/worker@sha256:' +
                      name.rsplit('-', 1)[-1] + 'a'*48}
            raw = json.dumps(config, indent=2) + '\n'
            self.values[cm]['/data'] = {'pool.json': '{}', 'image-admission.json': raw}
            env = pod['containers'][0]['env']
            i, = [i for i, e in enumerate(env) if e['name'] == 'PERSONAL_CLOUD_K8S_IMAGE_ADMISSION_SHA256']
            pointer = f'/spec/template/spec/containers/0/env/{i}/value'
            self.values[ident][pointer] = hashlib.sha256(raw.encode()).hexdigest()
            self.managers[role] = ident, cm, pointer

    def render(self):
        self.private.write_bytes(json.dumps(self.values).encode())
        self.private.chmod(0o600)
        SITE['render'](ROOT, self.private, self.target)
        objects = read_base(self.target)
        for group in load(self.target/'overlays/production/kustomization.yaml')['patches']:
            target = group['target']
            ident, = [name for name in objects if all(
                re.fullmatch(target[k], v) for k, v in zip(('namespace','kind','name'), name.split('/')))]
            for op in json.loads(group['patch']):
                parent, index = locate(objects[ident], op['path'])
                if op['op'] == 'remove':
                    del parent[index]
                else:
                    self.assertIn(op['op'], ('add','replace'))
                    parent[index] = op['value']
        return objects

    def test_dns_and_model_egress(self):
        policy = SITE['GATEWAY_POLICY']
        self.values[policy][SITE['MODEL_CIDR']] = '192.0.2.55/32'
        result = self.render()
        self.assertNotIn('hostAliases', result[GATEWAY]['spec']['template']['spec'])
        self.assertEqual(result[policy]['spec']['egress'][12], {
            'ports': [{'protocol': 'TCP', 'port': 443}],
            'to': [{'ipBlock': {'cidr': '192.0.2.55/32'}}]})

    def test_entry_peers_require_site_binding_before_render(self):
        del self.values[GATEWAY][ENTRY]
        with self.assertRaisesRegex(ValueError, 'template bindings'):
            self.render()
        self.assertFalse(self.target.exists())

    def test_entry_peers_reject_ambiguous_or_placeholder_values(self):
        for value in ('', None, 123, [], 'site-value', 'proxy.invalid', '0.0.0.0', '::', '::1',
                      '224.0.0.1', 'ff02::1', 'fe80::1%eth0', '192.0.2.121', '2001:db8::1',
                      '198.18.1.21/32', '198.18.1.21:443', '198.18.1.21,', PEERS + ',198.18.1.23',
                      '198.18.1.21, ::ffff:198.18.1.21'):
            with self.subTest(value=value):
                self.values[GATEWAY][ENTRY] = value
                with self.assertRaisesRegex(ValueError, 'MAIMI_ENTRY_PEERS'):
                    self.render()
                self.assertFalse(self.target.exists())

    def test_entry_peers_are_explicit_and_unambiguous_in_base(self):
        spec = read_base(ROOT)[GATEWAY]['spec']['template']['spec']
        env = spec['containers'][0]['env']
        entry = env.pop()
        self.assertEqual(entry, {'name': SITE['ENTRY_PEERS'], 'value': 'site-value'})
        check = SITE['check_entry_peers']
        for extra in ([], [entry, entry], [dict(entry, value=PEERS)], [dict(entry, valueFrom={})]):
            with self.subTest(count=len(extra)), self.assertRaisesRegex(ValueError, 'MAIMI_ENTRY_PEERS'):
                check({'containers': [{'name': 'gateway', 'env': env + extra}]}, self.values[GATEWAY])

    def test_single_ipv6_entry_peer(self):
        self.values[GATEWAY][ENTRY] = '2001:2::21'
        env = self.render()[GATEWAY]['spec']['template']['spec']['containers'][0]['env']
        self.assertEqual(env[-1], {'name': SITE['ENTRY_PEERS'], 'value': '2001:2::21'})

    def test_capture_keeps_entry_peers_in_private_values_only(self):
        gateway = self.render()[GATEWAY]
        target = self.private.parent/'captured'
        saved = self.private.parent/'saved.json'
        def fake(ns_flag, ns, *args):
            return json.dumps({'items': [gateway] if ns == gateway['metadata']['namespace'] else []})
        capture = SITE['capture']
        with patch.dict(capture.__globals__, kubectl=fake):
            capture(target, saved)
        self.assertEqual(load(saved)[GATEWAY][ENTRY], PEERS)
        self.assertIn(ENTRY, load(target/'bindings.json')[GATEWAY])
        self.assertNotIn(PEERS, json.dumps(read_base(target)))

    def test_stale_gateway_release_stops_before_output(self):
        for key, value in [(BUILD, 'sha256:000000000000'), (BASELINE, '0.3.0-rc.4')]:
            with self.subTest(key=key), patch.dict(self.values[GATEWAY], {key: value}):
                with self.assertRaisesRegex(ValueError, 'MAIMI_GATEWAY_BUILD|MAIMI_DSH_BASELINE'):
                    self.render()
                self.assertFalse(self.target.exists())

    def test_active_manager_rejects_wrong_runtime_worker_and_checksum(self):
        for role, (ident, cm, pointer) in self.managers.items():
            data = self.values[cm]['/data']
            raw = data['image-admission.json']
            entry = json.loads(raw)
            for invalid, reason in [
                (json.dumps(dict(entry, runtime='0.4.0-rc.1')), 'release runtime'),
                (json.dumps(dict(entry, runtime='0.3.0-rc.5')), 'release runtime'),
                (json.dumps(dict(entry, worker_image='example.invalid/worker@sha256:'+'0'*64)), 'active ConfigMap'),
                (json.dumps(dict(entry, worker_image='example.invalid/worker:latest')), 'digest-pinned'),
                ('not-json', 'invalid .* image admission'),
            ]:
                with self.subTest(role=role, reason=reason), patch.dict(data, {'image-admission.json': invalid}), \
                        patch.dict(self.values[ident], {pointer: hashlib.sha256(invalid.encode()).hexdigest()}):
                    with self.assertRaisesRegex(ValueError, reason):
                        self.render()
                    self.assertFalse(self.target.exists())
            # Byte identity includes the trailing newline, even for equivalent JSON.
            with self.subTest(role=role), patch.dict(data, {'image-admission.json': raw.rstrip()}):
                with self.assertRaisesRegex(ValueError, 'admission SHA-256'):
                    self.render()
                self.assertFalse(self.target.exists())

    def test_active_and_rollback_configmap_bindings(self):
        objects = read_base(ROOT)
        for role, (ident, current, _) in self.managers.items():
            previous = {'chat':'maimi-native-chat-124f63bd556a6eb7',
                        'execution':'maimi-task-execution-9913ac63bb451add'}[role]
            prior = ident.split('/')[0] + '/ConfigMap/' + previous
            self.assertNotEqual(current, prior)
            for cm in (prior, current):
                self.assertTrue(objects[cm]['immutable'])
                self.assertEqual(objects[cm]['data'], {})
                self.assertEqual(set(self.values[cm]), {'/data'})
            self.values[prior]['/data'] = {'image-admission.json': '{"runtime":"0.4.0-rc.1"}'}
        result = self.render()
        for role, (ident, active, _) in self.managers.items():
            records = result[active]['data']
            self.assertEqual(json.loads(records['image-admission.json'])['runtime'], '0.4.0-rc.2')
            self.assertEqual(records, self.values[active]['/data'])

    def test_inactive_configmaps_keep_their_own_runtime(self):
        inactive = []
        for role, (ident, active, _) in self.managers.items():
            prefix = ident.split('/')[0] + '/ConfigMap/maimi-native-' + role + '-'
            old = next(k for k in self.values if k.startswith(prefix) and k != active)
            self.values[old]['/data'] = {'image-admission.json': '{"runtime":"0.3.0-rc.3"}'}
            inactive.append(old)
        result = self.render()
        for cm in inactive:
            self.assertEqual(result[cm]['data'], self.values[cm]['/data'])

    def test_stale_alias_is_rejected_before_output(self):
        self.values[GATEWAY]['/spec/template/spec/hostAliases/0/ip'] = '192.0.2.9'
        with self.assertRaisesRegex(ValueError, 'legacy hostAliases'):
            self.render()
        self.assertFalse(self.target.exists())

    def test_broad_model_egress_is_rejected(self):
        self.values[SITE['GATEWAY_POLICY']][SITE['MODEL_CIDR']] = '192.0.2.0/24'
        with self.assertRaisesRegex(ValueError, 'IPv4 /32'):
            self.render()
        self.assertFalse(self.target.exists())

    def test_legacy_values_remove_optional_setting_and_policy(self):
        del self.values[GATEWAY][ORIGIN], self.values[POLICY]
        result = self.render()
        env = result[GATEWAY]['spec']['template']['spec']['containers'][0]['env']
        self.assertEqual(len(env), 96)
        self.assertEqual(env[-1], {'name': SITE['ENTRY_PEERS'], 'value': PEERS})
        self.assertNotIn(SITE['MATERIAL_ORIGIN'], {v['name'] for v in env})
        self.assertNotIn(POLICY, result)
        self.assertFalse((self.target/'base'/(POLICY+'.json')).exists())

    def test_no_policy_needed_for_existing_egress(self):
        del self.values[POLICY]
        result = self.render()
        self.assertNotIn(POLICY, result)
        env = result[GATEWAY]['spec']['template']['spec']['containers'][0]['env']
        self.assertEqual(env[95], {'name': SITE['MATERIAL_ORIGIN'], 'value': EXAMPLE})
        self.assertEqual(env[96], {'name': SITE['ENTRY_PEERS'], 'value': PEERS})

    def test_new_policy_selects_only_gateway_and_one_https_destination(self):
        del self.values[POLICY]['/metadata/annotations']
        result = self.render()
        self.assertEqual(result[POLICY]['spec'], {
            'podSelector': result[GATEWAY]['spec']['selector'], 'policyTypes': ['Egress'],
            'egress': [{'to': [{'ipBlock': {'cidr': '192.0.2.35/32'}}],
                        'ports': [{'port': 443, 'protocol': 'TCP'}]}]})
        self.assertEqual(result[SITE['EW_POLICY']], read_base(ROOT)[SITE['EW_POLICY']])

    def test_capture_keeps_destination_and_receipt_private(self):
        policy = self.render()[POLICY]
        policy['metadata']['annotations'] = {'review': 'synthetic-receipt'}
        target = self.private.parent/'captured'
        saved = self.private.parent/'saved.json'
        def fake(ns_flag, ns, *args):
            return json.dumps({'items': [policy] if ns == policy['metadata']['namespace'] else []})
        capture = SITE['capture']
        with patch.dict(capture.__globals__, kubectl=fake):
            capture(target, saved)
        self.assertEqual(read_base(target)[POLICY], read_base(ROOT)[POLICY])
        self.assertEqual(load(saved)[POLICY][CIDR], '192.0.2.35/32')
        self.assertEqual(load(saved)[POLICY]['/metadata/annotations'], {'review': 'synthetic-receipt'})

    def test_invalid_origin_mode_or_destination_stops_before_output(self):
        for who, key, inputs in (
            (GATEWAY, ORIGIN, ['', None, 'site-value', 'http://material.example.invalid',
                               EXAMPLE+'/path', EXAMPLE+':8001', EXAMPLE+'?query', 'https://user@example.invalid']),
            (GATEWAY, MODE, ['disabled']),
            (POLICY, CIDR, ['192.0.2.0/24', '192.0.2.2', '::1/128', '0.0.0.0/32', '127.0.0.1/32']),
        ):
            old = self.values[who][key]
            for value in inputs:
                with self.subTest(key=key, value=value):
                    self.values[who][key] = value
                    with self.assertRaises(ValueError):
                        self.render()
                    self.assertFalse(self.target.exists())
            self.values[who][key] = old

    def test_legacy_binding_remains_required(self):
        del self.values[SITE['EW_POLICY']]
        with self.assertRaises(ValueError):
            self.render()


if __name__ == '__main__':
    unittest.main()
