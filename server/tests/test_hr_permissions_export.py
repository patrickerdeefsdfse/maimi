"""Synthetic HR exports through the existing IAM-only manager route."""
import asyncio
from io import BytesIO
import threading
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from openpyxl import load_workbook
import test_hr_permissions as base

access = base.access


class Export(IsolatedAsyncioTestCase):
    publish = base.Grants.publish
    asyncSetUp = base.Grants.asyncSetUp
    state = base.Grants.state
    edit = base.Grants.edit

    async def export(self, ids, *, user=base.A, revision=None, expect=200, replica=0, **other):
        body = dict(revision=revision or (await self.state())["revision"], employees=ids, **other)
        res = await self.clients[replica].post(access.PREFIX + "export", json=body,
                                               headers={**base.HEADER, "fixture": user})
        self.assertEqual(res.status_code, expect)
        self.assertIn("no-store", res.headers["cache-control"])
        if expect != 200:
            self.assertNotIn("content-disposition", res.headers)
            self.assertNotIn("x-maimi-row-count", res.headers)
            self.assertFalse(res.content.startswith(b"PK"))
            return
        self.assertEqual(res.headers["content-type"], access.EXCEL)
        self.assertIn("attachment", res.headers["content-disposition"])
        book = load_workbook(BytesIO(res.content))
        self.addCleanup(book.close)
        self.assertEqual(book.sheetnames, ["查看权限"])
        sheet = book.active
        self.assertEqual(sheet.freeze_panes, "A2")
        self.assertEqual(sheet.auto_filter.ref, f"A1:C{sheet.max_row}")
        self.assertEqual(sheet.max_row - 1, int(res.headers["x-maimi-row-count"]))
        self.assertTrue(all(c.data_type == "s" if c.value is not None else c.column == 2 and c.row > 1
                            for row in sheet for c in row))
        head, *rows = sheet.values
        self.assertEqual(len({r[0] for r in rows}), int(res.headers["x-maimi-employee-count"]))
        self.assertEqual(head, ("工号", "姓名", "当前查看范围"))
        return rows

    async def test_both_admins_can_export_all_and_selected_without_changing_grants(self):
        scopes = dict(base.SCOPES, s01="焊接技术、测试部", s02="=研究部", s03="#N/A")
        base.write(self.catalog, dict(managers=[base.A, base.B], scopes=scopes))
        base.write(self.path, dict(serial=2, grants={base.READER:"s01",base.WRITER:"s02",base.OTHER:"s03"}))
        before = self.path.read_bytes()
        expected = [(base.READER, None, scopes["s01"]), (base.WRITER, None, scopes["s02"]),
                    (base.OTHER, None, scopes["s03"])]
        self.assertEqual(await self.export(None), expected)
        self.assertEqual(await self.export([base.OTHER,base.READER], user=base.B, replica=1), expected[::2])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(list((self.acl / "history").iterdir()))

    async def test_child_names_are_text_only_and_only_export_selected_people(self):
        child = base.publish_departments(self, ["Group 1 / 团队甲"])[0]
        base.write(self.acl / "names.json", {base.READER:"=测试文本", base.OTHER:"#N/A", base.WRITER:"未授权"})
        base.write(self.path, dict(serial=2, grants={base.READER:child,base.OTHER:"s02"}))
        self.assertEqual(await self.export([base.READER]), [(base.READER,"=测试文本","Group 1 / 团队甲")])
        self.assertEqual(await self.export(None, user=base.B),
                         [(base.READER,"=测试文本","Group 1 / 团队甲"), (base.OTHER,"#N/A",base.SCOPES["s02"])])
        with patch.object(access, "_workbook", side_effect=lambda *_:
                          base.write(self.acl / "names.json", {base.READER:"更改后"})):
            await self.export(None, expect=409)

    async def test_all_and_filtered_not_limited_by_change_batch_size(self):
        await self.edit((await self.state())["revision"], "add", base.IDS, "s05")
        rows = await self.export(None)
        self.assertEqual(len(rows), 201)
        self.assertEqual(rows, await self.export([r[0] for r in rows]))

    async def test_unreadable_name_sources_never_expand_an_export(self):
        base.write(self.acl / "names.json", b"\xff")
        base.write(self.performance / "names.json", {base.READER:"备用", base.OTHER:"隐藏"})
        self.assertEqual(await self.export(None), [(base.READER, "备用", base.SCOPES["s01"])])
        base.write(self.performance / "names.json", b"[]")
        self.assertEqual(await self.export(None), [(base.READER, None, base.SCOPES["s01"])])
        await self.export([base.OTHER], expect=409)

    async def test_multi_scope_labels_and_name_priority_remain_text(self):
        base.write(self.acl / "multi-v1.enabled", b"1")
        base.write(self.catalog, dict(managers=[base.A, base.B], scopes=dict(base.SCOPES, s02="=Label")))
        base.write(self.acl / "names.json", {base.READER:"Original"})
        base.write(self.performance / "names.json",
                   {base.READER:"Other", base.OTHER:"=Example", base.WRITER:"Unassigned"})
        label = "Group 1 / Unit"
        child, = base.publish_departments(self, [label])
        await self.edit((await self.state())["revision"], "add", [base.OTHER], scopes=["s02", child])
        expected = [(base.READER, "Original", base.SCOPES["s01"]), (base.OTHER, "=Example", "=Label\n" + label)]
        self.assertEqual(await self.export(None), expected)
        self.assertEqual(await self.export([base.OTHER], user=base.B), expected[1:])
        with patch.object(access, "_workbook", side_effect=lambda *_:
                          base.write(self.performance / "names.json", {base.OTHER:"Changed"})):
            await self.export(None, expect=409)

    async def test_long_grant_does_not_silently_truncate_excel_cells(self):
        labels = [f"Group 1 / {i}" + "文" * 460 for i in range(75)]
        children = base.publish_departments(self, labels)
        base.write(self.path, dict(serial=2, grants={base.READER:children}))
        rows = await self.export(None)
        self.assertGreater(len(rows), 1)
        self.assertTrue(all(i == base.READER and len(cell) <= 32767 for i, _, cell in rows))
        self.assertEqual("\n".join(cell for _, _, cell in rows).splitlines(), labels)

    async def test_export_counts_people_separately_from_continuation_rows(self):
        labels = [f"Group 1 / Department {i}" for i in range(296)]
        children = base.publish_departments(self, labels)
        for count in (254, 255, 296):
            with self.subTest(count=count):
                base.write(self.path, dict(serial=count, grants={base.READER:children[:count], base.OTHER:"s01"}))
                rows = await self.export([base.READER])
                self.assertEqual(len(rows), 1 if count == 254 else 2)
                self.assertEqual([line for _, _, cell in rows for line in cell.splitlines()], labels[:count])
                self.assertEqual(await self.export(None, user=base.B, replica=1),
                                 rows + [(base.OTHER, None, base.SCOPES["s01"])])

    async def test_export_requires_current_manager_and_origin(self):
        rev = (await self.state())["revision"]
        for user in (base.READER, base.WRITER, base.OTHER):
            await self.export(None, user=user, expect=403)
        for headers, code in ((base.HEADER, 401), ({"fixture":base.A}, 403),
                              ({**base.HEADER,"Origin":"https://other.invalid","fixture":base.B},403)):
            r = await self.clients[0].post(access.PREFIX + "export", headers=headers,
                                           json={"revision":rev, "employees":None})
            self.assertEqual(r.status_code, code)
        self.clients[0].cookies.clear()
        await self.export(None, revision=rev, expect=403)

    async def test_live_session_rechecked_after_workbook(self):
        workbook = access._workbook
        for expected, changed in (
            (401, lambda _: None),
            (403, lambda _: base.actor(base.B)),
            (503, access.iam_oauth.IAMFailure(503, "offline_failure")),
        ):
            with self.subTest(expected=expected):
                self.live.side_effect = lambda _: base.actor(base.A)
                self.live.reset_mock()

                def build(rows):
                    data = workbook(rows)
                    self.live.side_effect = changed
                    return data

                with patch.object(access, "_workbook", side_effect=build) as made:
                    await self.export(None, expect=expected)
                made.assert_called_once()
                self.live.assert_awaited_once()
        self.live.side_effect = lambda _: base.actor(base.A)
        self.assertEqual(len(await self.export(None)), 1)

    async def test_grants_labels_and_names_rechecked_after_iam_wait(self):
        for change in ("grant", "labels", "names"):
            with self.subTest(change=change):
                revision = (await self.state())["revision"]
                entered, resume = asyncio.Event(), asyncio.Event()

                async def refresh(req):
                    who = req.headers["fixture"]
                    if who == base.A:
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 10)
                    return base.actor(who)

                self.live.side_effect = refresh
                pending = asyncio.create_task(self.export(None, revision=revision, expect=409))
                try:
                    await asyncio.wait_for(entered.wait(), 10)
                    await self.export(None, user=base.B, replica=1, expect=429)
                    if change == "grant":
                        await self.edit(revision, "add", [base.OTHER], "s02", user=base.B, replica=1)
                    elif change == "labels":
                        base.write(self.catalog, dict(managers=[base.A, base.B],
                                                     scopes=dict(base.SCOPES, s01="Renamed")))
                    else:
                        base.write(self.acl / "names.json", {base.READER: "Changed"})
                finally:
                    resume.set()
                    await pending
                self.assertEqual(len(await self.export(None, user=base.B, replica=1)), 2)

    async def test_cancel_while_awaiting_iam_and_workbook_error_release_capacity(self):
        entered = asyncio.Event()

        async def refresh(req):
            entered.set()
            await asyncio.Event().wait()

        self.live.side_effect = refresh
        pending = asyncio.create_task(self.export(None))
        await asyncio.wait_for(entered.wait(), 10)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(pending, 10)
        self.live.side_effect = lambda req: base.actor(req.headers["fixture"])
        with patch.object(access, "_workbook", side_effect=OSError("fixture")):
            await self.export(None, expect=503)
        self.assertEqual(len(await self.export(None)), 1)

    async def test_cancel_during_build_does_not_start_a_second_workbook(self):
        started, resume = threading.Event(), threading.Event()
        released = asyncio.Event()
        original = access._release_after_build

        def release(task):
            original(task)
            released.set()

        def build(rows):
            started.set()
            if not resume.wait(10):
                raise TimeoutError
            return b"unused"

        with patch.object(access, "_release_after_build", side_effect=release), \
                patch.object(access, "_workbook", side_effect=build) as made:
            pending = asyncio.create_task(self.export(None))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 10))
                pending.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(pending, 5)
                await self.export(None, user=base.B, replica=1, expect=429)
                made.assert_called_once()
            finally:
                resume.set()
            await asyncio.wait_for(released.wait(), 10)
        self.assertEqual(len(await self.export(None)), 1)

    async def test_changed_grants_and_revoked_admin_never_return_file(self):
        rev = (await self.state())["revision"]
        await self.edit(rev, "change", [base.READER], "s03", user=base.B, replica=1)
        await self.export(None, revision=rev, expect=409)
        with patch.object(access, "_workbook", side_effect=lambda *_:
                          base.write(self.path, dict(serial=3, grants={}))):
            await self.export(None, expect=409)
        await self.export(None, expect=400)
        base.write(self.path, dict(serial=4, grants={base.READER:"s02"}))
        with patch.object(access, "_workbook", side_effect=lambda *_:
                          base.write(self.catalog, dict(managers=[base.B, base.OTHER], scopes=base.SCOPES))):
            await self.export(None, expect=403)

    async def test_no_expansion_on_invalid_or_empty_selection(self):
        for invalid in ([], {}, [base.READER, base.READER], [123]):
            await self.export(invalid, expect=400)
        await self.export([base.READER, base.OTHER], expect=409)
        await self.export([base.READER], scope="s04", expect=400)
        with access._EXPORT:
            await self.export(None, expect=429)
