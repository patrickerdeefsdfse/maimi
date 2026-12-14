"""Early, bounded re-observation of a drained worker, never a second DELETE."""
import asyncio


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
        for delay in (2, 3):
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
    except Exception:
        # Contention, API or node failure leaves the normal durable reconciler
        # in charge. Never clear its backoff or infer that a process stopped.
        return
