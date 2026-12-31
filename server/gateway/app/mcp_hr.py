"""MCP read tools over the viewer’s existing, immutable, prefiltered HR report.

Only the gateway may supply user. Never read the publisher's upload, access
directory or employee detail for aggregation. Never evaluate dashboard code.
"""
from functools import lru_cache
import json
import os
import re
from threading import Lock

from fastapi import HTTPException

from . import ai_hr, iam_oauth


def _tool(name, description, properties):
    return dict(name=name, description=description,
                inputSchema=dict(type="object", properties=properties, additionalProperties=False),
                annotations=dict(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))


_MONTH = r"20[0-9]{2}-(?:0[1-9]|1[012])"
_MONTH_SCHEMA = dict(type="string", pattern=f"^{_MONTH}$")
TOOLS = [
    _tool("hr_open", "打开本人获授权的人力 BI 看板。返回浏览器入口，打开时仍需本人登录。", {}),
    _tool("hr_summary", "本人可见范围的人力月报。返回期初及期末在职、入职、离职、净增长和离职率。"
          "省略月份时使用最新一期。", {
              "month": {**_MONTH_SCHEMA, "description": "统计月份，格式 YYYY-MM"},
          }),
    _tool("hr_trend", "查询本人可见范围内的人力月度趋势。起止月份均包含在内，省略时默认最近 12 个月。", {
        "start": {**_MONTH_SCHEMA, "description": "起始月份，格式 YYYY-MM"},
        "end": {**_MONTH_SCHEMA, "description": "截止月份，格式 YYYY-MM"},
    }),
]
for _item in TOOLS:
    _item["inputSchema"]["properties"]["view_id"] = dict(
        type="string", pattern="^" + ai_hr.VIEW_ID.pattern + "$",
        description="多个已授权范围时，先调用 hr_open 获取可选范围，再传对应 view_id。每次只统计一个范围。")
_SCHEMAS = {t["name"]: t["inputSchema"]["properties"] for t in TOOLS}
_SCOPE = b'<script type="application/json" id="maimi-hr-scope">'
_UNAVAILABLE = "人力看板暂时不可用，请稍后重试。"
# Concurrent cold starts would otherwise inflate many copies of the same report.
_REPORT_LOCK = Lock()


def _scope(user):
    if (os.getenv("MAIMI_DEPLOYMENT_MODE") != "production-ha"
            or os.getenv("AUTH_MODE", "iam_direct").lower() != "iam_direct"
            or os.getenv("IAM_IDENTITY_MODE") != "sso_tokenkey"
            or not isinstance(user, str) or not ai_hr.EMPLOYEE.fullmatch(user)):
        raise HTTPException(403, "请使用公司账号。")
    try:
        pin = ai_hr._grants().get(user)
    except Exception:
        raise HTTPException(503, _UNAVAILABLE) from None
    if not pin:
        raise HTTPException(403, "当前账号暂无人力看板查看权限。")
    return pin


def check_access(user: str) -> None:
    _scope(user)


def _month(label):
    match = re.fullmatch(r"(20[0-9]{2})年([1-9]|1[012])月份", label)
    if not match:
        raise ValueError
    year, number = map(int, match.groups())
    return f"{year:04d}-{number:02d}", year * 12 + number


