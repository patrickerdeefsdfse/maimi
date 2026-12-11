"""Content-free diagnostics for a gateway request and its trusted company calls."""
from collections import deque
from contextvars import ContextVar
import threading
import time
from uuid import uuid4


HEADER = 'X-Maimi-Trace-Id'
WIRE = HEADER.lower().encode('ascii')
current = ContextVar('maimi_request_trace', default=None)
TITLES = {'TRACE_SERVER_ERROR': '网关请求失败', 'TRACE_LIMITED': '网关请求达到限流阈值',
          'TRACE_EW_MATERIAL': '物料选型查询失败', 'TRACE_EW_KB': '知识库查询失败',
          'TRACE_ORDER_ERROR': '销售订单接口调用失败'}
_lock = threading.Lock()
_recent = deque(maxlen=256)
_budget = {}


def remember(code):
    trace = current.get()
    if trace is None or code not in TITLES:
        return
    now = int(time.time())
    with _lock:
        # Each category has its own budget; aggregate counters continue after this limit.
        bucket, used = _budget.get(code, (0, 0))
        minute = now // 60
        used = used if bucket == minute else 0
        if used >= 12:
            return
        _budget[code] = (minute, used + 1)
        source = {'TRACE_ORDER_ERROR': 'sales-orders', 'TRACE_EW_MATERIAL': 'material-selection',
                  'TRACE_EW_KB': 'enterprise-knowledge'}.get(code, 'gateway')
        level = 'WARN' if code == 'TRACE_LIMITED' else 'ERROR'
        _recent.append((now, source, trace, level, code, 1))


def recent(now):
    with _lock:
        # The database insert is idempotent. Keep a short retry window across polls.
        return [row for row in _recent if row[0] >= now - 180]


class RequestTrace:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        trace = uuid4().hex
        scope.setdefault('state', {})['maimi_trace_id'] = trace
        token = current.set(trace)
        reported = False

        async def respond(message):
            nonlocal reported
            if message['type'] == 'http.response.start':
                status = message['status']
                if status >= 500 or status == 429:
                    remember('TRACE_LIMITED' if status == 429 else 'TRACE_SERVER_ERROR')
                    reported = True
                headers = [(k, v) for k, v in message.get('headers', ()) if k.lower() != WIRE]
                message = {**message, 'headers': [*headers, (WIRE, trace.encode('ascii'))]}
            await send(message)

        try:
            await self.app(scope, receive, respond)
        except Exception:
            if not reported:
                remember('TRACE_SERVER_ERROR')
            raise
        finally:
            current.reset(token)
