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
# Route and phases come from a finite catalogue. Report only aggregate durations.
_names.update({f'{route}_{phase}': f'maimi_browser_portal_{route}_to_{phase}_milliseconds'
               for route in ('cold', 'resume', 'iam') for phase in ('draft', 'open', 'ready')})
_counts = {source: [0] * len(_BOUNDS) for source in _names}
_sums = dict.fromkeys(_names, 0)
_lock = Lock()
# Shared across all users in a process. No identity or client address is needed.
_capacity = 240
_tokens = float(_capacity)
_last = monotonic()


def observe_presence(headers):
    """Accept one editor/reply sample and its optional bounded portal phases."""
    samples = [(source, value) for source, name in _headers.items() for value in headers.getlist(name)]
    if len(samples) != 1:
        return
    source, value = samples[0]
    journeys = headers.getlist('x-maimi-entry-phases')
    if len(journeys) == 1 and source in ('workspace', 'iam'):
        phases = _parse_entry(journeys[0], source)
        if phases:
            observe(value, source=source, phases=phases)
            return
    observe(value, source=source)


def _parse_entry(value, source):
    if not isinstance(value, str) or len(value) > 40:
        return
    number = r'(?:0|[1-9][0-9]{0,5})'
    match = re.fullmatch(rf'v1,(cold|resume|iam),({number}|-),({number}),({number}|-)', value)
    if not match:
        return
    route, draft, opened, ready = match.groups()
    if (route == 'iam') != (source == 'iam'):
        return
    phases = [('draft', draft), ('open', opened), ('ready', ready)]
    times = [int(ms) for _, ms in phases if ms != '-']
    if times != sorted(times) or times[-1] > _BOUNDS[-1]:
        return
    return tuple((f'{route}_{phase}', int(ms)) for phase, ms in phases if ms != '-')


def observe(value, *, source='iam', phases=()):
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
        # One foreground heartbeat consumes one credit. Keep phases together.
        for key, ms in ((source, duration), *phases):
            _sums[key] += ms
            for index, upper in enumerate(_BOUNDS):
                if ms <= upper:
                    _counts[key][index] += 1


def lines():
    with _lock:
        snapshots = [(name, tuple(_counts[key]), _sums[key]) for key, name in _names.items()]
    result = []
    for name, buckets, total in snapshots:
        result.append('# TYPE ' + name + ' histogram')
        result.extend(f'{name}_bucket{{le="{bound}"}} {count}' for bound, count in zip(_BOUNDS, buckets))
        result.extend((f'{name}_bucket{{le="+Inf"}} {buckets[-1]}', f'{name}_count {buckets[-1]}', f'{name}_sum {total}'))
    return result
