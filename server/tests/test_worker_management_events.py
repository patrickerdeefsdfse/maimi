"""Check the actual reservation update path using a synthetic row and clock."""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path
import sys
import unittest
from uuid import uuid4

if 'worker_reservations' not in sys.modules and find_spec('worker_reservations') is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'manager' / 'personal-cloud'))
from worker_reservations import Operation, PostgresReservations, ReservationError


class MemoryConnection:
    closed = False

    def __init__(self, owner_key, token):
        self.owner = dict(owner_key=owner_key, operation_id=token, storage=None, storage_admitted=False)
        self.row = dict(owner_key=owner_key, generation=1, revision=1, management={}, state='CLAIMED',
                        expires_at=100, catalog_hash='a'*64, policy_hash='b'*64,
                        created_at=datetime.fromtimestamp(1, timezone.utc))
        self.events = []
        self.result = None

    @asynccontextmanager
    async def transaction(self):
        yield

    async def execute(self, sql, args):
        if 'worker_runtime_owners' in sql and 'FOR UPDATE' in sql:
            self.result = self.owner
        elif 'worker_runtime_reservations' in sql and 'FOR UPDATE' in sql:
            self.result = self.row
        elif sql.startswith('UPDATE ') and 'RETURNING *' in sql:
            expires, catalog, policy, management, owner, generation = args
            assert (owner, generation) == (self.row['owner_key'], self.row['generation'])
            self.row = dict(self.row, expires_at=expires, catalog_hash=catalog, policy_hash=policy,
                            management=management.obj, revision=self.row['revision']+1)
            self.result = self.row
        elif 'INSERT INTO' in sql and 'worker_runtime_events' in sql:
            self.events.append((args[3], args[4].obj['fields']))
        else:
            raise AssertionError(sql)
        return self

    async def fetchone(self):
        return deepcopy(self.result)


async def exercise():
    store = PostgresReservations('unused')
    owner, token = uuid4().hex, str(uuid4())
    connection = MemoryConnection(owner, token)
    op = Operation(owner, token, connection, store)
    for i in range(1, 101):
        await store.update(op, 1, dict(expires_at=100+i, touched=i, work_touched=i,
                                      clients={'synthetic': i+10}, closed_at=5+i,
                                      release_pending=False, was_busy=False, completed_at=0,
                                      catalog_hash='a'*64, policy_hash='b'*64))
    heartbeats = len(connection.events)
    changes = [dict(was_busy=True), dict(was_busy=True), dict(release_pending=True, policy_hash='c'*64),
               dict(completed_at=80), dict(completed_at=81), dict(closed_at=None), dict(closed_at=90),
               dict(closed_at=92), dict(catalog_hash='d'*64), dict(completed_at=0, was_busy=False)]
    for fields in changes:
        await store.update(op, 1, fields)
    try:
        await store.update(op, 1, {'was_busy': True}, expected_revision=1)
    except ReservationError as error:
        assert str(error) == 'RESERVATION_REVISION_CHANGED'
    else:
        raise AssertionError('Expected stale revision to be fenced')
    return dict(heartbeat_count=heartbeats, transition_events=connection.events[heartbeats:],
                revision=connection.row['revision'], expiry=connection.row['expires_at'],
                last_client=connection.row['management']['clients']['synthetic'])


class ManagementEventsTest(unittest.TestCase):
    def test_only_meaningful_transitions_are_audited(self):
        observed = asyncio.run(exercise())
        self.assertEqual(observed['heartbeat_count'], 0)
        self.assertEqual([fields for kind, fields in observed['transition_events'] if kind == 'MANAGEMENT_UPDATED'],
                         [['was_busy'], ['policy_hash', 'release_pending'], ['completed_at'], ['closed_at'],
                          ['closed_at'], ['catalog_hash'], ['completed_at', 'was_busy']])
        self.assertEqual((observed['revision'], observed['expiry'], observed['last_client']), (111, 200, 110))


if __name__ == '__main__':
    unittest.main()
