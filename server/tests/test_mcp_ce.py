"""Isolated CE MCP regression tests. No real identities, requests, or data."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException

from app import ce_store as board, materials_identity as identity, materials_store as library, mcp_ce as ce


EMPLOYEE, MANAGER, ADMIN, OTHER = (f"M{n:08d}" for n in range(1, 5))


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    path.chmod(0o400)


def _entry(i, code):
    values = [""] * board.WIDTH
    values[1], values[10], values[29] = code, "原值" if i == 2 else "", "高风险" if i == 3 else ""
    return dict(id=i, revision=1, values=values, created="", due="", reminder="")


def _args(*items, **options):
    return dict(settingsRevision=1, rows=list(items), **options)


def _edit(i, **changes):
    return dict(rowId=i, revision=1, changes=changes)


class CeMcpTests(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root, self.access = folder / "board", folder / "access"
        self.root.mkdir(mode=0o700)
        self.access.mkdir(mode=0o700)
        self.enterContext(patch.dict(os.environ, AUTH_MODE="iam_direct", IAM_IDENTITY_MODE="sso_tokenkey"))
        self.enterContext(patch.object(identity, "ROSTER", self.access / "members.json"))
        self.enterContext(patch.object(board, "ROOT", self.root))
        self.enterContext(patch.object(board, "_index", None))
        lock = Lock()
        self.enterContext(patch.object(library, "locked", lambda: lock))
        _write(self.access / "ce.json", {"manager": MANAGER})
        _write(self.root / "admins.json", {"admins": [ADMIN, OTHER]})
        _write(self.root / "access.json", dict(version=1, revision=1, users={}))
        headers = ["列" + str(i) for i in range(board.WIDTH)]
        headers[1], headers[10], headers[29] = "物料编码", "状态", "风险等级"
        rows = [_entry(2, "001"), _entry(3, "002"), _entry(4, "002"), _entry(5, "")]
        _write(self.root / "board.json", dict(version=1, revision=1, settingsRevision=1, rows=rows,
                                             headers=headers, announcement="仅网页通知"))
        self.initial = board.load("board")

    def acl(self, **kwargs):
        board.save("access", dict(version=1, revision=2, users={EMPLOYEE: {**board.DEFAULT, **kwargs}}))

    def rejected(self, status, fn, *args):
        with self.assertRaises(HTTPException) as ctx:
            fn(*args)
        self.assertEqual(ctx.exception.status_code, status)
        return ctx.exception.detail

    def test_native_tools_have_no_commit_and_no_identity_argument(self):
        self.assertEqual({t["name"] for t in ce.TOOLS}, {"ce_columns", "ce_rows", "ce_preview"})
        for tool in ce.TOOLS:
            self.assertFalse(tool["inputSchema"]["additionalProperties"])
            self.assertNotIn("user", tool["inputSchema"]["properties"])
            self.assertEqual(tool["annotations"]["readOnlyHint"], tool["name"] != "ce_preview")
        self.rejected(404, ce.call, EMPLOYEE, "ce_commit", {})
        self.rejected(400, ce.call, EMPLOYEE, "ce_rows", {"user": MANAGER})
        self.assertIsNone(ce.check_access(EMPLOYEE))
        self.rejected(403, ce.check_access, "unknown")
        with patch.dict(os.environ, AUTH_MODE="unavailable"):
            self.rejected(403, ce.check_access, EMPLOYEE)

    def test_headers_worksheet_letters_and_role_boundaries(self):
        for user in (EMPLOYEE, ADMIN, MANAGER):
            data = ce.call(user, "ce_columns", {})
            self.assertEqual(data["settingsRevision"], 1)
            cols = data["columns"]
            self.assertEqual(len(cols), 144)
            self.assertTrue(all(col["editable"] == (user == MANAGER or i >= 10) for i, col in enumerate(cols)))
            self.assertEqual([cols[i]["column"] for i in (0, 9, 10, 25, 26, 29, 143)],
                             ["A", "J", "K", "Z", "AA", "AD", "EN"])
        self.acl(role="read")
        self.assertFalse(any(c["editable"] for c in ce.call(EMPLOYEE, "ce_columns", {})["columns"]))

    def test_find_exact_row_and_ambiguous_material(self):
        data = ce.call(EMPLOYEE, "ce_rows", dict(material="002", page=2, size=1, columns=["K", "AD"]))
        self.assertEqual((data["total"], data["rows"][0]["rowId"]), (2, 4))
        self.assertEqual(data["headers"], {"K": "状态", "AD": "风险等级"})
        self.assertEqual(set(data["rows"][0]["values"]), {"K", "AD"})
        self.assertEqual(ce.call(EMPLOYEE, "ce_rows", dict(material="2"))["total"], 0)
        self.assertEqual(ce.call(EMPLOYEE, "ce_rows", dict(query="00", filter="risk"))["total"], 1)
        self.assertEqual(ce.call(EMPLOYEE, "ce_rows", dict(rowId=5))["rows"][0]["material"], "")
        self.assertNotIn("仅网页通知", json.dumps(data, ensure_ascii=False))
        for bad in (dict(rowId=True), dict(size=26), dict(page=0), dict(material="  "), dict(columns=["A", "A"]),
                    dict(query="\x00"), dict(columns=[{}]), dict(columns=["EO"]), dict(filter="nothing")):
            self.rejected(400, ce.call, EMPLOYEE, "ce_rows", bad)

    def test_cannot_guess_duplicate_or_mismatched_code(self):
        for item, status in [
                (dict(material="002", revision=1, changes={"K": "新值"}), 409),
                (dict(rowId=3, material="001", revision=1, changes={"K": "新值"}), 409),
                (_edit(788, K="新值"), 404),
                (dict(revision=1, changes={"K": "新值"}), 400)]:
            self.rejected(status, ce.call, EMPLOYEE, "ce_preview", _args(item))
        self.rejected(400, ce.call, EMPLOYEE, "ce_preview",
                      _args(_edit(2, K="重"), dict(material="001", revision=1, changes={"AD": "复"})))
        draft = ce.call(EMPLOYEE, "ce_preview", _args(dict(_edit(3, K="更新"), material="002")))
        self.assertEqual((draft["changedRows"], draft["rows"][0]["rowId"]), (1, 3))
        self.assertEqual(board.load("board"), self.initial)

    def test_mixed_batch_single_save_shared_with_browser(self):
        args = _args(dict(material="001", revision=1, changes={"K": "不覆盖", "AD": "高风险"}),
                     _edit(3, AD="高风险", EN="末列\r\n换行"), _edit(5, AD=""))
        before = ce.call(EMPLOYEE, "ce_preview", args)
        self.assertTrue(before["canApply"] and before["blankOnly"])
        self.assertEqual([before[k] for k in ("rowCount", "changedRows", "changedCells", "skippedCells")],
                         [3, 2, 2, 3])
        self.assertEqual(before["rows"][0]["changes"][0],
                         dict(column="K", header="状态", before="原值", after="不覆盖", status="occupied"))
        self.assertEqual(before["rows"][1]["changes"][0]["status"], "same")
        self.assertEqual(before["rows"][1]["changes"][1]["after"], "末列\n换行")
        self.assertEqual(board.load("board"), self.initial)
        with patch.object(board, "save", wraps=board.save) as save:
            result = ce.apply_confirmed(EMPLOYEE, json.loads(json.dumps(args, sort_keys=True)), before)
            self.assertEqual(save.call_count, 1)
        self.assertTrue(result["ok"])
        self.assertEqual(result["rows"], [dict(rowId=2, revision=2), dict(rowId=3, revision=2)])
        rows = board.board_page(dict(read=True, attachments=False), {})["rows"]
        self.assertEqual([r["revision"] for r in rows], [2, 2, 1, 1])
        self.assertEqual((rows[0]["values"][10], rows[0]["values"][29]), ("原值", "高风险"))
        self.assertEqual(board.load("board")["headers"], self.initial["headers"])
        self.rejected(409, ce.apply_confirmed, EMPLOYEE, args, before)

    def test_no_changes_cannot_be_confirmed(self):
        args = _args(_edit(2, K="已有值应跳过"), _edit(3, AD="高风险"))
        before = ce.call(EMPLOYEE, "ce_preview", args)
        self.assertFalse(before["canApply"])
        self.assertEqual((before["changedRows"], before["changedCells"], before["skippedCells"]), (0, 0, 2))
        self.rejected(409, ce.apply_confirmed, EMPLOYEE, args, before)
        self.assertEqual(board.load("board"), self.initial)

    def test_overwrite_after_review_and_changed_draft_rejected(self):
        args = _args(_edit(2, K="修改"), blankOnly=False)
        before = ce.call(EMPLOYEE, "ce_preview", args)
        self.assertTrue(before["canApply"])
        changed = _args(_edit(2, K="不同"), blankOnly=False)
        self.rejected(409, ce.apply_confirmed, EMPLOYEE, changed, before)
        self.rejected(409, ce.apply_confirmed, EMPLOYEE, args, dict(before, rows=[]))
        self.assertEqual(board.load("board"), self.initial)
        ce.apply_confirmed(EMPLOYEE, args, before)
        self.assertEqual(ce.call(EMPLOYEE, "ce_rows", dict(rowId=2))["rows"][0]["values"]["K"], "修改")

    def test_protected_columns_and_no_row_or_header_operations(self):
        args = _args(_edit(2, AD="原值"), _edit(3, J="经理"), blankOnly=False)
        for user in (EMPLOYEE, ADMIN):
            self.rejected(403, ce.call, user, "ce_preview", args)
        for changes in (dict(EO="超出范围"), dict(B="  "), dict(K=12), dict(K="\x00"), {}):
            self.rejected(400, ce.call, MANAGER, "ce_preview", _args(_edit(2, **changes)))
        for extra in (dict(add=True), dict(delete=True), dict(headers=[]), dict(due=""), dict(manager=True)):
            self.rejected(400, ce.call, MANAGER, "ce_preview", _args(dict(_edit(2, K="改"), **extra)))
        before = ce.call(MANAGER, "ce_preview", args)
        self.rejected(403, ce.apply_confirmed, EMPLOYEE, args, before)
        self.assertEqual(board.load("board"), self.initial)
        ce.apply_confirmed(MANAGER, args, before)
        self.assertEqual(board.load("board")["rows"][1]["values"][9], "经理")

    def test_read_only_and_revocation_rechecked_on_commit(self):
        args = _args(_edit(3, K="提交"))
        before = ce.call(EMPLOYEE, "ce_preview", args)
        self.acl(role="read")
        self.assertFalse(ce.call(EMPLOYEE, "ce_rows", {})["editable"])
        self.rejected(403, ce.call, EMPLOYEE, "ce_preview", args)
        self.rejected(403, ce.apply_confirmed, EMPLOYEE, args, before)
        self.acl(disabled=True)
        self.rejected(403, ce.check_access, EMPLOYEE)
        self.rejected(403, ce.call, EMPLOYEE, "ce_rows", {})
        self.rejected(403, ce.apply_confirmed, EMPLOYEE, args, before)
        self.assertEqual(board.load("board"), self.initial)

    def test_web_edit_of_one_row_cancels_whole_batch(self):
        args = _args(_edit(2, AD="高风险"), _edit(3, K="状态"))
        before = ce.call(EMPLOYEE, "ce_preview", args)
        board.edit_row({"edit": True, "manager": False}, board.load("board"),
                       dict(id=3, revision=1, changes={"10": "其他同事"}))
        current = board.load("board")
        detail = self.rejected(409, ce.apply_confirmed, EMPLOYEE, args, before)
        self.assertIn("第 3 行", detail)
        self.assertEqual(board.load("board"), current)

    def test_stale_header_refuses_even_when_row_unchanged(self):
        args = _args(_edit(2, AD="高风险"))
        before = ce.call(EMPLOYEE, "ce_preview", args)
        board.settings({"manager": True}, board.load("board"), dict(revision=1, headers=["新表头"] * board.WIDTH))
        current = board.load("board")
        self.rejected(409, ce.call, EMPLOYEE, "ce_preview", args)
        self.rejected(409, ce.apply_confirmed, EMPLOYEE, args, before)
        self.assertEqual(board.load("board"), current)

    def test_two_concurrent_reviews_one_commit(self):
        args = _args(_edit(3, K="提交"))
        before = ce.call(EMPLOYEE, "ce_preview", args)

        def submit(_):
            try:
                return ce.apply_confirmed(EMPLOYEE, args, before)["boardRevision"]
            except HTTPException as exc:
                return exc.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(submit, (1, 2))), [2, 409])
        self.assertEqual(board.load("board")["rows"][1]["revision"], 2)

    def test_batch_limits_and_strict_input(self):
        for bad in (_args(), _args(*[_edit(2, AD="文本")] * 51), _args(_edit(2, AD="改"), blankOnly=1),
                    _args(_edit(3, **dict.fromkeys(list(ce.INDEX)[10:111], "占位"))),
                    _args(dict(_edit(2, K="填空"), revision=True)),
                    _args(_edit(2, K="a" * 4097)), dict(rows=[])):
            self.rejected(400, ce.call, EMPLOYEE, "ce_preview", bad)
        self.rejected(413, ce.call, EMPLOYEE, "ce_preview",
                      _args(_edit(2, **dict.fromkeys(list(ce.INDEX)[10:26], "字" * 4096))))
        self.assertEqual(board.load("board"), self.initial)

    def test_io_failure_is_generic_and_does_not_change_board(self):
        args = _args(_edit(2, AD="高风险"))
        before = ce.call(EMPLOYEE, "ce_preview", args)
        with patch.object(board, "save", side_effect=OSError("synthetic-private-detail")):
            msg = self.rejected(503, ce.apply_confirmed, EMPLOYEE, args, before)
            self.assertNotIn("synthetic", msg)
        self.assertEqual(board.load("board"), self.initial)
