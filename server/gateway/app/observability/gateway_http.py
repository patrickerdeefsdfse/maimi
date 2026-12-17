"""Content-free HTTP status counts and response-header latency histograms."""
from bisect import bisect_left
from threading import Lock
import math
import time
from uuid import uuid4
from starlette.requests import ClientDisconnect


# Counts are disjoint, so windows and gateway processes can be summed before
# calculating a percentile. The last bucket is open-ended.
BOUNDS_MS = (10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 120000)
METRICS = tuple('http_ms_' + str(i) for i in range(len(BOUNDS_MS) + 1))
ERRORS = 'http_5xx_count'

# A route contributes to exactly one counter. Neither the requested path nor
# any field taken from the request becomes a metric, tag or stored value.
SLOW_MS = 5000
_INTERNAL = {
    '/internal/personal-cloud/model/v1/chat/completions': 'worker_model',
    '/internal/personal-cloud/model/v1/models': 'worker_model_setup',
    '/internal/personal-cloud/model/v1/session': 'worker_model_setup',
    '/internal/personal-cloud/model/v1/vision-capability': 'worker_model_setup',
    '/internal/personal-cloud/search/messages': 'worker_search',
    '/internal/personal-cloud/search/bing': 'worker_search',
}
_ROOT_ASSETS = frozenset((
    '/manifest.webmanifest', '/favicon.svg', '/favicon-dark.svg', '/apple-touch-icon.png',
    '/icon-192.png', '/icon-512.png', '/icon-maskable-512.png',
))
_PUBLIC = {
    '/': 'portal',
    '/maimi': 'portal',
    '/maimi/': 'portal',
    '/maimi/download': 'download',
    '/maimi/admin': 'admin',
    '/maimi/admin/': 'admin',
    '/maimi/plugins': 'plugins',
    '/maimi/plugins/': 'plugins',
    '/__megmeet/enterprise/plugins': 'plugins',
    '/v1/models': 'model_catalog',
    '/v1/personal-model/models': 'model_catalog',
    '/v1/personal-cloud/models/refresh': 'model_catalog',
    '/__megmeet/desktop/models': 'model_catalog',
    '/__megmeet/desktop/models/refresh': 'model_catalog',
    '/v1/personal-model/chat/completions': 'model',
    '/v1/chat/run': 'model',
    '/v1/personal-cloud/open': 'workspace_open',
    '/v1/personal-cloud/queue/cancel': 'workspace_open',
    '/v1/personal-cloud/presence': 'presence',
    '/v1/personal-cloud/web/activity': 'presence',
    '/maimi/web': 'web_entry',
    '/maimi/web/': 'web_entry',
    '/maimi/web/chat': 'web_chat',
    '/api/session/prompt': 'session_send',
    '/api/session/create': 'session_create',
    '/api/session/uploadFileBinary': 'upload',
}
_PREFIXES = (
    (('/maimi/updates/windows/',), 'download'),
    (('/v1/plugin-admin/', '/v1/plugins/', '/__megmeet/enterprise/plugins/'), 'plugins'),
    (('/v1/connectors/', '/__megmeet/enterprise/connectors/'), 'connectors'),
    (('/plugins/', '/assets/', '/maimi/web/', '/maimi/plugins/assets/',
      '/maimi/admin/assets/', '/maimi/monitor/assets/'), 'assets'),
    (('/v1/storage/', '/api/workspaceFiles/', '/v1/personal-cloud/web/file'), 'files'),
    (('/api/session/', '/api/workspace/', '/v1/chat/history'), 'session'),
    (('/v1/personal-cloud/', '/api/', '/__megmeet/', '/ext/'), 'workspace'),
    (('/v1/iam/', '/v1/desktop/auth/'), 'login'),
    (('/v1/developer-monitor/', '/maimi/monitor/'), 'monitor'),
)
_WORKER_KINDS = frozenset(_INTERNAL.values())
_KINDS = _WORKER_KINDS | set(_PUBLIC.values()) | {kind for _, kind in _PREFIXES} | {'other'}
_COUNTERS = {kind: ('http_route_lt5_' + kind, 'http_route_ge5_' + kind) for kind in _KINDS}
_BY_METRIC = {metric: (kind, slow) for kind, pair in _COUNTERS.items() for slow, metric in enumerate(pair)}
ROUTE_METRICS = tuple(sorted(_BY_METRIC))


def route_kind(path):
    if path in ('/health', '/ready'):
        return None
    if path.startswith('/internal/'):
        return _INTERNAL.get(path)
    if path.startswith('/v1/personal-cloud/native/'):
        path = path[len('/v1/personal-cloud/native'):]
        # The proxied DSH root is a workspace, not the gateway home page.
        # A path within a workspace cannot impersonate a gateway endpoint.
        if path == '/' or path.startswith('/__megmeet/'):
            return 'workspace'
        if path not in _ROOT_ASSETS and not path.startswith(('/api/', '/plugins/', '/assets/', '/ext/')):
            return 'other'
    if path in _ROOT_ASSETS:
        return 'assets'
    kind = _PUBLIC.get(path)
    if kind:
        return kind
    for prefixes, kind in _PREFIXES:
        if path.startswith(prefixes):
            return kind
    return 'other'


