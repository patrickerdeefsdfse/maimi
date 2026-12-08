"""Run in the manager environment against the real return admission method."""
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'manager' / 'personal-cloud'))
from manager_kubernetes import ManagerService


class ReturningTermination(unittest.IsolatedAsyncioTestCase):
    async def test_return_before_scheduled_reconciliation_requires_both_proofs(self):
        record = dict(owner='a'*32, generation=3, purpose='worker', handle={'node_name':'local'},
                      release_pending=True, attention_required=False, reconcile_after=None)
        for api_gone, node_proof, expected in ((False, False, False), (True, False, False), (True, True, True)):
            with self.subTest(api_gone=api_gone, node_proof=node_proof):
                handle = object()
                signed_proof = object()
                service = SimpleNamespace(
                    store=SimpleNamespace(role='chat', capacity=SimpleNamespace(pool=True)),
                    settings=SimpleNamespace(maximum_hosts=10), return_proof_next={},
                    return_proof_slots=asyncio.Semaphore(1), handle=Mock(return_value=handle),
                    provider=SimpleNamespace(observe_deleted=AsyncMock(return_value={'api_absent':api_gone})),
                    termination=AsyncMock(return_value=signed_proof, side_effect=None if node_proof else RuntimeError('unavailable')),
                    finish_termination=AsyncMock())
                result = await ManagerService.finish_returning_chat(service, 'op', record)
                self.assertEqual(result, expected)
                if expected:
                    service.finish_termination.assert_awaited_once_with('op', record, proof=signed_proof)
                else:
                    service.finish_termination.assert_not_awaited()
                if not api_gone:
                    service.termination.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
