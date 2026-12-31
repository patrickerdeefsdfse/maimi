"""Server-side projection of the five embedded performance dashboard datasets."""
from __future__ import annotations

import base64
from collections import Counter, defaultdict
from collections.abc import Callable
from copy import deepcopy
import json
import re
import zlib


_KEYS = ("INLINE_DATA", "PROC_DATA", "HIST_ALL_B64", "AI_C_D_VERDICTS", "HRBP_SCOPES")
_HISTORY = ("ei", "nm", "p", "pos", "pr", "g", "sp", "c", "s")
_PROCESS = ("paths", "ps", "sts", "gs", "sups", "pos", "cmts")
_FLOW_FIELDS = (
    "id title docNo flowType flowLabel period topDept subDept thirdDept deptPath "
    "matrixRowKey matrixRowLabel stageKey stage currentNode handlers createTime "
    "overtimeDays isOvertime employeeId employeeName applicant hrbps hrbpNames "
    "docStatus eipFdId eipUrl"
).split()
_PACKED_LIMIT = 16 * 1024 * 1024
_HISTORY_LIMIT = 32 * 1024 * 1024
_HISTORY_ROW = re.compile(r"[0-9]{1,7}(?:,(?:[0-9]{1,7}|-1)){8}")


def _strings(values: list) -> bool:
    return (isinstance(values, list) and len(values) <= 250_000
            and all(isinstance(s, str) and len(s) <= 65_536 for s in values))


def _check(condition: bool) -> None:
    if not condition:
        raise ValueError("invalid performance data")


def _parts(path: str) -> tuple[str, ...]:
    return tuple(s for part in path.split("-") if (s := part.strip()) and s != "MEGMEET")


def _pick(obj: dict, keys) -> dict:
    return {key: deepcopy(obj[key]) for key in keys if key in obj}


def _entry(values: list, index: int) -> str:
    # Never let Python negative indexing turn a missing value into an employee's data.
    if type(index) is not int or not 0 <= index < len(values) or not isinstance(values[index], str):
        raise ValueError("invalid performance dictionary reference")
    return values[index]


