"""Run with python -m unittest discover -s server/tests."""
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'manager' / 'personal-cloud'))
import node_execution_observer as obs


class TerminationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.uid = str(uuid.uuid4())
        self.boot = str(uuid.uuid4())
        (root / 'boot').write_text(self.boot)
        self.pods = root / 'kubelet' / 'pods'
        self.pods.mkdir(parents=True)
        self.cgroups = root / 'cgroup'
        self.cgroups.mkdir()
        (self.cgroups / 'cgroup.controllers').write_text('cpu memory pids')
        self.reader = obs.LocalNodeReader(
            cri_binary=str(root / 'cri'), cri_socket='unix:///test.sock',
            kubelet_root=root / 'kubelet', cgroup_root=self.cgroups, boot_id_path=root / 'boot')
        self.sandbox = {'id': '1' * 64, 'state': 'SANDBOX_NOTREADY',
                        'metadata': {'uid': self.uid}, 'labels': {'io.kubernetes.pod.uid': self.uid}}
        self.runtime = {'items': [self.sandbox], 'containers': []}
        self.reader._cri = self.runtime.__getitem__
        self.handle = {'namespace': 'test', 'instance': 'test', 'generation': 1,
                       'name': 'qa', 'owner': 'a' * 32, 'node_name': 'local', 'pod_uid': self.uid}
        self.key = secrets.token_hex(24).encode()
        self.node = obs.NodeObserver(lambda: self.key, 'local', 'test', self.reader)
        self.client = obs.ObserverClient('http://observer:8096', lambda: self.key, 'local',
                                         transport=self.transport)
        self.sleep = patch.object(obs.time, 'sleep').start()
        self.addCleanup(patch.stopall)

    async def transport(self, envelope):
        return self.node.observe(envelope)

    def test_ready_unknown_missing_state_or_missing_id(self):
        for updates in ({'state': 'SANDBOX_READY'}, {'state': 'unrecognized'}, {'state': None}, {'id': None}):
            with self.subTest(updates=updates):
                self.runtime['items'] = [{**self.sandbox, **updates}]
                with self.assertRaises(obs.ObservationError):
                    self.reader.sample(self.handle)
        self.runtime['items'] = [{k: v for k, v in self.sandbox.items() if k != 'state'}]
        with self.assertRaises(obs.ObservationError):
            self.reader.sample(self.handle)

    def test_containers_by_label_or_sandbox_and_unknown_identity(self):
        for row in ({'labels': self.sandbox['labels']}, {'labels': {}, 'podSandboxId': self.sandbox['id']},
                    {'labels': {}, 'podSandboxId': 'unknown'}):
            with self.subTest(row=row):
                self.runtime['containers'] = [row]
                with self.assertRaises(obs.ObservationError):
                    self.reader.sample(self.handle)

    def test_directory_and_cgroup(self):
        path = self.pods / self.uid
        path.mkdir()
        with self.assertRaisesRegex(obs.ObservationError, 'POD_DIRECTORY_REMAINS'):
            self.reader.sample(self.handle)
        path.rmdir()
        cg = self.cgroups / ('kubepods-burstable-pod' + self.uid.replace('-', '_') + '.slice')
        cg.mkdir()
        (cg / 'cgroup.events').write_text('populated 1\n')
        with self.assertRaisesRegex(obs.ObservationError, 'POD_CGROUP_POPULATED'):
            self.reader.sample(self.handle)
        (cg / 'cgroup.events').write_text('populated 0\n')
        self.assertEqual(self.reader.sample(self.handle).stopped_sandbox_ids, {self.sandbox['id']})

    async def test_signed_double_sample_and_old_proofs(self):
        for retained in (True, False):
            self.runtime['items'] = [self.sandbox] if retained else []
            proof = await self.client(self.handle)
            body = self.client._verified(self.handle, proof)
            self.assertIs(body['cri_absent'], not retained)
            self.assertIs(body['sandbox_stopped_only'], retained)
            self.assertIs(body['cri_containers_absent'], True)
            if not retained:
                old = {k: v for k, v in body.items() if k not in ('sandbox_stopped_only', 'cri_containers_absent')}
                self.assertEqual(self.client._verified(self.handle, obs.signed(old, self.key)), old)
        self.assertEqual(self.sleep.call_count, 2)
        self.sleep.assert_called_with(1.0)

    async def test_even_signed_incomplete_or_inconsistent_proof_refused(self):
        good = (await self.client(self.handle))['body']
        for patch_values in ({'cri_absent': True}, {'samples': 1}, {'cri_containers_absent': False},
                             {'same_boot': False}, {'pod_directory_absent': False}, {'cgroup_unpopulated': False}):
            with self.subTest(changes=patch_values), self.assertRaises(obs.ObservationError):
                self.client._verified(self.handle, obs.signed({**good, **patch_values}, self.key))

    async def test_sandbox_removed_allowed_new_or_reboot_refused(self):
        first = self.reader.sample(self.handle)
        cleared = obs.NodeSample(self.boot, frozenset())
        with patch.object(self.reader, 'sample', side_effect=[first, cleared]):
            self.assertTrue((await self.client(self.handle))['body']['sandbox_stopped_only'])
        for changed in (obs.NodeSample(str(uuid.uuid4()), frozenset()),
                        obs.NodeSample(self.boot, frozenset({'2' * 64}))):
            with patch.object(self.reader, 'sample', side_effect=[first, changed]):
                with self.assertRaises(obs.ObservationError):
                    await self.client(self.handle)


if __name__ == '__main__':
    unittest.main()