@lru_cache(maxsize=40)
def _aggregate(pin):
    # Only aggregate month totals are cached, keyed by the published digest.
    # The application directory and content digest checks are shared with the viewer.
    report = ai_hr._report(pin, False)
    if report.count(_SCOPE) != 1:
        raise ValueError
    start = report.index(_SCOPE) + len(_SCOPE)
    scoped = json.loads(report[start:report.index(b"</script>", start)], object_pairs_hook=ai_hr._unique)
    data, lock = scoped["data"], scoped["lock"]
    dims = data["dims"]
    if lock is not None and (not lock["l1"] or lock["l1"] != dims["l1"] or data.get("history2025")):
        raise ValueError
    child = lock is not None and "l2" in lock
    if child and (any(not isinstance(lock[k], list) or len(lock[k]) != 1
                      or not isinstance(lock[k][0], str) or not lock[k][0]
                      for k in ("l1", "l2"))
                  or lock["l2"] != dims["l2"]
                  or lock["name"] != lock["l1"][0] + " / " + lock["l2"][0]):
        raise ValueError
    months = dims["month"]
    if (not 1 <= len(months) <= 60 or data["meta"]["latestMonth"] != months[-1]
            or data["meta"]["baselineMonth"] != months[0]):
        raise ValueError
    labels, indices = zip(*(_month(label) for label in months))
    if any(b != a + 1 for a, b in zip(indices, indices[1:])):
        raise ValueError
    # Column indices from the publisher's packed roster. Ignore dimensions,
    # movement reasons and employee or organizational breakdowns.
    counts = [[0, 0, 0] for _ in labels]
    statuses, hires = dims["status"], dims["hire"]
    for row in data["rows"]:
        if child and row[1:3] != [0, 0]:
            raise ValueError
        i, status, hire, size = row[0], row[8], row[16], row[17]
        if (not all(type(n) is int for n in (i, status, hire, size))
                or min(i, status, hire) < 0 or not 0 < size <= 10_000_000):
            raise ValueError
        if statuses[status] == "在职":
            counts[i][0] += size
        elif statuses[status] == "离职":
            counts[i][2] += size
        if hires[hire] == "新入职":
            counts[i][1] += size
    if counts[-1][0] != data["validation"]["latestActive"]:
        raise ValueError
    return labels, tuple(tuple(row) for row in counts)


def _output(labels, counts, i):
    end, hires, leaves = counts[i]
    opening = counts[i - 1][0] if i else None
    return dict(month=labels[i], opening=opening, active=end, hires=hires, departures=leaves,
                net=end - opening if i else None,
                turnover_pct=round(200 * leaves / (opening + end), 1) if i and opening + end else
                (0.0 if i else None))


def call(user: str, name: str, args: dict) -> dict:
    grant = pin = _scope(user)
    if (not isinstance(name, str) or name not in _SCHEMAS or not isinstance(args, dict)
            or not args.keys() <= _SCHEMAS[name].keys()
            or any(not isinstance(v, str) or not re.fullmatch(
                ai_hr.VIEW_ID if k == "view_id" else _MONTH, v) for k, v in args.items())):
        raise HTTPException(400, "请检查工具和月份，月份格式为 YYYY-MM。")
    try:
        origin = iam_oauth._url(os.environ["IAM_PUBLIC_ORIGIN"], dev=False, origin_only=True)
        result = dict(url=origin + ai_hr.REPORT_PATH, scope="本人当前获授权的查看范围")
        args = dict(args)
        selected = args.pop("view_id", None)
        if isinstance(grant, tuple) or selected:
            views = ai_hr.viewer_choices(user, grant)
            if not selected:
                result["views"] = [dict(view_id=k, label=v[0]) for k, v in views.items()]
                result["scope"] = "请选择一个已授权范围并传入 view_id，避免上下级部门重复统计。"
                return result
            if selected not in views:
                raise HTTPException(403, "当前账号未获该查看范围。")
            result["scope"], pin = views[selected]
            result["url"] += "?view=" + selected
        if name == "hr_open":
            return result
        with _REPORT_LOCK:
            labels, counts = _aggregate(pin)
        if _scope(user) != grant:
            raise HTTPException(409, "查看范围或报表已经更新，请重新查询。")
        if any(value not in labels for value in args.values()):
            raise HTTPException(400, f"请在 {labels[0]} 至 {labels[-1]} 之间选择月份。")
        end = labels.index(args.get("month", args.get("end", labels[-1])))
        first = labels.index(args["start"]) if "start" in args else max(0, end - 11)
        if first > end:
            raise HTTPException(400, "起始月份不能晚于截止月份。")
        if name == "hr_summary":
            first = end
        result.update(first_month=labels[0], latest_month=labels[-1],
                      metrics="opening 期初在职，active 期末在职，hires 入职，departures 离职，"
                              "net 净增长，turnover_pct 离职率（%，离职人数 × 200 ÷ 期初期末在职人数之和）。"
                              "首月缺少上期数据的指标为空。",
                      months=[_output(labels, counts, i) for i in range(first, end + 1)])
        return result
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, _UNAVAILABLE) from None
