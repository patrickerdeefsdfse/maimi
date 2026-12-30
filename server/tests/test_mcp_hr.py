"""Synthetic viewer snapshots only. No employee or publisher data."""
from contextlib import ExitStack
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException

from app import ai_hr, hr_permissions, mcp_hr as tools


VIEWER, OTHER, MANAGER = ("M90000001", "M90000002", "M91000001")
ORIGIN = "https://unit.invalid"


def write(path, data):
    if path.exists():
        path.chmod(0o600)
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
    if os.name == "posix":
        path.chmod(0o400)


def document(amount, n=3, *, group=False):
    months = [f"{2025 + i // 12}年{i % 12 + 1}月份" for i in range(n)]
    rows = []
    for i in range(n):
        # Ongoing, new hire, and new hire who also departed this month.
        for count, status, hire in ((amount + i, 0, 0), (1, 0, 1), (1, 1, 1)):
            r = [0] * 22
            r[0], r[8], r[16], r[17] = i, status, hire, count
            rows.append(r)
    scope = dict(name="SYNTHETIC_PRIVATE", l1=["synthetic-l1"])
    data = dict(meta=dict(latestMonth=months[-1], baselineMonth=months[0]),
                dims=dict(month=months, l1=scope["l1"], status=["在职", "离职"], hire=["其他", "新入职"]),
                rows=rows, movements=["PRIVATE_MOVEMENT"], validation=dict(latestActive=amount + n))
    packet = json.dumps(dict(data=data, lock=None if group else scope), ensure_ascii=False).encode()
    return (b'<html><script>throw Error("never execute")</script>'
            b'<script type="application/json" id="maimi-hr-scope">' + packet + b'</script></html>')


