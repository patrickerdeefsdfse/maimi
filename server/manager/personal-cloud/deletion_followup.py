"""Early, bounded re-observation of a drained worker, never a second DELETE."""
import asyncio
from datetime import datetime, timezone
import time


def deletion_in_progress(record, observation):
    """Allow a short normal teardown window only for observed terminating objects."""
    if (record.get('status') != 'deleting' or observation.get('api_absent') is not False
            or observation.get('deletion_pending') is not True or not record.get('updated_at')):
        return False
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(record['updated_at'])).total_seconds()
    return 0 <= age < 45


async def finish_returning(service, op, record):
    """Bounded proof on a fresh authenticated open while the reaper is waiting."""
    if (not service.store.capacity.pool or record['purpose'] != 'worker' or not record.get('handle')
            or not record.get('release_pending') or record.get('attention_required')
            or service.return_proof_slots.locked()):
        return False
    now = time.monotonic()
    key = (record['owner'], record['generation'])
    if service.return_proof_next.get(key, 0) > now:
        return False
    if len(service.return_proof_next) >= service.settings.maximum_hosts:
        service.return_proof_next = {k: v for k, v in service.return_proof_next.items() if v > now}
        if len(service.return_proof_next) >= service.settings.maximum_hosts:
            return False
    service.return_proof_next[key] = now + 2.0
    handle = service.handle(record)
    async def stopped():
        state = await service.provider.observe_deleted(handle)
        if state.get('api_absent') is True:
            return await service.termination(handle)
    async with service.return_proof_slots:
        try:
            proof = await asyncio.wait_for(stopped(), 6.0)
        except asyncio.TimeoutError:
            service.return_proof_next[key] = time.monotonic() + 15
            return False
        except Exception:
            return False
    if proof is None:
        return False
    # Publication, cleanup and release must finish under the owner lock.
    # Do not apply an observation timeout to these writes.
    await service.finish_termination(op, record, proof=proof)
    return True


def schedule_deletion_check(service, record):
    # A pending task holds neither a PostgreSQL connection nor an owner lock
    # while sleeping. Capacity stays charged to the durable DELETING row.
    if (record.get('purpose') != 'worker' or record.get('status') != 'ready'
            or record.get('release_pending') is not True or record.get('attention_required')
            or record.get('reconcile_attempts') or not record.get('handle')):
        return False
    key = record['owner'], record['generation']
    pending = service.deletion_checks
    if key in pending:
        return True
    if len(pending) >= 2:
        return False
    task = asyncio.create_task(_follow_up(service, *key, service.handle(record)))
    pending.add(key)
    service.jobs.add(task)

    def finished(done):
        pending.discard(key)
        service.jobs.discard(done)

    task.add_done_callback(finished)
    return True


async def _follow_up(service, owner, generation, expected_handle):
    # Foreground deletion is asynchronous. Probe at approximately 2s and 5s
    # instead of blocking the fleet-wide sweep or retrying the delete.
    try:
        for step, delay in enumerate((2, 3, 3, 3, 3)):
            await asyncio.sleep(delay)
            async with service.store.operation(owner) as op:
                current = await service.store.get(owner)
                if (not current or current['generation'] != generation or current['owner'] != owner
                        or current['status'] != 'deleting' or current['purpose'] != 'worker'
                        or current.get('release_pending') is not True or current.get('attention_required')
                        or current.get('reconcile_attempts')):
                    return
                observed_handle = service.handle(current)
                # The separately pinned image is not a dataclass equality field.
                if observed_handle != expected_handle or observed_handle.bound_image != expected_handle.bound_image:
                    return
                observation = await service.provider.observe_deleted(expected_handle)
                if observation.get('api_absent') is True:
                    # The normal node proof, verifier, cleanup and release are
                    # still mandatory and run under the reacquired owner lock.
                    await service.finish_termination(op, current)
                    return
                if observation.get('api_absent') is not False:
                    return
                if step >= 1 and observation.get('deletion_pending') is not True:
                    return
    except Exception:
        # Contention, API or node failure leaves the normal durable reconciler
        # in charge. Never clear its backoff or infer that a process stopped.
        return
