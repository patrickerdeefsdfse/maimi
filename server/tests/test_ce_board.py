"""CE worksheet integration on synthetic, isolated IAM accounts and local files."""
import asyncio
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from urllib.parse import quote

from fastapi import FastAPI
import httpx

from app import ce_board, ce_store as store, materials_identity as identity, materials_store as library


PERSON, MANAGER, ADMIN, SECOND, PEER = (f"M{n:08}" for n in range(1, 6))
PREFIX = "/maimi/ai/ce/api/"
KEY = "1" * 32
PRIVATE = "合成 附件 01.pdf"
PAYLOAD = b"synthetic" * 65536


def write(path, data):
    if path.exists():
        path.chmod(0o600)
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode())
    path.chmod(0o400)


def entry(number, material, category, risk, owner="甲", done="否"):
    values = [""] * store.WIDTH
    values[1], values[5], values[7], values[29], values[78] = material, category, owner, risk, done
    return dict(id=number, revision=1, created="", due="", reminder="", values=values)


class CeBoardTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root, access = base / "board", base / "access"
        for path in (self.root, self.root / "objects", access):
            path.mkdir(mode=0o700)
        self.enterContext(patch.dict(os.environ, AUTH_MODE="iam_direct", IAM_IDENTITY_MODE="sso_tokenkey"))
        self.enterContext(patch.object(identity, "ROSTER", access / "members.json"))
        self.enterContext(patch.object(store, "ROOT", self.root))
        self.enterContext(patch.object(store, "_index", None))
        lock = Lock()
        self.enterContext(patch.object(library, "locked", lambda: lock))
        self.clock = self.enterContext(patch.object(store, "today", return_value=date(2026, 1, 1)))
        write(access / "ce.json", {"manager": MANAGER})
        write(self.root / "admins.json", {"admins": [ADMIN, SECOND]})
        write(self.root / "access.json", dict(version=1, revision=1, users={}))
        rows = [entry(3, "H-01", "电容器", "高风险"), entry(5, "H-02", "控制器", "高风险"),
                entry(9, "H-03", "", "高风险", "乙"), entry(11, "", "集成电路", "低风险", "乙", "是")]
        rows[2]["values"][4] = "贴片电阻"
        rows[3]["values"][12] = "列内 HA-12"
        write(self.root / "board.json", dict(version=1, revision=1, settingsRevision=1, announcement="合成公告",
                                             headers=[str(i) for i in range(store.WIDTH)], rows=rows))
        write(self.root / "attachments.json", dict(version=1, files=[
            dict(id=KEY, name=PRIVATE, size=len(PAYLOAD), rows=[3, 5], sha256=sha256(PAYLOAD).hexdigest(), protected=True),
            dict(id="2" * 32, name="其他附件.pdf", size=1, rows=[], sha256=sha256(b"b").hexdigest(), protected=False),
        ]))
        write(self.root / "objects" / KEY, PAYLOAD)
        write(self.root / "objects" / ("2" * 32), b"b")
        app = FastAPI()
        app.include_router(ce_board.router)

        @app.middleware("http")
        async def synthetic_identity(request, call_next):
            user = request.headers.get("test-user")
            if user:
                request.state.user = dict(user_no=user, auth_provider="iam_direct", account_no=user)
            return await call_next(request)

        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="https://ce.invalid" + PREFIX))

    async def get(self, endpoint="board", user=PERSON, status=200, **params):
        result = await self.client.get(endpoint, params=params, headers={"test-user": user} if user else {})
        self.assertEqual(result.status_code, status, result.text[:120])
        self.assertIn("no-store", result.headers["cache-control"])
        return result.json()

    async def post(self, endpoint, payload, user=PERSON, status=200):
        result = await self.client.post(endpoint, json=payload, headers={"test-user": user, "X-Maimi-Materials": "1"})
        self.assertEqual(result.status_code, status, result.text[:120])
        return result.json()

    async def grant(self, revision, action="set", users=None, actor=ADMIN, status=200, **changes):
        return await self.post("access", dict(revision=revision, action=action, users=users or [PERSON], **changes),
                               actor, status)

    async def test_iam_and_default_board_no_attachment_metadata(self):
        await self.get(user=None, status=401)
        for user in (PERSON, ADMIN, SECOND):
            data = await self.get(user=user)
            self.assertTrue(data["me"]["edit"])
            self.assertEqual(data["me"]["admin"], user != PERSON)
            self.assertFalse(data["me"]["manager"] or data["me"]["attachments"])
            self.assertNotIn(PRIVATE, json.dumps(data, ensure_ascii=False))
            self.assertNotIn('"protected"', json.dumps(data))
            self.assertTrue(all("files" not in row for row in data["rows"]))
            await self.get("files", user, 403)
            await self.get("download/" + KEY, user, 403)
        await self.get("access", PERSON, 403)
        self.assertEqual((await self.get(q=PRIVATE))["total"], 0)

    async def test_keyword_column_pagination_and_global_stats(self):
        self.assertEqual((await self.get(high=1, excludePassive=1))["rows"][0]["id"], 5)
        self.assertEqual((await self.get(high=1, excludePassive=1))["total"], 1)
        data = await self.get(owner="乙", page=2, size=1)
        self.assertEqual((data["total"], data["rows"][0]["id"]), (2, 11))
        self.assertEqual(data["stats"], dict(total=4, risk=3, open=3, closed=1, overdue=0, today=0, todo=0))
        self.assertEqual((await self.get(q="ha-12", column="012"))["total"], 1)
        self.assertEqual((await self.get(q="ha-12", column="1"))["total"], 0)
        self.assertEqual((await self.get(risk="低风险", filter="closed"))["total"], 1)
        await self.get(status=400, size=101)
        await self.get(status=400, column=144)

    async def test_worksheet_boundaries_and_no_partial_edits(self):
        rejected = dict(id=3, revision=1, changes={"10": "允许列", "9": "经理列"})
        await self.post("row", rejected, status=403)
        await self.post("row", dict(id=3, revision=1, due="2026-01-05"), status=403)
        await self.post("row", dict(id=3, revision=1, changes={"144": "无效"}), MANAGER, 400)
        await self.post("row", dict(id=3, revision=1, delete=True), MANAGER, 400)
        self.assertEqual((await self.get())["rows"][0]["values"][10], "")
        await self.post("row", dict(id=3, revision=1, changes={"10": "允许列", "143": "尾列"}))
        await self.post("row", dict(id=11, revision=1, changes={"10": "原表无编码仍可维护"}))
        await self.post("row", dict(id=3, revision=2, changes={"9": "备注"}), MANAGER)
        row = (await self.get())["rows"][0]
        self.assertEqual((row["values"][9:11], row["values"][143]), (["备注", "允许列"], "尾列"))
        self.assertEqual((await self.client.delete("row")).status_code, 405)

    async def test_two_writers_same_revision_one_wins(self):
        async def edit(value):
            return await self.client.post("row", json=dict(id=3, revision=1, changes={"10": value}),
                                          headers={"test-user": PERSON, "X-Maimi-Materials": "1"})
        await self.get()  # Warm the read-only index before the update.
        responses = await asyncio.gather(edit("甲"), edit("乙"))
        self.assertEqual(sorted(x.status_code for x in responses), [200, 409])
        row = (await self.get())["rows"][0]
        self.assertEqual(row["revision"], 2)
        self.assertEqual(row["values"][10], "甲" if responses[0].is_success else "乙")

    async def test_renamed_columns_require_fresh_rows_but_not_announcement_updates(self):
        page = await self.get()
        headers = page["headers"]
        headers[10] = "新含义"
        await self.post("settings", dict(revision=1, headers=headers), MANAGER)
        old = page["rows"][0]
        await self.post("row", dict(id=old["id"], revision=old["revision"], changes={"10":"旧列"}), status=409)
        current = (await self.get())["rows"][0]
        self.assertEqual(current["values"][10], "")
        await self.post("settings", dict(revision=2, headers=headers, announcement="新公告"), MANAGER)
        await self.post("row", dict(id=current["id"], revision=current["revision"], changes={"10":"新列"}))
        self.assertEqual((await self.get())["rows"][0]["values"][10], "新列")

    async def test_manager_settings_and_insertion(self):
        add = dict(revision=1, changes={"1": "新编码", "7": "甲"})
        await self.post("row", add, status=403)
        self.assertEqual((await self.post("row", add, MANAGER))["id"], 12)
        await self.post("row", add, MANAGER, 409)
        await self.post("row", dict(revision=2, changes={"7": "未填编码"}), MANAGER, 400)
        update = dict(revision=1, announcement="新公告", headers=[""] * 144)
        await self.post("settings", update, status=403)
        await self.post("settings", update, MANAGER)
        await self.post("settings", update, MANAGER, 409)
        page = await self.get(filter="today")
        self.assertEqual((page["total"], page["rows"][0]["id"], page["announcement"]), (1, 12, "新公告"))
        self.assertEqual(page["headers"], update["headers"])

    async def test_reminders_move_through_midpoint_due_expiry_and_close(self):
        await self.post("row", dict(id=3, revision=1, due="2026-02-30"), MANAGER, 400)
        await self.post("row", dict(id=3, revision=1, due="2026-01-05"), MANAGER)
        self.assertEqual((await self.get(filter="todo"))["total"], 0)
        for day, stage in ((3, "mid"), (5, "due"), (6, "overdue")):
            self.clock.return_value = date(2026, 1, day)
            page = await self.get(filter="todo")
            self.assertEqual(page["rows"][0]["reminderStage"], stage)
            self.assertEqual(page["stats"]["overdue"], int(day > 5))
        await self.post("row", dict(id=3, revision=2, changes={"78": "是"}))
        self.assertEqual((await self.get(filter="todo"))["total"], 0)
        await self.post("row", dict(id=5, revision=1, reminder="请更新"), MANAGER)
        self.assertEqual((await self.get(filter="todo"))["total"], 1)

    async def test_grant_change_disable_restore_and_return_to_default(self):
        await self.grant(1, users=[PERSON, PEER], role="read", attachments=True)
        await self.grant(1, "remove", actor=SECOND, status=409)
        await self.post("row", dict(id=3, revision=1, changes={"10": "暂不可改"}), status=403)
        self.assertFalse((await self.get(user=PEER))["me"]["edit"])
        await self.grant(2, "disable", actor=SECOND)
        hidden = await self.get()
        self.assertEqual((hidden["rows"], hidden["headers"], hidden["announcement"]), ([], [], ""))
        await self.get("files", PERSON, 403)
        await self.grant(3, "restore")
        restored = (await self.get())["me"]
        self.assertTrue(restored["attachments"] and not restored["edit"])
        await self.grant(4, "remove", users=[PERSON, PEER])
        self.assertEqual((await self.get("access", ADMIN))["users"], [])
        inherited = (await self.get())["me"]
        self.assertTrue(inherited["edit"] and not inherited["attachments"])

    async def test_only_two_admins_manage_entitlements_not_the_board_manager(self):
        await self.get("access", MANAGER, 403)
        await self.grant(1, actor=MANAGER, role="read", status=403)
        await self.grant(1, actor=MANAGER, attachments=True, status=403)
        await self.grant(1, "disable", users=[PEER, MANAGER], status=400)
        self.assertTrue((await self.get(user=PEER))["me"]["read"])
        await self.grant(1, actor=ADMIN, attachments=True)
        page = await self.get()
        self.assertEqual([r["id"] for r in page["rows"] if r.get("files")], [3, 5])
        result = await self.get("files", q="其他")
        self.assertEqual((result["total"], result["files"][0]["rows"]), (1, []))
        self.assertEqual((await self.get("files", MANAGER))["total"], 2)
        response = await self.client.get("download/" + KEY, headers={"test-user": PERSON})
        self.assertEqual(response.content, PAYLOAD)
        self.assertIn(quote(PRIVATE), response.headers["content-disposition"])
        await self.grant(2, actor=SECOND, attachments=False)
        await self.get("download/" + KEY, PERSON, 403)
        self.assertNotIn("files", (await self.get())["rows"][0])

    async def test_only_attachment_readers_get_protected_original_hint(self):
        await self.grant(1, role="read", attachments=True)
        files = (await self.get("files"))["files"]
        self.assertEqual([item["protected"] for item in files], [True, False])
        self.assertTrue((await self.get())["rows"][0]["files"][0]["protected"])
        self.assertNotIn('"protected"', json.dumps(await self.get(user=PEER)))
        await self.grant(2, attachments=False)
        self.assertNotIn('"protected"', json.dumps(await self.get()))

    async def test_attachment_visibility_does_not_stick_to_a_warm_index(self):
        await self.grant(1, attachments=True)
        self.assertTrue((await self.get())["rows"][0]["files"])
        self.assertNotIn("files", (await self.get(user=PEER))["rows"][0])
        build = store.board_page
        def revoke_before_send(me, params):
            result = build(me, params)
            write(self.root / "access.json", dict(version=1, revision=3, users={}))
            return result
        with patch.object(store, "board_page", side_effect=revoke_before_send):
            result = await self.get(status=409)
        self.assertEqual(set(result), {"detail"})
        self.assertNotIn("files", (await self.get())["rows"][0])

    async def test_write_checks_current_permissions_inside_the_shared_lock(self):
        from contextlib import contextmanager
        @contextmanager
        def other_writer_finished():
            write(self.root / "access.json", dict(version=1, revision=2, users={
                PERSON: dict(role="read", attachments=False, disabled=False)}))
            yield
        with patch.object(library, "locked", other_writer_finished):
            await self.post("row", dict(id=3, revision=1, changes={"10": "编辑"}), status=403)
        self.assertEqual((await self.get())["rows"][0]["revision"], 1)

    async def test_interrupted_save_leaves_prior_snapshot(self):
        before = (self.root / "board.json").read_bytes()
        with patch.object(store.os, "replace", side_effect=OSError("synthetic write failed")):
            await self.post("row", dict(id=3, revision=1, changes={"10": "更新"}), status=503)
        self.assertEqual(before, (self.root / "board.json").read_bytes())
        self.assertFalse(list(self.root.glob("pending-*")))
