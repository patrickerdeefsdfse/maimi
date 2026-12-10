"""Validated, idempotent incident receipts. Only an authenticated desktop grant may submit."""
import hashlib
import re
import time
from uuid import UUID

from .history_store import DAY, connect, owner_key


KINDS = frozenset(('runtime_main', 'runtime_host', 'runtime_renderer', 'update_check',
                   'update_download', 'update_install', 'installed'))
REASONS = frozenset(('none', 'network', 'disk', 'integrity', 'unknown'))


def validate(value, now):
    if not isinstance(value, dict) or value.keys() != {'id', 'kind', 'version', 'reason', 'at'}:
        raise ValueError('invalid outcome')
    if not all(type(value[k]) is str for k in ('id', 'kind', 'version', 'reason')):
        raise ValueError('invalid fields')
    identifier = UUID(value['id'])
    if (identifier.version != 4 or str(identifier) != value['id'] or value['kind'] not in KINDS
            or value['reason'] not in REASONS or (value['kind'] == 'installed') != (value['reason'] == 'none')
            or not re.fullmatch(r'(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})', value['version'])
            or type(value['at']) is not int or not now - 7 * DAY <= value['at'] <= now + 300):
        raise ValueError('invalid outcome')


def record(user, instance, value):
    now = int(time.time())
    validate(value, now)
    device = hashlib.sha256((owner_key(user) + ':' + str(UUID(instance))).encode()).hexdigest()[:32]
    with connect() as c:
        # Serialize only submissions for this device across the two gateways.
        c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 43))', (device,))
        if c.execute('SELECT 1 FROM maimi_monitor.desktop_outcomes WHERE device_key=%s AND event_id=%s',
                     (device, value['id'])).fetchone():
            return True
        count = c.execute('SELECT count(*) AS n FROM maimi_monitor.desktop_outcomes WHERE device_key=%s AND received >= %s',
                          (device, now - DAY)).fetchone()['n']
        if count >= 100:
            return False
        c.execute('''INSERT INTO maimi_monitor.desktop_outcomes
                  (device_key,event_id,occurred,received,version,kind,reason) VALUES (%s,%s,%s,%s,%s,%s,%s)''',
                  (device, value['id'], value['at'], now, value['version'], value['kind'], value['reason']))
    return True
