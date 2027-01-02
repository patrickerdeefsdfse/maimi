"""Exercise generation-bound chat readiness with synthetic, in-memory Kubernetes objects."""
import asyncio
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from uuid import UUID

sys.path.append('/opt/personal-cloud')
sys.path.append(str(Path(__file__).resolve().parents[1] / 'manager/personal-cloud'))
import k8s_worker_provider as k8s
from execution_pool import ExecutionPool, NodeBudget


def uid(n):
    return str(UUID(int=n))


class Chat:
    def __init__(self, *, local=True, owner='a' * 32):
        image = 'fixture/worker@sha256:' + 'a' * 64
        config = k8s.Config('test', 'test', image, 'maimi-prod-local-state-retain', 'test-files',
            'test-node', 'http://models:8080/internal/personal-cloud/model/v1',
            k8s.ImageAdmission(image, image, 'b' * 64, runtime='0.4.0-rc.2'),
            execution_pool=ExecutionPool((NodeBudget('test-node', 4000, 8192, 8192, 2),)),
            pool_role='chat', shared_files_prefix='fixture', shared_nfs_server='fixture.invalid',
            shared_nfs_export='/fixture', workspace_state_backend='postgres',
            relocatable_chat_state=local, local_state_root='/data/fixture', runtime_class='test-sandbox')
        self.provider = k8s.KubernetesWorkerProvider(config, self, self.http)
        spec = k8s.WorkerSpec(owner, 2, node_name=config.worker_node, resource_class='chat')
        self.handle = h = k8s.Handle('test', 'test', owner, 2, spec.name, uid(1), uid(2),
            node_name=config.worker_node, secret_uid=uid(3), state_pvc_uid=uid(4),
            files_pvc_uid=uid(5), resource_class='chat', image_pin=image)
        parts = self.provider.manifests(spec)
        pod, service, claim = deepcopy(parts['pod']), deepcopy(parts['service']), parts['pvcs'][0]
        pod['metadata']['uid'] = h.pod_uid
        pod['spec']['nodeName'] = h.node_name
        pod['status'] = dict(phase='Running', podIP='192.0.2.1', conditions=[dict(type='Ready', status='True')])
        service['metadata']['uid'] = h.service_uid
        claim['metadata']['uid'] = h.state_pvc_uid
        claim['status'] = dict(phase='Bound')
        claim['spec']['volumeName'] = 'state-fixture'
        klass = dict(provisioner='rancher.io/local-path', reclaimPolicy='Retain', volumeBindingMode='WaitForFirstConsumer')
        terms = [dict(matchFields=[dict(key='metadata.name', operator='In', values=[h.node_name])])]
        pv = dict(spec=dict(local=dict(path='/data/fixture/state'), storageClassName=config.state_storage_class,
            persistentVolumeReclaimPolicy='Retain', accessModes=['ReadWriteOnce'],
            claimRef=dict(namespace=h.namespace, uid=h.state_pvc_uid, name=claim['metadata']['name']),
            nodeAffinity=dict(required=dict(nodeSelectorTerms=terms))))
        endpoint = dict(items=[dict(metadata=dict(uid=uid(6), namespace=h.namespace,
            labels={'kubernetes.io/service-name': h.name},
            ownerReferences=[dict(apiVersion='v1', kind='Service', name=h.name, uid=h.service_uid, controller=True)]),
            addressType='IPv4', ports=[dict(name='worker', protocol='TCP', port=3084)],
            endpoints=[dict(targetRef=dict(kind='Pod', namespace=h.namespace, name=h.name, uid=h.pod_uid),
                            nodeName=h.node_name, addresses=['192.0.2.1'], conditions=dict(ready=True))])])
        self.objects = dict(pods=pod, services=service, persistentvolumeclaims=claim, storageclasses=klass,
                            persistentvolumes=pv, endpointslices=endpoint)
        self.events = []
        self.hook = None

    async def request(self, method, path, body):
        assert method == 'GET' and body is None
        kind = next(k for k in self.objects if '/' + k + '/' in path or '/' + k + '?' in path)
        if kind == 'persistentvolumeclaims':
            assert path.endswith('/' + self.objects[kind]['metadata']['name'])
        self.events.append(kind)
        if self.hook:
            await self.hook(kind)
        return 200, deepcopy(self.objects[kind])

    async def credential(self):
        self.events.append('credentials')
        return 'x' * 43

    async def http(self, origin, token):
        self.events.append('http')
        assert origin == 'http://' + self.handle.name + ':3084' and token == 'x' * 43
        return dict(status='ready', path='/workspace', pod_uid=self.handle.pod_uid, generation=2,
                    native_workspace_id='synthetic')

    async def ready(self):
        return await self.provider.ready(self.handle, self.credential)


