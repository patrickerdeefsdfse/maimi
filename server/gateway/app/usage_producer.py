"""Private, bounded gateway metadata producers. No request-body ingestion API.

Call configure once from gateway startup with its private MetadataStore. Hooks
receive a previously validated TrustedActor. They never retain prompt, reply,
filename, URL, raw error, credential, or provider model identifier.
"""
from __future__ import annotations

from collections import OrderedDict
from bisect import bisect_left
import json
import queue
import re
import threading
import time
from uuid import UUID, uuid4, uuid5

from .desktop_auth import TrustedActor

KINDS = frozenset({'model', 'task', 'office'})
TERMINAL = frozenset({'succeeded', 'failed', 'cancelled'})
USER = re.compile(r'^M[0-9]{8}$')
NAMESPACE = UUID('8f676644-3356-4e43-9cf9-143a42809c6f')
_sink = None

# These process counters are independent of employee usage records. Count only
# a successful upstream response and never store arbitrary model names.
_RELEASE = re.compile(r'deepseek-v4\.1-flash-(?:2026|26)?(1214|1017)', re.I | re.ASCII)
_release_lock = threading.Lock()
_releases = dict.fromkeys(('1214', '1017', 'unspecified'), 0)


def release_lines():
    with _release_lock:
        return [f'maimi_model_responses_total{{revision="{rev}"}} {count}'
                for rev, count in _releases.items()]


class ModelStreamTimings:
    """Fixed process-local histograms. Update once after forwarding, read on private scrapes."""
    bounds = (.1, .5, 1, 2.5, 5, 10, 20, 30, 60, 120)

    def __init__(self):
        self.lock = threading.Lock()
        self.requests = 0
        self.bins = {name: [0] * (len(self.bounds) + 1) for name in ('headers', 'first_text')}
        self.sums = {name: 0. for name in self.bins}

    def observe(self, headers, first_text):
        with self.lock:
            self.requests += 1
            for name, value in (('headers', headers), ('first_text', first_text)):
                if value is not None:
                    self.bins[name][bisect_left(self.bounds, value)] += 1
                    self.sums[name] += value

    def lines(self):
        with self.lock:
            requests = self.requests
            rows = [(name, tuple(counts), self.sums[name]) for name, counts in self.bins.items()]
        prefix = 'maimi_model_stream_upstream_seconds'
        out = ['# TYPE maimi_model_stream_finished_requests_total counter',
               f'maimi_model_stream_finished_requests_total {requests}',
               '# HELP ' + prefix + ' Elapsed from upstream send to accepted HTTP response headers or first nonblank SSE text delta.',
               '# TYPE ' + prefix + ' histogram']
        for name, counts, total in rows:
            cumulative = 0
            for bound, count in zip((*self.bounds, '+Inf'), counts):
                cumulative += count
                out.append(f'{prefix}_bucket{{stage="{name}",le="{bound}"}} {cumulative}')
            out.append(f'{prefix}_count{{stage="{name}"}} {cumulative}')
            out.append(f'{prefix}_sum{{stage="{name}"}} {total:.6f}')
        return out


model_stream_timings = ModelStreamTimings()


def owner(actor):
    # Type is necessary but not sufficient: hooks are ONLY placed after actual
    # actor validation, not at an HTTP body/header boundary.
    return actor.user_no if isinstance(actor, TrustedActor) and USER.fullmatch(actor.user_no) else None


