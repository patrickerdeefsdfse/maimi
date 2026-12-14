"""A fast recheck cannot itself authorize cleanup or another generation."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'manager' / 'personal-cloud'))
from deletion_followup import schedule_deletion_check


class FollowupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.record = dict(owner='a'*32, generation=7, purpose='worker', status='ready',
                           release_pending=True, handle={'pod_uid':'old'}, image='sha256:old')
        self.current = {**self.record, 'status':'deleting'}
        self.locked = False

        @asynccontextmanager
        async def operation(owner):
            self.assertFalse(self.locked)
            self.locked = True
            try:
                yield 'locked'
            finally:
                self.locked = False

        async def wait(delay):
            self.assertFalse(self.locked)

        self.sleep = AsyncMock(side_effect=wait)
        self.service = SimpleNamespace(
            jobs=set(), deletion_checks=set(),
            store=SimpleNamespace(operation=operation, get=AsyncMock(return_value=self.current)),
            handle=lambda row: SimpleNamespace(**row['handle'], bound_image=row['image']),
            provider=SimpleNamespace(observe_deleted=AsyncMock(return_value={'api_absent':True})),
            finish_termination=AsyncMock())

    async def run_once(self):
        with patch('deletion_followup.asyncio.sleep', self.sleep):
            self.assertTrue(schedule_deletion_check(self.service, self.record))
            await asyncio.gather(*self.service.jobs)
        self.assertFalse(self.service.jobs or self.service.deletion_checks or self.locked)

    async def test_recheck_requires_original_handle_and_uses_existing_verifier(self):
        self.service.provider.observe_deleted.side_effect = [{'api_absent':False}, {'api_absent':True}]
        proof_observations = []
        async def finish(op, record):
            proof_observations.append((self.locked, op, record))
        self.service.finish_termination.side_effect = finish
        await self.run_once()
        self.assertEqual([call.args[0] for call in self.sleep.await_args_list], [2, 3])
        self.assertEqual(proof_observations, [(True, 'locked', self.current)])
        self.assertEqual(self.service.store.get.await_count, 2)

    async def test_changed_generation_handle_image_or_state_skips_probe(self):
        for change in ({'owner':'b'*32}, {'generation':8}, {'status':'released'}, {'status':'uncertain'},
                       {'purpose':'files'}, {'release_pending':False}, {'attention_required':True},
                       {'reconcile_attempts':1}, {'handle':{'pod_uid':'other'}}, {'image':'sha256:other'}):
            with self.subTest(change=change):
                self.service.store.get.return_value = {**self.current, **change}
                await self.run_once()
                self.service.provider.observe_deleted.assert_not_awaited()
                self.service.finish_termination.assert_not_awaited()

    async def test_non_drained_and_maintenance_workers_never_scheduled(self):
        for changed in ({'status':'deleting'}, {'release_pending':False}, {'purpose':'files'},
                        {'attention_required':True}, {'handle':None}, {'reconcile_attempts':1}):
            self.assertFalse(schedule_deletion_check(self.service, {**self.record, **changed}))
        self.assertFalse(self.service.jobs)

    async def test_present_ambiguous_and_failed_observations_stay_charged(self):
        observe = self.service.provider.observe_deleted
        for observed, probes in (({'api_absent':False},2), ({'api_absent':1},1), ({},1), (RuntimeError(),1)):
            observe.reset_mock()
            observe.side_effect = [observed] * 2
            await self.run_once()
            self.assertEqual(observe.await_count, probes)
            self.service.finish_termination.assert_not_awaited()

    async def test_busy_lock_and_missing_node_proof_fall_back_to_sweep(self):
        operation = self.service.store.operation
        with patch.object(self.service.store, 'operation', side_effect=RuntimeError('busy')):
            await self.run_once()
        self.assertIs(self.service.store.operation, operation)
        self.service.finish_termination.assert_not_awaited()
        self.service.finish_termination.side_effect = RuntimeError('node unavailable')
        await self.run_once()
        self.service.finish_termination.assert_awaited_once()
        self.assertEqual(self.service.provider.observe_deleted.await_count, 1)

    async def test_bounded_deduplicated_tasks_and_shutdown(self):
        for _ in range(2):
            self.assertTrue(schedule_deletion_check(self.service, self.record))
        self.assertTrue(schedule_deletion_check(self.service, {**self.record, 'owner':'b'*32}))
        self.assertFalse(schedule_deletion_check(self.service, {**self.record, 'owner':'c'*32}))
        self.assertEqual(len(self.service.jobs), 2)
        for task in self.service.jobs:
            task.cancel()
        await asyncio.gather(*self.service.jobs, return_exceptions=True)
        self.assertFalse(self.service.jobs or self.service.deletion_checks)
        self.service.finish_termination.assert_not_awaited()
