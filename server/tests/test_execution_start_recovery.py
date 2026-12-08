"""A dead execution startup can enter the normal fence; a live or unknown worker cannot."""
import asyncio
import copy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, Mock
import sys
sys.path.insert(0, '/opt/personal-cloud')
from manager_kubernetes import ManagerService
from terminal_execution import terminal_execution


class ExecutionStartupRecovery(TestCase):
    def setUp(self):
        self.handle = SimpleNamespace(name="synthetic-worker", pod_uid="bound-uid", node_name="expected-node")
        self.record = {"status": "uncertain", "purpose":"worker", "generation":29, "handle": {"pod_uid":"bound-uid"}}
        self.pod = {
            "metadata": {"uid":"bound-uid"},
            "spec": {"nodeName":"expected-node", "restartPolicy":"Never",
                     "containers":[{"name":"worker"}], "initContainers":[{"name":"prepare"}]},
            "status": {"phase":"Failed", "containerStatuses":[{"name":"worker","state":{"terminated":{"exitCode":1}}}],
                       "initContainerStatuses":[{"name":"prepare","state":{"terminated":{"exitCode":0}}}]},
        }
        self.provider=Mock()
        self.provider.base="/synthetic"
        self.provider.bound_manifests.return_value={"pod":self.pod}
        self.provider.call=AsyncMock(side_effect=lambda *a:(200,self.pod))
        self.provider.verify.side_effect=lambda expected,pod,terminating:pod["metadata"]["uid"]
        self.provider.observe_deleted=AsyncMock(return_value={"api_absent":False})
        self.manager=SimpleNamespace(provider=self.provider,store=SimpleNamespace(role='execution'),
                                     handle=lambda _:self.handle, ready=AsyncMock(side_effect=RuntimeError("unavailable")),
                                     terminate=AsyncMock(), finish_termination=AsyncMock())

    def test_normal_termination_keeps_independent_proof(self):
        for status in ('starting','uncertain'):
            self.record['status']=status
            asyncio.run(ManagerService.reconcile_one(self.manager, 'existing-lock', self.record))
        self.assertEqual(self.manager.terminate.await_count,2)
        self.manager.terminate.assert_awaited_with('existing-lock',self.record)
        self.manager.finish_termination.assert_not_awaited()
        self.assertEqual(self.provider.bound_manifests.call_count,2)
        self.provider.manifests.assert_not_called()

    def test_inconclusive_observations_keep_fence(self):
        original=copy.deepcopy(self.pod)
        for obj,key,value in [
            ('metadata','uid','replacement'),('spec','nodeName','other-node'),('spec','restartPolicy','Always'),
            ('status','phase','Pending'),('status','ephemeralContainerStatuses',[{}]),('status','containerStatuses',[]),
            ('status','containerStatuses',[{'name':'worker','state':{'running':{}}}]),
            ('status','initContainerStatuses',[{'name':'prepare','state':{'waiting':{}}}]),
        ]:
            with self.subTest(field=key,value=value):
                self.pod=copy.deepcopy(original)
                self.pod[obj][key]=value
                with self.assertRaisesRegex(RuntimeError,'unavailable'):
                    asyncio.run(ManagerService.reconcile_one(self.manager, 'existing-lock', self.record))
        self.manager.terminate.assert_not_awaited()
        self.manager.finish_termination.assert_not_awaited()

    def test_unbound_and_maintenance_do_not_take_worker_path(self):
        for field,value in [('handle',{}),('purpose','maintenance')]:
            rec={**self.record,field:value}
            self.assertFalse(asyncio.run(terminal_execution(self.manager,rec)))
        self.provider.call.assert_not_awaited()

    def test_absent_objects_still_use_normal_proof(self):
        self.manager.store.mark_uncertain=AsyncMock()
        self.provider.observe_deleted.return_value={'api_absent':True}
        asyncio.run(ManagerService.reconcile_one(self.manager, 'existing-lock', self.record))
        self.manager.terminate.assert_not_awaited()
        self.manager.finish_termination.assert_awaited_once_with('existing-lock',self.record)


if __name__=='__main__':
    import unittest
    unittest.main()
