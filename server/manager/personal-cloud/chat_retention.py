"""Advisory retention for idle chat hosts. This policy never grants a session."""
import asyncio
import re
import time
from datetime import datetime


def business_hours(now):
    local = time.gmtime(now + 8 * 3600)
    return local.tm_wday < 5 and 510 <= local.tm_hour * 60 + local.tm_min < 1140


def retained_seconds(normal, extended, pressure, *, waiting, load=None, healthy=False):
    if waiting:
        return min(normal, pressure)
    if load is None:
        return normal
    if not healthy or load >= .7:
        return min(normal, 900)
    if load < .6:
        return extended
    low = min(normal, 900)
    return round(low + (extended - low) * (.7 - load) / .1)


def memory_bytes(quantity):
    match = re.fullmatch(r'([0-9]+)(Ki|Mi|Gi|Ti)?', str(quantity))
    if not match:
        raise ValueError('MEMORY_QUANTITY_INVALID')
    return int(match[1]) * 1024 ** {None: 0, 'Ki': 1, 'Mi': 2, 'Gi': 3, 'Ti': 4}[match[2]]


def node_has_headroom(node, status, metrics, now):
    if any(obj.get('metadata', {}).get('name') != node for obj in (status, metrics)):
        return False
    system = status['status']
    conditions = {c['type']: c['status'] for c in system['conditions']}
    if conditions.get('Ready') != 'True' or conditions.get('MemoryPressure') != 'False':
        return False
    observed = datetime.fromisoformat(metrics['timestamp'].replace('Z', '+00:00'))
    if observed.tzinfo is None or not -2 <= now - observed.timestamp() <= 90:
        return False
    capacity = memory_bytes(system['allocatable']['memory'])
    usage = memory_bytes(metrics['usage']['memory'])
    return 0 < usage < capacity and capacity - usage >= max(2 * 1024**3, capacity // 4)


async def memory_healthy(provider, cache, node):
    previous = cache.get(node)
    if previous and time.monotonic() < previous[0]:
        return previous[1]
    try:
        (code, info), (metric_code, metrics) = await asyncio.wait_for(asyncio.gather(
            provider.call('GET', '/api/v1/nodes/' + node),
            provider.call('GET', '/apis/metrics.k8s.io/v1beta1/nodes/' + node)), timeout=1.5)
        healthy = code == metric_code == 200 and node_has_headroom(node, info, metrics, time.time())
    except Exception:
        healthy = False
    cache[node] = (time.monotonic() + (20 if healthy else 5), healthy)
    return healthy
