"""Bounded anonymous browser timing counters; no per-request records or labels."""
import re
from threading import Lock
from time import monotonic

_BOUNDS = (250, 500, 1000, 2000, 4000, 8000, 16000, 32000, 64000, 120000, 300000, 600000)
_names = {'iam': 'maimi_browser_iam_landing_to_editable_milliseconds',
          'workspace': 'maimi_browser_workspace_entry_to_editable_milliseconds',
          'chat': 'maimi_browser_chat_response_to_editable_milliseconds',
          'reload': 'maimi_browser_reload_response_to_editable_milliseconds',
          'resume': 'maimi_browser_resume_to_editable_milliseconds',
          'reply': 'maimi_browser_prompt_to_visible_reply_milliseconds'}
_headers = {'iam': 'x-maimi-editor-ms', 'workspace': 'x-maimi-workspace-editor-ms',
            'chat': 'x-maimi-chat-editor-ms', 'reload': 'x-maimi-reload-editor-ms',
            'resume': 'x-maimi-resume-editor-ms', 'reply': 'x-maimi-visible-reply-ms'}
_counts = {source: [0] * len(_BOUNDS) for source in _names}
_sums = dict.fromkeys(_names, 0)
_lock = Lock()
# Shared across all users in a process. No identity or client address is needed.
_capacity = 240
_tokens = float(_capacity)
_last = monotonic()


def observe_presence(headers):
    """Accept a single measurement from an authenticated foreground heartbeat."""
    samples = [(source, value) for source, name in _headers.items() for value in headers.getlist(name)]
    if len(samples) == 1:
        source, value = samples[0]
        observe(value, source=source)


def observe(value, *, source='iam'):
    global _tokens, _last
    if source not in _names or not isinstance(value, str) or not re.fullmatch(r'0|[1-9][0-9]{0,5}', value):
        return
    duration = int(value)
    if duration > _BOUNDS[-1]:
        return
    with _lock:
        now = monotonic()
        _tokens = min(_capacity, _tokens + max(0, now - _last) * 4)
        _last = now
        if _tokens < 1:
            return
        _tokens -= 1
        _sums[source] += duration
        for index, upper in enumerate(_BOUNDS):
            if duration <= upper:
                _counts[source][index] += 1


def lines():
    with _lock:
        snapshots = [(name, tuple(_counts[key]), _sums[key]) for key, name in _names.items()]
    result = []
    for name, buckets, total in snapshots:
        result.append('# TYPE ' + name + ' histogram')
        result.extend(f'{name}_bucket{{le="{bound}"}} {count}' for bound, count in zip(_BOUNDS, buckets))
        result.extend((f'{name}_bucket{{le="+Inf"}} {buckets[-1]}', f'{name}_count {buckets[-1]}', f'{name}_sum {total}'))
    return result