class Dispatcher:
    """Bounded in-memory handoff; SQLite/fsync never runs on the request loop."""
    def __init__(self, store, capacity=1024):
        if type(capacity) is not int or not 1 <= capacity <= 4096:
            raise ValueError('INVALID_QUEUE_LIMIT')
        self.store = store
        self.queue = queue.Queue(capacity)
        self.losses = {}
        self.lock = threading.RLock()
        self.closed = False
        for kind in KINDS:
            store.enable_source(kind)
        self.thread = threading.Thread(target=self._run, name='maimi-usage-metadata', daemon=True)
        self.thread.start()

    def _loss(self, kind, stamp):
        with self.lock:
            self.losses[kind] = max(stamp, self.losses.get(kind, 0))

    def submit(self, principal, event, *, observed=False):
        with self.lock:
            if self.closed:
                self._loss(event['kind'], event['completed_at'])
                return False
            try:
                self.queue.put_nowait((principal, event, observed))
                return True
            except queue.Full:
                self._loss(event['kind'], event['completed_at'])
                return False

    def _report_losses(self):
        with self.lock:
            pending, self.losses = self.losses, {}
        for kind, stamp in pending.items():
            try:
                self.store.record_loss(kind, stamp)
            except Exception:
                self._loss(kind, stamp)

    def _run(self):
        while not self.closed or not self.queue.empty():
            self._report_losses()
            try:
                principal, event, observed = self.queue.get(timeout=.05)
            except queue.Empty:
                continue
            try:
                method = self.store.record_observed_event if observed else self.store.record_event
                method(trusted_owner=principal, event=event)
            except Exception:
                self._loss(event['kind'], event['completed_at'])
            finally:
                self.queue.task_done()
        self._report_losses()

    def drain(self, timeout=2):
        """Shutdown/tests only; never called by a request or stream chunk."""
        deadline = time.monotonic() + timeout
        while self.queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(.002)
        return self.queue.unfinished_tasks == 0

    def close(self, timeout=2):
        with self.lock:
            self.closed = True
        self.thread.join(timeout)
        return not self.thread.is_alive()


def configure(store, *, capacity=1024):
    global _sink
    if _sink is not None:
        raise RuntimeError('USAGE_PRODUCER_ALREADY_CONFIGURED')
    _sink = Dispatcher(store, capacity)
    return _sink


def shutdown():
    global _sink
    current, _sink = _sink, None
    _office.clear()
    return current.close() if current else True


