"""Run in each manager image, with no network, database or Kubernetes dependencies."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock
import sys

sys.path.append('/opt/personal-cloud')

import k8s_worker_provider as k8s
from deletion_followup import deletion_in_progress, finish_returning
from manager_kubernetes import ManagerService, OpenBody
from sandbox_lifecycle import LifecycleStore
from worker_reservations import ReservationError

EXECUTION = hasattr(k8s, 'temporary_turn_owner')


@asynccontextmanager
async def lock(*args):
    yield 'owner-operation'


class RecoveryCases(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.owner='a'*32
        self.record=dict(owner=self.owner, generation=3, purpose='worker', state='CLAIMED', status='starting',
                         handle=None, preparing_worker=True, storage_uids=None, storage_admitted=False)
        self.store=SimpleNamespace(role='execution' if EXECUTION else 'chat', capacity=SimpleNamespace(pool=None),
            operation=lock, require_no_placement_transfer=AsyncMock(), get=AsyncMock(return_value=None),
            assert_operation=AsyncMock(), admit=AsyncMock(return_value=self.record), mark_uncertain=AsyncMock(),
            bind_storage=AsyncMock(), bind_runtime_fingerprint=AsyncMock(), begin_worker_creation=AsyncMock(),
            cancel_preparation=AsyncMock(), mark_deleting=AsyncMock(), release=AsyncMock())
        self.provider=SimpleNamespace(
            ensure_owner_storage=AsyncMock(return_value={'state':'state','files':'files'}),
            config=SimpleNamespace(namespace='test'),state_claim_name=lambda spec:'state',
            create_worker=AsyncMock(side_effect=TimeoutError('create')),delete_worker=AsyncMock(return_value={'api_absent': True}),
            observe_deleted=AsyncMock(return_value={'api_absent':False}))
        self.bootstrap=SimpleNamespace(ensure=AsyncMock(return_value='test'),cleanup=AsyncMock())
        self.verifier=AsyncMock(return_value='proof')
        self.verifier.verify=AsyncMock(return_value='verified')
        self.manager=ManagerService(self.store,self.provider,self.bootstrap,self.verifier,http_client=Mock())
        self.manager.handle=Mock(return_value='synthetic-handle')
        self.body=OpenBody(lease='mcl_'+'l'*43, catalog={}, expires_at=1900000000)

    async def test_storage_failure_cancels_only_unissued_claim(self):
        self.provider.ensure_owner_storage.side_effect=TimeoutError('storage')
        with self.assertRaisesRegex(TimeoutError,'storage'):
            await self.manager._open(self.owner,self.body)
        self.store.cancel_preparation.assert_awaited_once_with('owner-operation',3)
        self.store.begin_worker_creation.assert_not_awaited()
        self.provider.create_worker.assert_not_awaited()
        self.store.mark_uncertain.assert_not_awaited()

    async def test_bootstrap_failure_precedes_creation(self):
        self.bootstrap.ensure.side_effect=TimeoutError('bootstrap')
        with self.assertRaisesRegex(TimeoutError,'bootstrap'):
            await self.manager._open(self.owner,self.body)
        self.store.cancel_preparation.assert_awaited_once_with('owner-operation',3)
        self.store.begin_worker_creation.assert_not_awaited()
        self.provider.create_worker.assert_not_awaited()

    async def test_create_response_lost_retains_claim(self):
        with self.assertRaisesRegex(TimeoutError,'create'):
            await self.manager._open(self.owner,self.body)
        self.store.begin_worker_creation.assert_awaited_once_with('owner-operation',3)
        self.store.cancel_preparation.assert_not_awaited()
        self.store.mark_uncertain.assert_awaited_once_with('owner-operation',3,'WORKER_START_INCOMPLETE')
        self.store.release.assert_not_awaited()

    async def test_reaper_only_cancels_preparation(self):
        await self.manager.reconcile_one('locked',self.record)
        for change in ({'preparing_worker':False}, {'status':'uncertain','state':'UNCERTAIN'}, {'purpose':'files'}):
            with self.assertRaisesRegex(ReservationError,'UNBOUND_GENERATION_UNCONFIRMED'):
                await self.manager.reconcile_one('locked',dict(self.record,**change))
        self.store.cancel_preparation.assert_awaited_once_with('locked',3)

    async def test_guard_only_new_unissued_claims(self):
        row=dict(state='CLAIMED',purpose='worker',management={'preparing_worker':True},handle=None)
        self.assertTrue(LifecycleStore.preparing(row))
        for change in ({'management':{}},{'state':'BOUND'},{'state':'RELEASED'},{'native_workspace_id':'w'},
                       {'purpose':'files'},{'handle':{}},{'state':'UNCERTAIN'}):
            self.assertFalse(LifecycleStore.preparing(dict(row,**change)))

    async def test_guard_fences_cancel_after_issue(self):
        store=LifecycleStore()
        store.schema='execution' if EXECUTION else 'platform'
        store._owner=AsyncMock()
        store._event=AsyncMock()
        row=dict(state='CLAIMED',purpose='worker',management={'preparing_worker':True},handle=None,
                 runtime_fingerprint='b'*64)
        store._reservation=AsyncMock(return_value=row)
        op=SimpleNamespace(owner=self.owner,connection=SimpleNamespace(transaction=lock,execute=AsyncMock()))
        await store.begin_worker_creation(op,3)
        row['management'].clear()
        with self.assertRaisesRegex(ReservationError,'NOT_CANCELLABLE'):
            await store.cancel_preparation(op,3)
        self.assertEqual(op.connection.execute.await_count,1)
        self.assertIn("management-'preparing_worker'",op.connection.execute.await_args.args[0])

    async def test_deleting_pending_has_limit(self):
        now=datetime.now(timezone.utc)
        record=dict(self.record,status='deleting',handle={'uid':'id'},updated_at=now.isoformat())
        pending={'api_absent':False,'deletion_pending':True}
        self.provider.observe_deleted.return_value=pending
        await self.manager.reconcile_one('locked',record)
        self.store.release.assert_not_awaited()
        self.provider.delete_worker.assert_not_awaited()
        self.assertTrue(deletion_in_progress(record,pending))
        self.assertFalse(deletion_in_progress(record,dict(pending,deletion_pending=False)))
        self.assertFalse(deletion_in_progress(dict(record,updated_at=(now-timedelta(seconds=60)).isoformat()),pending))

    async def test_return_requires_api_and_independent_proof(self):
        self.store.capacity.pool=True
        record=dict(self.record,status='deleting',handle={'uid':'id'},release_pending=True)
        self.assertFalse(await finish_returning(self.manager,'locked',record))
        self.verifier.assert_not_awaited()
        self.provider.observe_deleted.return_value={'api_absent':True}
        self.manager.return_proof_next.clear()
        self.assertTrue(await finish_returning(self.manager,'locked',record))
        self.verifier.verify.assert_awaited_once_with(record,'proof')
        self.bootstrap.cleanup.assert_awaited_once_with('synthetic-handle','verified')
        self.store.release.assert_awaited_once_with('locked',3,'proof')

    async def test_drained_grace_requires_explicit_signal(self):
        h=SimpleNamespace(name='w',service_uid='s',pod_uid='p')
        for drained,grace in ((True,10),(False,30)):
            provider=SimpleNamespace(base='/synthetic',check_handle=lambda h:SimpleNamespace(mode='worker'),
                bound_manifests=lambda spec,h:{'pod':{},'service':{}},
                verify=lambda obj,meta,**kw:meta['metadata']['uid'],observe_deleted=AsyncMock(return_value={'api_absent':False}),
                call=AsyncMock(side_effect=[(200,{'metadata':{'uid':'s'}}),(200,{'metadata':{'uid':'p'}}),(202,None),(202,None)]))
            result=await k8s.KubernetesWorkerProvider.delete_worker(provider,h,drained=drained)
            self.assertFalse(result['reservation_releasable'])
            self.assertEqual([call.args[2]['gracePeriodSeconds'] for call in provider.call.await_args_list[2:]],[grace,grace])

    def temporary(self,phase):
        self.owner='f7a9'+'1'*8+'8'+'1'*3+'8'+'1'*15
        self.record.update(owner=self.owner,handle={'pod_uid':'id'},state='READY',status='ready')
        self.manager.handle.return_value=SimpleNamespace(name='w',node_name='node-c',pod_uid='id')
        pod={'metadata':{'uid':'id'},'spec':{'containers':[{'name':'exec'}],'restartPolicy':'Never','nodeName':'node-c'},
             'status':{'phase':phase,'containerStatuses':[{'name':'exec','state':{'terminated':{'exitCode':137}}}]}}
        self.provider.base='/synthetic'
        self.provider.check_handle=lambda handle:None
        self.provider.bound_manifests=lambda spec,handle:{'pod':pod}
        self.provider.call=AsyncMock(return_value=(200,pod))
        self.provider.verify=lambda expected,pod,terminating:pod['metadata']['uid']
        return pod

    @unittest.skipUnless(EXECUTION,'Execution manager only')
    async def test_terminal_temporary_no_idle_rpc_but_normal_release(self):
        self.temporary('Failed')
        self.manager.control=AsyncMock(side_effect=TimeoutError('already exited'))
        await self.manager.reconcile_one('locked',self.record)
        self.assertEqual([a.args[1] for a in self.manager.control.await_args_list],['activity'])
        self.store.mark_deleting.assert_awaited_once_with('locked',3,terminal_unconfirmed_handoff=True)
        self.verifier.verify.assert_awaited_once_with(self.record,'proof')
        self.store.release.assert_awaited_once_with('locked',3,'proof')

    @unittest.skipUnless(EXECUTION,'Execution manager only')
    async def test_terminal_delete_ack_is_not_node_proof(self):
        self.temporary('Succeeded')
        self.provider.delete_worker.return_value={'api_absent':False}
        await self.manager.terminate('locked',self.record)
        self.store.mark_deleting.assert_awaited_once()
        self.verifier.assert_not_awaited()
        self.store.release.assert_not_awaited()

    @unittest.skipUnless(EXECUTION,'Execution manager only')
    async def test_terminal_without_proof_holds_slot(self):
        self.temporary('Failed')
        self.verifier.verify.side_effect=RuntimeError('node')
        with self.assertRaisesRegex(RuntimeError,'node'):
            await self.manager.terminate('locked',self.record)
        self.bootstrap.cleanup.assert_not_awaited()
        self.store.release.assert_not_awaited()

    @unittest.skipUnless(EXECUTION,'Execution manager only')
    async def test_handoff_pending_or_ambiguous_never_deletes(self):
        pod=self.temporary('Running')
        self.manager.control=AsyncMock(return_value={'busy':True,'draining':False})
        with self.assertRaisesRegex(ReservationError,'TEMPORARY_TURN_HANDOFF_PENDING'):
            await self.manager.terminate('locked',self.record)
        pod['status']['phase']='Failed'
        pod['spec']['ephemeralContainers']=[{'name':'pending'}]
        self.manager.control.side_effect=TimeoutError('unknown')
        with self.assertRaises(TimeoutError):
            await self.manager.terminate('locked',self.record)
        self.store.mark_deleting.assert_not_awaited()
        self.provider.delete_worker.assert_not_awaited()
        self.store.release.assert_not_awaited()
