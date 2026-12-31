"""Only synthetic performance records. No source exports or employee directories."""
import base64
import copy
import json
from unittest import TestCase, mock
import zlib

from app import performance_scope as scope


def pack(doc):
    return base64.b64encode(zlib.compress(json.dumps(doc).encode())).decode()


def unpack(data):
    return json.loads(zlib.decompress(base64.b64decode(data["HIST_ALL_B64"])))


def sample():
    paths = ["MEGMEET-Team-Hidden", "MEGMEET-Team-East-Lab"]
    history = {
        "d": {
            "ei": ["HiddenPerson", "Moved"], "nm": ["HiddenName", "Example"],
            "p": paths, "pos": ["HiddenRole", "Test"], "pr": ["HiddenDate", "P"],
            "g": ["HiddenMark", "C"], "sp": ["HiddenManager", "Lead"],
            "c": ["HiddenRemark", "Open remark"], "s": ["HiddenAdvice", "Open advice"],
        },
        "r": "0,0,0,0,0,0,0,0,0;1,1,0,0,0,0,0,0,0;1,1,1,1,1,1,1,1,1;1,1,1,-1,1,1,-1,-1,-1",
    }
    process = {
        "paths": paths, "ps": ["HiddenDate", "P"], "gs": ["D", "C"],
        "tops": ["Team", "HiddenTop"], "sts": ["HiddenState", "Ready"],
        "pos": ["HiddenRole", "Test"], "sups": ["HiddenManager", "Lead"],
        "cmts": ["HiddenRemark", "Open remark"],
        "r": [
            ["Moved", "Example", "Team", 0, 0, 0, 0, 0, 0, 0],
            ["Moved", "Example", "Team", 1, 1, 1, 1, 1, 1, 1],
            ["Other", "Example", "Team", 1, 1, 1, -1, -1, -1, -1],
        ],
    }
    people = [
        {"id": "bp", "name": "Contact", "count": 2, "scopes": ["East", "Hidden"]},
        {"id": "HiddenID", "name": "HiddenName", "count": 1, "scopes": ["Hidden"]},
    ]
    inline = {
        "topOrder": ["Team", "HiddenTop"], "splitTopDepts": ["Team", "HiddenTop"],
        "source": "HiddenOriginal", "hrbps": people, "periods": ["P"],
        "matrixRows": [
            {"key": "K", "topDept": "Team", "subDept": "", "label": "Team", "total": 2},
            {"key": "H", "topDept": "Team", "subDept": "Hidden", "label": "Hidden", "total": 1},
        ],
        "flows": [
            {"topDept": "Team", "subDept": "Hidden", "deptPath": paths[0],
             "employeeId": "Moved", "matrixRowKey": "K", "hrbps": ["bp", "HiddenID"]},
            {"topDept": "Team", "subDept": "East", "deptPath": paths[1], "employeeId": "Moved",
             "matrixRowKey": "K", "hrbps": ["bp"], "hrbpNames": ["Contact"], "handlers": ["Agent"],
             "eipUrl": "", "eipFdId": ""},
        ],
    }
    return {
        "INLINE_DATA": inline, "PROC_DATA": process, "HIST_ALL_B64": pack(history),
        "AI_C_D_VERDICTS": {
            "Moved|HiddenDate": {"mismatch": True, "reason": "HiddenRemark"},
            "Moved|P": {"mismatch": True, "reason": "Open remark"},
            "Other|P": {"mismatch": False, "reason": "HiddenGuess"},
        },
        "HRBP_SCOPES": {p["id"]: {"name": p["name"], "role": "HiddenRole",
                                  "scopes": p["scopes"]} for p in people},
    }


def east(top, sub, path):
    return (top, sub, path) == ("Team", "East", "MEGMEET-Team-East-Lab")