def _history(encoded: str, visible: Callable | None) -> str:
    _check(isinstance(encoded, str) and 0 < len(encoded) <= 4 * ((_PACKED_LIMIT + 2) // 3))
    packed = base64.b64decode(encoded, validate=True)
    _check(len(packed) <= _PACKED_LIMIT)
    stream = zlib.decompressobj()
    try:
        doc = stream.decompress(packed, _HISTORY_LIMIT + 1)
    except zlib.error:
        raise ValueError("invalid performance history") from None
    del packed
    if not stream.eof or stream.unused_data or len(doc) > _HISTORY_LIMIT:
        raise ValueError("invalid or oversized performance history")
    history = json.loads(doc.decode("utf-8"))
    del doc
    _check(isinstance(history, dict) and set(history) == {"d", "r"})
    source = history["d"]
    _check(isinstance(source, dict) and set(source) == set(_HISTORY))
    _check(all(_strings(column) for column in source.values()))
    _check(isinstance(history["r"], str) and history["r"].count(";") < 250_000)
    columns = [source[key] for key in _HISTORY]
    indices = [{} for _ in _HISTORY]
    remapped = {key: [] for key in _HISTORY}
    rows = []
    # The browser expands one CSV row per historical review. Do not join via
    # current employee IDs: the same employee can have moved several times.
    for raw in history["r"].split(";") if history["r"] else ():
        if not _HISTORY_ROW.fullmatch(raw):
            raise ValueError("invalid historical review shape")
        numbers = list(map(int, raw.split(",")))
        for n, old in enumerate(numbers):
            if (old < 0 and n not in (3, 6, 7, 8)) or old >= len(columns[n]):
                raise ValueError("invalid historical review index")
        if visible is None or not visible(columns[2][numbers[2]]):
            continue
        row = []
        for n, old in enumerate(numbers):
            if old == -1:
                row.append("-1")
                continue
            if old not in indices[n]:
                column = remapped[_HISTORY[n]]
                indices[n][old] = str(len(column))
                column.append(columns[n][old])
            row.append(indices[n][old])
        rows.append(",".join(row))
    if visible is None:
        return encoded
    del history, source, columns, indices
    packed = json.dumps({"d": remapped, "r": ";".join(rows)}, ensure_ascii=False, separators=(",", ":"))
    return base64.b64encode(zlib.compress(packed.encode(), level=3)).decode("ascii")


def _process(source: dict, verdicts: dict, visible: Callable | None) -> tuple[dict, dict]:
    _check(isinstance(source, dict) and all(_strings(source.get(k)) for k in (*_PROCESS, "tops")))
    _check(isinstance(source.get("r"), list) and len(source["r"]) <= 250_000)
    _check(isinstance(verdicts, dict) and all(
        isinstance(v, dict) and all(isinstance(x, (bool, str)) for x in v.values())
        for v in verdicts.values()
    ))
    rows = []
    used = {key: set() for key in _PROCESS}
    include, exclude = set(), set()
    for row in source["r"]:
        if not isinstance(row, list) or len(row) != 10 or not _strings(row[:3]):
            raise ValueError("invalid process review shape")
        for col, name in enumerate(_PROCESS, 3):
            if type(row[col]) is int and row[col] == -1 and name in ("gs", "cmts", "pos", "sups"):
                continue
            _entry(source[name], row[col])
        if visible is None:
            continue
        path = source["paths"][row[3]]
        period = source["ps"][row[4]]
        key = row[0] + "|" + period
        if not visible(path, row[2]):
            exclude.add(key)
            continue
        for col, name in enumerate(_PROCESS, 3):
            if row[col] != -1:
                used[name].add(row[col])
        if row[6] >= 0 and _entry(source["gs"], row[6]) in ("C", "D"):
            include.add(key)
        rows.append(list(row))

    # Keep the order of period/grade selectors and remap all seven indexed fields.
    tops = {r[2] for r in rows}
    result = {"r": rows, "tops": [top for top in source["tops"] if top in tops]}
    for col, name in enumerate(_PROCESS, 3):
        mapping = {old: new for new, old in enumerate(sorted(used[name]))}
        result[name] = [_entry(source[name], old) for old in mapping]
        for row in rows:
            if row[col] != -1:
                row[col] = mapping[row[col]]
    # Verdict keys lack a department. Fail closed for shared employee-period keys.
    permitted = include - exclude
    filtered = {
        key: _pick(value, ("mismatch", "level", "sub", "reason", "suggest"))
        for key, value in verdicts.items() if key in permitted
    }
    return result, filtered


def _check_inline(source: dict, people: dict) -> None:
    _check(isinstance(source, dict) and isinstance(people, dict))
    for key in ("flows", "matrixRows", "hrbps"):
        _check(isinstance(source.get(key), list) and len(source[key]) <= 250_000)
    for key in ("topOrder", "splitTopDepts", "periods", "stageOrder", "yearStages"):
        _check(_strings(source.get(key, [])))
    for key in ("updateTime", "snapshotDate", "source"):
        _check(isinstance(source.get(key, ""), str))
    labels = source.get("stageLabels", {})
    _check(isinstance(labels, dict) and all(isinstance(s, str) for s in labels.values()))
    for obj in (*source["hrbps"], *people.values()):
        _check(isinstance(obj, dict) and isinstance(obj.get("name"), str) and _strings(obj.get("scopes", [])))
    _check(all(isinstance(obj.get("id"), str) for obj in source["hrbps"]))
    for row in source["matrixRows"]:
        _check(isinstance(row, dict) and isinstance(row.get("key"), str))
        _check(all(isinstance(v, (str, bool, int)) for v in row.values()))
    for flow in source["flows"]:
        _check(isinstance(flow, dict))
        _check(all(isinstance(flow.get(k), str) for k in ("topDept", "subDept", "deptPath", "matrixRowKey")))
        _check(all(_strings(v) if k in ("handlers", "hrbps", "hrbpNames")
                   else isinstance(v, (str, bool, int)) for k, v in flow.items()))


def _inline(source: dict, visible: Callable, tops: set[str]) -> tuple[dict, dict]:
    result = _pick(source, ("updateTime", "snapshotDate", "periods", "stageOrder", "yearStages"))
    stages = set(result.get("stageOrder", ())) | set(result.get("yearStages", ()))
    result["stageLabels"] = {k: v for k, v in source.get("stageLabels", {}).items() if k in stages}
    result["source"] = ""
    flows = []
    matrix = Counter()
    counts = Counter()
    scopes = defaultdict(set)
    for flow in source["flows"]:
        path = flow["deptPath"]
        if not visible(path, flow["topDept"], flow["subDept"]):
            continue
        flows.append(_pick(flow, _FLOW_FIELDS))
        matrix[flow["matrixRowKey"], flow["topDept"], ""] += 1
        if flow["subDept"]:
            matrix[flow["matrixRowKey"], flow["topDept"], flow["subDept"]] += 1
        for employee in set(flow.get("hrbps", ())):
            counts[employee] += 1
            scopes[employee].add("-".join(_parts(path)))
    result["flows"] = flows
    result["matrixRows"] = []
    for row in source["matrixRows"]:
        count = matrix[row["key"], row.get("topDept"), row.get("subDept", "")]
        if count:
            fields = _pick(row, ("key", "label", "topDept", "subDept", "expanded"))
            result["matrixRows"].append({**fields, "total": count})
    for key in ("topOrder", "splitTopDepts"):
        result[key] = [name for name in source.get(key, ()) if name in tops]

    # Scope labels are also embedded in filter menus. Never serialize the full
    # directory, original role or unrestricted HRBP assignment on a scoped page.
    people, local_scopes = [], {}
    for person in source.get("hrbps", ()):
        employee = person["id"]
        if employee not in counts:
            continue
        fields = {"name": person["name"], "scopes": sorted(scopes[employee])}
        local_scopes[employee] = fields
        people.append({"id": employee, "count": counts[employee], **fields})
    result["hrbps"] = people
    return result, local_scopes


def project(data: dict, allow: Callable[[str, str, str], bool], admin: bool = False) -> dict:
    """Return isolated data for one viewer, given a trusted department predicate.

    The predicate sees the first two levels without the MEGMEET prefix and
    the original path. Decisions are cached only within this projection.
    """
    _check(isinstance(data, dict) and all(key in data for key in _KEYS))
    _check_inline(data["INLINE_DATA"], data["HRBP_SCOPES"])

    decisions: dict[str, tuple[str, str, bool]] = {}
    tops = set()

    def visible(path, top=None, sub=None):
        if not path:
            return False
        if path not in decisions:
            parts = _parts(path)
            first, second = (parts + ("", ""))[:2]
            granted = bool(first) and bool(allow(first, second, path))
            decisions[path] = first, second, granted
        first, second, granted = decisions[path]
        if not granted or (top is not None and top != first) or (sub is not None and sub != second):
            return False
        tops.add(first)
        return True

    predicate = None if admin is True else visible
    history = _history(data["HIST_ALL_B64"], predicate)
    process, verdicts = _process(data["PROC_DATA"], data["AI_C_D_VERDICTS"], predicate)
    if admin is True:
        result = {key: deepcopy(data[key]) for key in _KEYS}
    else:
        inline, scopes = _inline(data["INLINE_DATA"], visible, tops)
        result = dict(zip(_KEYS, (inline, process, history, verdicts, scopes)))
    # No approved EIP destination is available. Keep links inert even for admins.
    for flow in result["INLINE_DATA"]["flows"]:
        flow["eipUrl"] = flow["eipFdId"] = ""
    return result