@unittest.skipIf(hasattr(k8s, 'temporary_turn_owner'), 'chat image only')
class ChatReadiness(unittest.IsolatedAsyncioTestCase):
    async def test_claim_overlaps_service_but_proofs_stay_ordered(self):
        chat = Chat()
        rendezvous = asyncio.Event()

        async def hook(kind):
            if kind == 'services':
                await rendezvous.wait()
                rendezvous.clear()
            elif kind == 'persistentvolumeclaims':
                rendezvous.set()
        chat.hook = hook
        reply = await asyncio.wait_for(chat.ready(), timeout=3)
        self.assertEqual(reply['native_workspace_id'], 'synthetic')
        proof = ['pods', 'services', 'persistentvolumeclaims', 'storageclasses', 'persistentvolumes', 'endpointslices']
        self.assertEqual(chat.events, proof + ['credentials', 'http'] + proof)

    async def test_pending_pod_stays_cheap_and_nonrelocatable_hosts_do_not_read_state(self):
        chat = Chat()
        chat.objects['pods']['status']['conditions'] = []
        with self.assertRaisesRegex(k8s.ProviderError, 'WORKER_PREPARING'):
            await chat.ready()
        self.assertEqual(chat.events, ['pods'])
        chat = Chat(local=False)
        await chat.ready()
        self.assertNotIn('persistentvolumeclaims', chat.events)

    async def test_reject_changes_on_either_side_of_authenticated_readiness(self):
        for part in ('services', 'persistentvolumeclaims', 'persistentvolumes', 'endpointslices'):
            for attempt in (1, 2):
                with self.subTest(part=part, attempt=attempt):
                    chat = Chat()

                    async def change(kind):
                        if kind == part and chat.events.count(kind) == attempt:
                            obj = chat.objects[kind]
                            if kind == 'persistentvolumes':
                                obj['spec']['claimRef']['uid'] = uid(99)
                            elif kind == 'endpointslices':
                                obj['items'][0]['endpoints'][0]['targetRef']['uid'] = uid(99)
                            else:
                                obj['metadata']['uid'] = uid(99)
                    chat.hook = change
                    with self.assertRaises(k8s.ProviderError):
                        await chat.ready()
                    self.assertEqual(chat.events.count('http'), attempt - 1)
                    self.assertEqual(chat.events.count('credentials'), attempt - 1)

    async def test_failed_or_cancelled_service_read_joins_claim(self):
        for cancel in (False, True):
            chat = Chat()
            reading, ended = asyncio.Event(), asyncio.Event()

            async def hook(kind):
                if kind == 'persistentvolumeclaims':
                    reading.set()
                    try:
                        await asyncio.Event().wait()
                    finally:
                        ended.set()
                if kind == 'services':
                    await reading.wait()
                    if cancel:
                        await asyncio.Event().wait()
                    raise TimeoutError()
            chat.hook = hook
            task = asyncio.create_task(chat.ready())
            await asyncio.wait_for(reading.wait(), 3)
            if cancel:
                task.cancel()
            with self.assertRaises(asyncio.CancelledError if cancel else k8s.ProviderError):
                await asyncio.wait_for(task, 3)
            self.assertTrue(ended.is_set())
            self.assertNotIn('credentials', chat.events)

    async def test_parallel_inspections_cannot_share_ownership_or_failure(self):
        first, second = Chat(), Chat(owner='b' * 32)
        first.objects['persistentvolumeclaims']['metadata']['uid'] = uid(99)
        outcomes = await asyncio.gather(first.ready(), second.ready(), return_exceptions=True)
        self.assertIsInstance(outcomes[0], k8s.ProviderError)
        self.assertEqual(outcomes[1]['native_workspace_id'], 'synthetic')
        self.assertNotIn('http', first.events)
        self.assertEqual(second.events.count('http'), 1)


if __name__ == '__main__':
    unittest.main()
