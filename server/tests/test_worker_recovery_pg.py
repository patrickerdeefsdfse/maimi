"""Run with the same isolated PostgreSQL setup as test_manager_readiness_pg.py."""
import asyncio
import json
import sys
import time
from unittest.mock import AsyncMock, patch
from uuid import uuid4


async def terminal_handoff(manager):
    """Real ledger and owner lock, simulated Pod and independent node proof."""
    from k8s_worker_provider import Handle
    from worker_reservations import VerifiedTermination, handle_digest
    from manager_kubernetes import OpenBody
    store, provider = manager.store, manager.provider
    owner = 'f7a9'+'1'*8+'8'+'1'*3+'8'+'1'*15
    body = OpenBody(lease='mcl_'+'l'*43, catalog={}, expires_at=int(time.time()) + 900,
                    network_mode='confidential', temporary_turn=True, resource_class='office')
    async def create(spec, secret, uids):
        return Handle(provider.config.namespace, 'fixture', spec.owner, spec.generation,
                      spec.name, str(uuid4()), str(uuid4()), spec.catalog_chunks, spec.node_name,
                      secret, None, None, spec.mode, spec.empty_storage, spec.resource_class, spec.network_mode)
    with patch.object(provider, 'create_worker', create), patch.object(provider, 'ensure_owner_storage',
            AsyncMock(return_value={'state': None, 'files': None})):
        await manager._open(owner, body)
    record = await store.get(owner)
    assert record['status'] == 'ready' and not record.get('storage_uids')
    handle = manager.handle(record)
    pod = {'metadata': {'uid': handle.pod_uid},
           'spec': {'containers':[{'name':'worker'}], 'nodeName':handle.node_name, 'restartPolicy':'Never'},
           'status': {'phase':'Failed', 'containerStatuses': [
               {'name':'worker','state':{'terminated':{'exitCode':137}}}]}}
    provider.check_handle = lambda h: None
    provider.bound_manifests = lambda spec, h: {'pod': pod}
    provider.base = '/fixture'
    provider.call = AsyncMock(return_value=(200, pod))
    provider.verify = lambda expected, pod, terminating: pod['metadata']['uid']
    provider.delete_worker = AsyncMock(return_value={'api_absent': False})
    provider.observe_deleted = AsyncMock(return_value={'api_absent': True})
    provider.cleanup = AsyncMock()
    verified = VerifiedTermination(owner, record['generation'], handle_digest(record['handle']),
                                   str(uuid4()), '0'*64)
    manager.termination = AsyncMock(return_value='fixture')
    manager.termination.verify = AsyncMock(return_value=verified)
    store._termination_verifier = AsyncMock(return_value=verified)
    manager.control = AsyncMock(side_effect=TimeoutError('already exited'))
    async with store.operation(owner) as op:
        await manager.reconcile_one(op, record)
    deleting = await store.get(owner)
    assert deleting['state'] == 'DELETING'
    assert deleting['last_error_code'] == 'TEMPORARY_TERMINAL_HANDOFF_UNCONFIRMED'
    assert [call.args[1] for call in manager.control.await_args_list] == ['activity']
    assert not manager.termination.called
    async with store.operation(owner) as op:
        await manager.reconcile_one(op, deleting)
    assert (await store.get(owner))['release_audit_id'] == verified.audit_id
    provider.cleanup.assert_awaited_once()
    manager.termination.verify.assert_awaited_once()
    store._termination_verifier.assert_awaited_once()


async def run(role):
    from test_manager_readiness_pg import (CapacityPolicy, DSN, ExecutionPool, ManagerService,
        NodeBudget, PostgresReservations, ProviderFixture, ReservationError, Settings)
    from manager_kubernetes import OpenBody
    pool = ExecutionPool((NodeBudget('worker-test', 4000, 8192, 4096, 2, 2),))
    store = PostgresReservations(DSN, capacity=CapacityPolicy(
        maximum_hosts=2, startup_parallelism=2, pool=pool), role=role)
    provider = ProviderFixture()
    manager = ManagerService(store, provider, provider, None, Settings(maximum_hosts=2))
    body = OpenBody(lease='mcl_'+'l'*43, catalog={'data': [], 'default_model': None},
                    expires_at=int(time.time()) + 900)
    checks = []
    owner = uuid4().hex
    try:
        async with store.sweep_guard() as first, store.sweep_guard() as second:
            assert first and not second
        async with store.sweep_guard() as next_sweep:
            assert next_sweep
        checks.append('exclusive_sweep_and_reacquire')

        async with store.operation(owner) as op:
            await store.admit(op, expires_at=body.expires_at, catalog_hash='0'*64, policy_hash='1'*64,
                              resource_class='chat' if role == 'chat' else body.resource_class)
        pending = await store.get(owner)
        assert pending['preparing_worker'] and pending['status'] == 'starting'
        async with store.operation(owner) as op:
            await manager.reconcile_one(op, pending)
        assert (await store.get(owner))['status'] == 'released'
        checks.append('cancel_interrupted_admission')

        for index, method in enumerate(('ensure_owner_storage', 'ensure'), 2):
            with patch.object(provider, method, AsyncMock(side_effect=TimeoutError('fixture'))):
                try:
                    await manager._open(owner, body)
                except TimeoutError:
                    pass
                else:
                    raise AssertionError('expected cancellation')
            row = await store.get(owner)
            assert row['generation'] == index and row['state'] == 'RELEASED'
            assert row['release_audit_id'] and row['last_error_code'] == 'WORKER_PREPARATION_CANCELLED'
            assert not row['handle'] and row['runtime_fingerprint'] is None
            assert not row.get('preparing_worker') and not provider.created
            checks.append('cancel_before_worker_' + method)

        await manager._open(owner, body)
        ready = await store.get(owner)
        assert ready['generation'] == 4 and ready['status'] == 'ready'
        assert not ready.get('preparing_worker') and provider.created == [owner]
        checks.append('successful_retry_new_generation')

        if role == 'execution':
            await terminal_handoff(manager)
            checks.append('terminal_handoff_not_claimed_and_proof_required')

        other = uuid4().hex
        with patch.object(provider, 'create_worker', AsyncMock(side_effect=TimeoutError('fixture'))):
            try:
                await manager._open(other, body)
            except TimeoutError:
                pass
            else:
                raise AssertionError('expected ambiguous create')
        row = await store.get(other)
        assert row['status'] == 'uncertain' and not row.get('preparing_worker')
        async with store.operation(other) as op:
            try:
                await store.cancel_preparation(op, row['generation'])
            except ReservationError as exc:
                assert str(exc) == 'WORKER_PREPARATION_NOT_CANCELLABLE'
            else:
                raise AssertionError('ambiguous create cannot be released')
        assert len(await store.list_active()) == 2
        checks.append('ambiguous_create_holds_capacity')
    finally:
        await store.close_query_pool()
        await manager.client.aclose()
    return checks


if __name__ == '__main__':
    from test_manager_readiness_pg import prepare_db
    assert __debug__ and sys.argv[1] in ('chat', 'execution')
    prepare_db()
    print(json.dumps(asyncio.run(run(sys.argv[1]))))