class Histogram:
    def __init__(self):
        self.publisher = uuid4().hex
        self._lock = Lock()
        self._minutes = {}

    def observe(self, at, duration_ms, status, kind='other'):
        minute = int(at) // 60 * 60
        route = _COUNTERS.get(kind, _COUNTERS['other'])[duration_ms >= SLOW_MS]
        public = kind not in _WORKER_KINDS
        if public:
            metric = METRICS[bisect_left(BOUNDS_MS, duration_ms)]
        with self._lock:
            row = self._minutes.setdefault(minute, {})
            count, high = row.get(route, (0, 0))
            row[route] = (count + 1, max(duration_ms, high))
            if public:
                count, high = row.get(metric, (0, 0))
                row[metric] = (count + 1, max(duration_ms, high))
                if 500 <= status < 600:
                    row[ERRORS] = (row.get(ERRORS, (0, 0))[0] + 1, 0)
            if len(self._minutes) > 10:
                del self._minutes[min(self._minutes)]

    def ready(self, at, *, closing=False):
        current = int(at) // 60 * 60
        with self._lock:
            return [(minute, dict(row)) for minute, row in self._minutes.items() if minute < current or closing]

    def ack(self, minutes):
        with self._lock:
            for minute, snapshot in minutes:
                if self._minutes.get(minute) == snapshot:
                    del self._minutes[minute]


class GatewayHTTP:
    def __init__(self, app, histogram):
        self.app = app
        self.histogram = histogram

    async def __call__(self, scope, receive, send):
        kind = route_kind(scope.get('path', '')) if scope['type'] == 'http' else None
        if kind is None:
            return await self.app(scope, receive, send)
        start = time.monotonic()
        recorded = False
        failed_send = False
        async def measured(message):
            nonlocal recorded, failed_send
            if message['type'] == 'http.response.start' and not recorded:
                try:
                    await send(message)
                except OSError:
                    failed_send = True
                    raise
                recorded = True
                self.histogram.observe(time.time(), (time.monotonic() - start) * 1000, message['status'], kind)
            else:
                await send(message)
        try:
            await self.app(scope, receive, measured)
        except ClientDisconnect:
            # A disconnected client may never receive a response header.
            raise
        except Exception:
            if not recorded and not failed_send:
                # The gateway's outer Starlette error handler sends HTTP 500
                # for an unhandled application exception before headers.
                self.histogram.observe(time.time(), (time.monotonic() - start) * 1000, 500, kind)
            raise


def route_summary(rows):
    grouped = {}
    result = {'threshold_ms': SLOW_MS, 'public_count': 0, 'public_slow': 0,
              'internal_count': 0, 'internal_slow': 0}
    for row in rows:
        pair = _BY_METRIC.get(row['metric'])
        if pair is None:
            continue
        kind, slow = pair
        internal = kind in _WORKER_KINDS
        prefix = 'internal_' if internal else 'public_'
        entry = grouped.setdefault(kind, {'route': kind, 'internal': internal,
                                         'requests': 0, 'slow': 0, 'peak_ms': 0})
        count = int(row['count'])
        entry['requests'] += count
        entry['peak_ms'] = max(entry['peak_ms'], float(row['peak']))
        result[prefix + 'count'] += count
        if slow:
            entry['slow'] += count
            result[prefix + 'slow'] += count
    result['routes'] = sorted(grouped.values(), key=lambda x: (-x['slow'], -x['peak_ms'], x['route']))
    return result


def summarize(rows):
    buckets = {}
    for row in rows:
        if row['metric'] in _BY_METRIC:
            continue
        bucket = buckets.setdefault(row['bucket'], {})
        bucket[row['metric']] = (int(row['count']), float(row['peak']))
    points = []
    for minute, counts in sorted(buckets.items()):
        total = sum(counts.get(metric, (0, 0))[0] for metric in METRICS)
        if not total:
            continue
        def percentile(q):
            position = math.ceil(total * q)
            for index, metric in enumerate(METRICS):
                count, high = counts.get(metric, (0, 0))
                position -= count
                if position <= 0:
                    return min(high, BOUNDS_MS[index]) if index < len(BOUNDS_MS) else high
        failed = counts.get(ERRORS, (0, 0))[0]
        points.append({'bucket':minute, 'requests':total, 'failed':failed, 'error_ratio':failed / total,
                       'p50_ms':percentile(0.50), 'p95_ms':percentile(0.95)})
    return points