def token(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def usage(value):
    """Provider-reported totals only. Cache misses are NOT cache writes."""
    result = dict.fromkeys(('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens'))
    if not isinstance(value, dict):
        return result
    result['input_tokens'] = token(value.get('prompt_tokens'))
    result['output_tokens'] = token(value.get('completion_tokens'))
    details = value.get('prompt_tokens_details')
    read = token(details.get('cached_tokens')) if isinstance(details, dict) else None
    hit = token(value.get('prompt_cache_hit_tokens'))
    if read is None:
        read = hit
    elif hit is not None and read != hit:
        read = None
    if read is not None and result['input_tokens'] is not None and read > result['input_tokens']:
        read = None
    result['cache_read_tokens'] = read
    # No currently supported Chat Completions field establishes cache writes.
    return result


class SSEUsage:
    """A 64KiB maximum event tap. It cannot alter the forwarded stream bytes."""
    LIMIT = 65536

    def __init__(self):
        self.line = bytearray()
        self.data = bytearray()
        self.discard_line = False
        self.discard_event = False
        self.invalid = False
        self.revision = None
        self.done = False
        self.failed = False
        self.tokens = usage(None)
        self.seen_text = False

    def feed(self, chunk):
        for part in chunk.splitlines(keepends=True):
            end = part.endswith(b'\n')
            if not self.discard_line:
                if len(self.line) + len(part) > self.LIMIT:
                    self.line.clear()
                    self.discard_line = self.discard_event = self.invalid = True
                else:
                    self.line.extend(part)
            if not end:
                continue
            if not self.discard_line:
                line = bytes(self.line).rstrip(b'\r\n')
                if not line:
                    self._event()
                elif line.startswith(b'data:') and not self.discard_event:
                    value = line[5:]
                    if value.startswith(b' '):
                        value = value[1:]
                    if len(self.data) + len(value) + 1 > self.LIMIT:
                        self.data.clear()
                        self.discard_event = self.invalid = True
                    else:
                        if self.data:
                            self.data.extend(b'\n')
                        self.data.extend(value)
            self.line.clear()
            self.discard_line = False

    def _event(self):
        raw = bytes(self.data)
        self.data.clear()
        if self.discard_event:
            self.discard_event = False
            return
        if not raw:
            return
        if self.done:
            self.invalid = True
            return
        if raw == b'[DONE]':
            self.done = True
            return
        try:
            value = json.loads(raw)
            if not isinstance(value, dict):
                self.invalid = True
                return
            if 'model' in value:
                self.observe_response(value['model'])
            if value.get('error') is not None:
                self.failed = True
            elif not self.seen_text and isinstance(value.get('choices'), list):
                for choice in value['choices']:
                    delta = choice.get('delta') if isinstance(choice, dict) and choice.get('index', 0) == 0 else None
                    text = delta.get('content') if isinstance(delta, dict) else None
                    if isinstance(text, str) and text and not text.isspace():
                        self.seen_text = True
                        break
            if 'usage' in value and value['usage'] is not None:
                self.tokens = usage(value['usage'])
        except (ValueError, UnicodeError, RecursionError):
            self.invalid = True

    def observe_response(self, model):
        if not isinstance(model, str) or not model:
            return
        match = _RELEASE.fullmatch(model)
        value = match[1] if match else 'unspecified'
        if self.revision is None:
            self.revision = value
        elif self.revision != value:
            self.revision = 'unspecified'

    def status(self):
        if self.failed:
            return 'failed'
        return 'succeeded' if self.done and not self.invalid and not self.line and not self.data else 'unknown'

    def clear(self):
        self.line.clear()
        self.data.clear()


class ModelMeter:
    def __init__(self, principal, sink):
        self.principal, self.sink = principal, sink
        self.id = str(uuid4())
        self.started = time.monotonic()
        self.parser = SSEUsage()
        self.finished = False
        self.sent_at = None
        self.header_delay = None
        self.text_delay = None

    def feed(self, chunk, received_at=None):
        if not self.finished:
            self.parser.feed(chunk)
            if self.text_delay is None and self.sent_at is not None and received_at is not None and self.parser.seen_text:
                self.text_delay = max(0., received_at - self.sent_at)

    def observe_response(self, model):
        if not self.finished:
            self.parser.observe_response(model)

    def finish(self, status=None, reported_usage=None):
        if self.finished:
            return
        self.finished = True
        if self.sent_at is not None:
            model_stream_timings.observe(self.header_delay, self.text_delay)
        tokens = usage(reported_usage) if reported_usage is not None else self.parser.tokens
        event = {'event_id': self.id, 'kind': 'model', 'completed_at': time.time(),
                 'status': status or self.parser.status(),
                 'duration_ms': max(0, int((time.monotonic() - self.started) * 1000)), **tokens}
        if event['status'] == 'succeeded':
            with _release_lock:
                _releases[self.parser.revision or 'unspecified'] += 1
        self.parser.clear()
        self.sink.submit(self.principal, event)


def model(actor):
    principal = owner(actor)
    return ModelMeter(principal, _sink) if principal and _sink else None


def _event(actor, kind, job, status, started=None):
    principal = owner(actor)
    if not principal or not _sink or status not in {'succeeded', 'failed', 'cancelled', 'unknown'}:
        return
    # The identifier is a deterministic opaque UUID, not a retained job/session.
    event_id = str(uuid5(NAMESPACE, kind + ':' + principal + ':' + actor.auth_session_id + ':' + job))
    event = {'event_id': event_id, 'kind': kind, 'completed_at': time.time(), 'status': status,
             'duration_ms': max(0, int((time.monotonic() - started) * 1000)) if started is not None else None,
             **usage(None)}
    _sink.submit(principal, event, observed=True)


_office = OrderedDict()


def office_started(actor, job, started):
    if not _sink or not owner(actor):
        return
    key = (actor.user_no, actor.auth_session_id, job)
    now = time.monotonic()
    for old, when in list(_office.items()):
        if now - when > 3600:
            _office.pop(old, None)
    if key not in _office:
        if len(_office) >= 4096:
            _office.popitem(last=False)
        _office[key] = started


def office_observed(actor, job, state):
    if state not in TERMINAL:
        return
    started = _office.pop((actor.user_no, actor.auth_session_id, job), None)
    if started is not None and time.monotonic() - started > 3600:
        started = None
    _event(actor, 'office', job, state, started)


def task_finished(actor, job, saved_status, started, *, remote_unknown=False):
    state = {'completed': 'succeeded', 'failed': 'failed', 'cancelled': 'cancelled', 'interrupted': 'unknown'}.get(saved_status)
    if state:
        _event(actor, 'task', job, 'unknown' if remote_unknown else state, started)