class HRTools(TestCase):
    def setUp(self):
        ctx = ExitStack()
        self.addCleanup(ctx.close)
        tools._aggregate.cache_clear()
        self.addCleanup(tools._aggregate.cache_clear)
        base = Path(ctx.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.root = base / "report"
        self.acl = base / "acl"
        self.root.mkdir(mode=0o700)
        self.acl.mkdir(mode=0o700)
        ctx.enter_context(patch.object(ai_hr, "ROOT", self.root))
        ctx.enter_context(patch.object(hr_permissions, "ROOT", self.acl))
        ctx.enter_context(patch.dict(os.environ, AUTH_MODE="iam_direct", IAM_IDENTITY_MODE="sso_tokenkey",
                                     MAIMI_DEPLOYMENT_MODE="production-ha", IAM_PUBLIC_ORIGIN=ORIGIN))
        self.scopes = {key: sha256(key.encode()).hexdigest() for key in hr_permissions.SCOPES}
        self.publish("s01", document(11))
        self.publish("s02", document(1000, group=True))
        self.grant({VIEWER: "s01", OTHER: "s02"})

    def publish(self, scope, doc):
        compressed = gzip.compress(doc)
        key = sha256(compressed).hexdigest()
        self.scopes[scope] = key
        write(self.root / (key + ".html.gz"), compressed)
        write(self.root / "active.json", dict(version=2, scopes=self.scopes))
        return key

    def grant(self, grants):
        write(self.acl / "access.json", dict(serial=1, grants=grants))

    def deny(self, code, user=VIEWER, name="hr_summary", **args):
        with self.assertRaises(HTTPException) as raised:
            tools.call(user, name, args)
        self.assertEqual(raised.exception.status_code, code)

    def test_schema_and_link(self):
        self.assertEqual({t["name"] for t in tools.TOOLS}, {"hr_open", "hr_summary", "hr_trend"})
        for item in tools.TOOLS:
            self.assertTrue(item["annotations"]["readOnlyHint"])
            self.assertFalse(item["inputSchema"]["additionalProperties"])
        self.assertIsNone(tools.check_access(VIEWER))
        with patch.object(ai_hr, "_report", side_effect=AssertionError):
            self.assertEqual(tools.call(VIEWER, "hr_open", {})["url"], ORIGIN + "/maimi/ai/hr/")

    def test_monthly_totals_are_viewer_scoped(self):
        result = tools.call(VIEWER, "hr_summary", {})
        self.assertEqual(result["months"], [dict(month="2025-03", opening=13, active=14,
                                                hires=2, departures=1, net=1, turnover_pct=7.4)])
        self.assertEqual(tools.call(OTHER, "hr_summary", {})["months"][0]["active"], 1003)
        for field in (VIEWER, OTHER, "PRIVATE", "rows", "lock", "s01", self.scopes["s01"]):
            self.assertNotIn(field, json.dumps(result))

    def test_interval_and_latest_twelve(self):
        self.publish("s01", document(9, 14))
        default = tools.call(VIEWER, "hr_trend", {})["months"]
        self.assertEqual((len(default), default[0]["month"], default[-1]["month"]), (12, "2025-03", "2026-02"))
        trend = tools.call(VIEWER, "hr_trend", {"start": "2025-12", "end": "2026-01"})["months"]
        self.assertEqual([r["month"] for r in trend], ["2025-12", "2026-01"])
        self.assertEqual(trend[1]["opening"], trend[0]["active"])
        basis = tools.call(VIEWER, "hr_summary", {"month": "2025-01"})["months"][0]
        self.assertIsNone(basis["net"])
        self.assertIsNone(basis["turnover_pct"])

    def test_no_scope_or_account_selector(self):
        for params in (dict(month="2024-01"), dict(month="2026-13"), dict(month=0),
                       dict(scope="s02"), dict(employee=OTHER), dict(pin=self.scopes["s02"])):
            self.deny(400, **params)
        self.deny(400, name="hr_trend", start="2025-03", end="2025-02")
        self.deny(400, name="hr_users")

    def test_permissions_manager_does_not_inherit_view(self):
        for name in ("hr_open", "hr_summary", "hr_trend"):
            self.deny(403, user=MANAGER, name=name)
        with patch.dict(os.environ, IAM_IDENTITY_MODE="directory"):
            self.deny(403)

    def test_changing_scope_revoking_access_and_refreshing_data(self):
        tools.call(VIEWER, "hr_summary", {})
        self.grant({VIEWER: "s02"})
        self.assertEqual(tools.call(VIEWER, "hr_summary", {})["months"][0]["active"], 1003)
        self.publish("s02", document(7))
        self.assertEqual(tools.call(VIEWER, "hr_summary", {})["months"][0]["active"], 10)
        self.grant({})
        self.deny(403)

    def test_scope_changes_while_generating_totals(self):
        with patch.object(ai_hr, "_grants", side_effect=[{VIEWER: self.scopes[k]} for k in ("s01", "s02")]):
            self.deny(409)

    def test_pre_filtered_child_keeps_empty_months_and_rejects_mismatched_data(self):
        title = "synthetic-l1 / unit"
        child = "d" + sha256(title.encode()).hexdigest()[:16]
        write(self.acl/"departments.json", {child:title})
        self.grant({VIEWER:child})
        raw = document(11)
        start = raw.index(tools._SCOPE) + len(tools._SCOPE)
        stop = raw.index(b"</script>", start)
        packet = json.loads(raw[start:stop])
        packet["lock"].update(name=title, l2=["unit"])
        data = packet["data"]
        data["dims"]["l2"] = ["unit"]
        data["rows"] = [r for r in data["rows"] if r[0] == 1]
        data["validation"]["latestActive"] = 0
        def post():
            self.publish(child, raw[:start] + json.dumps(packet).encode() + raw[stop:])
        post()
        result = tools.call(VIEWER, "hr_trend", {})
        self.assertEqual([r["active"] for r in result["months"]], [0,13,0])
        self.assertNotIn(title, str(result))
        data["dims"]["l2"] = ["other"]
        post()
        self.deny(503)
        data["dims"]["l2"] = ["unit"]
        data["rows"][0][2] = 1
        post()
        self.deny(503)

    def test_ambiguous_or_inconsistent_report_fails_closed(self):
        doc = document(11)
        for payload in [doc + doc, doc.replace(b'"latestActive": 14', b'"latestActive": 3'),
                        doc.replace(b'maimi-hr-scope', b'unexpected')]:
            self.publish("s01", payload)
            self.deny(503)
        key = self.publish("s01", doc)
        write(self.root / (key + ".html.gz"), b"truncated")
        self.deny(503)