class PerformanceScopeTests(TestCase):
    def test_transfer_rebuilds_every_dictionary_without_mutating_source(self):
        data = sample()
        original = copy.deepcopy(data)
        limited = scope.project(data, east)
        self.assertEqual(data, original)
        history = unpack(limited)
        self.assertEqual(history["r"], "0,0,0,0,0,0,0,0,0;0,0,0,-1,0,0,-1,-1,-1")
        self.assertEqual(history["d"]["c"], ["Open remark"])
        self.assertEqual(history["d"]["s"], ["Open advice"])
        self.assertEqual(limited["PROC_DATA"]["r"], [
            ["Moved", "Example", "Team", 0, 0, 0, 0, 0, 0, 0],
            ["Other", "Example", "Team", 0, 0, 0, -1, -1, -1, -1],
        ])
        self.assertEqual(limited["PROC_DATA"]["gs"], ["C"])
        self.assertEqual(list(limited["AI_C_D_VERDICTS"]), ["Moved|P"])
        inline = limited["INLINE_DATA"]
        self.assertEqual([row["total"] for row in inline["matrixRows"]], [1])
        self.assertEqual([person["count"] for person in inline["hrbps"]], [1])
        self.assertEqual(inline["flows"][0]["handlers"], ["Agent"])
        self.assertEqual(limited["HRBP_SCOPES"], {"bp": {"name": "Contact", "scopes": ["Team-East-Lab"]}})
        self.assertNotIn("Hidden", json.dumps({**limited, "HIST_ALL_B64": history}))
        limited["INLINE_DATA"]["flows"][0]["handlers"].clear()
        self.assertEqual(data, original)

    def test_shared_employee_period_verdict_is_not_attributable(self):
        data = sample()
        data["PROC_DATA"]["r"][0][4] = 1
        self.assertEqual(scope.project(data, east)["AI_C_D_VERDICTS"], {})

    def test_denied_and_independent_historical_scope(self):
        data = sample()
        result = scope.project(data, lambda *_: False, admin=1)
        self.assertEqual(result["INLINE_DATA"]["flows"], [])
        self.assertEqual(result["INLINE_DATA"]["matrixRows"], [])
        self.assertTrue(all(not v for v in result["PROC_DATA"].values()))
        self.assertEqual(unpack(result)["r"], "")
        self.assertTrue(all(not v for v in unpack(result)["d"].values()))
        self.assertFalse(result["HRBP_SCOPES"] or result["AI_C_D_VERDICTS"])
        data["INLINE_DATA"]["flows"].clear()
        data["PROC_DATA"]["r"].clear()
        self.assertEqual(unpack(scope.project(data, east))["d"]["ei"], ["Moved"])

    def test_admin_uses_no_employee_filter_and_never_activates_links(self):
        data = sample()
        for flow in data["INLINE_DATA"]["flows"]:
            flow.update(eipUrl="https://example.invalid/", eipFdId="untrusted")
        expected = copy.deepcopy(data)
        for flow in expected["INLINE_DATA"]["flows"]:
            flow.update(eipUrl="", eipFdId="")
        self.assertEqual(scope.project(data, None, admin=True), expected)
        self.assertEqual(scope.project(data, east)["INLINE_DATA"]["flows"][0]["eipUrl"], "")

    def test_invalid_history_or_indices_rejected_before_any_projection(self):
        data = sample()
        history = unpack(data)
        for bad in ("", "!", pack({"d": {}, "r": ""}),
                    pack({**history, "r": "0,0,0,0,0,0,0,0,-2"}),
                    pack({**history, "r": "0,0,0,0,0,0,0,99,0"})):
            for admin in (False, True):
                with self.assertRaises(ValueError):
                    scope.project({**data, "HIST_ALL_B64": bad}, east, admin)
        for limit in ("_PACKED_LIMIT", "_HISTORY_LIMIT"):
            with mock.patch.object(scope, limit, 16), self.assertRaises(ValueError):
                scope.project(data, None, admin=True)
        for invalid in (-2, 99, True, "1"):
            data["PROC_DATA"]["r"][0][9] = invalid
            for admin in (False, True):
                with self.assertRaises(ValueError):
                    scope.project(data, east, admin)

    def test_missing_or_disagreeing_department_is_not_an_authorization(self):
        data = sample()
        data["INLINE_DATA"]["flows"][1]["subDept"] = "Other"
        data["PROC_DATA"]["paths"][1] = ""
        projected = scope.project(data, east)
        self.assertEqual(projected["INLINE_DATA"]["flows"], [])
        self.assertEqual(projected["PROC_DATA"]["r"], [])
        self.assertEqual(projected["AI_C_D_VERDICTS"], {})
