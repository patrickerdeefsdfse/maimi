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


class Histogram:
    def __init__(self):
        self.publisher = uuid4().hex
        self._lock = Lock()
        self._minutes = {}

    def observe(self, at, duration_ms, status):
        minute = int(at) // 60 * 60
        index = bisect_left(BOUNDS_MS, duration_ms)
        with self._lock:
            row = self._minutes.setdefault(minute, {})
            metric = METRICS[index]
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
        path = scope.get('path', '')
        if scope['type'] != 'http' or path in ('/health', '/ready') or path.startswith('/internal/'):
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
                self.histogram.observe(time.time(), (time.monotonic() - start) * 1000, message['status'])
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
                self.histogram.observe(time.time(), (time.monotonic() - start) * 1000, 500)
            raise


def summarize(rows):
    buckets = {}
    for row in rows:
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
