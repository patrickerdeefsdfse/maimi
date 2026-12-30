"""Temporary library and synthetic membership only. No real accounts or files."""
from contextlib import ExitStack, contextmanager, nullcontext
import json
import os
from pathlib import Path
import tempfile
import time
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException

from app import materials_identity as identity, materials_store as store, mcp_materials as tools


USER, OWNER, PEER, OTHER = ("M90000001", "M90000002", "M91000001", "M91000002")
FOLDER, FILE, PRIVATE, CE, FOLDER2 = (f"{i:032x}" for i in range(1, 6))
ORIGIN = "https://unit.invalid"


class MaterialsTools(TestCase):
    def setUp(self):
        ctx = ExitStack()
        self.addCleanup(ctx.close)
        base = Path(ctx.enter_context(tempfile.TemporaryDirectory())).resolve()
        root = base / "library"
        self.roster = base / "access" / "members.json"
        for p in (root, root / "objects", self.roster.parent):
            p.mkdir(mode=0o700)
        self.members()
        ctx.enter_context(patch.object(identity, "ROSTER", self.roster))
        ctx.enter_context(patch.object(store, "ROOT", root))
        ctx.enter_context(patch.object(store, "locked", nullcontext))
        ctx.enter_context(patch.dict(os.environ, AUTH_MODE="iam_direct", IAM_IDENTITY_MODE="sso_tokenkey",
                                     MAIMI_DEPLOYMENT_MODE="production-ha", IAM_PUBLIC_ORIGIN=ORIGIN))
        folders = [dict(id=FOLDER, module="selection", revision=3, name="器件", editor=OWNER),
                   dict(id=FOLDER2, module="review", revision=1, name="专题", editor=PEER)]
        shared = dict(folder=FOLDER, name="sample.pdf", id=FILE, note="Demo", private=False,
                      revision=1, updated="2026-01-01", size=1024, owner=OWNER, readers=[], object="INTERNAL")
        restricted = dict(shared, id=PRIVATE, name="restricted.pdf", private=True, readers=[PEER],
                          note="Restricted data", updated="2026-01-02")
        other = dict(kind="zip", owner=USER, intake=True, name="not-library.zip", id=CE)
        (root / "state.json").touch()
        store.save(dict(files=[shared, restricted, other], folders=folders, uploads=[]))

    def members(self, ids=(USER, OWNER, PEER), lifetime=300):
        data = dict(version=1, department="材料部品部", members=ids, expires_at=int(time.time()) + lifetime)
        self.roster.write_text(json.dumps(data), encoding="utf8")
        self.roster.chmod(0o600)

    def deny(self, status, fn, *args):
        with self.assertRaises(HTTPException) as err:
            fn(*args)
        self.assertEqual(err.exception.status_code, status)

    def test_modules_counts_and_paging_exclude_unavailable_entries(self):
        self.assertIsNone(tools.check_access(USER))
        result = tools.call(USER, "materials_modules", {"limit": 1})
        self.assertEqual(len(result["modules"]), 4)
        self.assertEqual(sum(m["visible_files"] for m in result["modules"]), 1)
        self.assertEqual((result["total"], result["next_offset"]), (2, 1))
        visible = tools.call(PEER, "materials_modules", {"module": "selection"})
        self.assertEqual(visible["items"], [dict(folder_id=FOLDER, module="selection", name="器件",
                                                revision=3, visible_files=2)])
        self.assertEqual(visible["url"], ORIGIN + "/maimi/ai/materials/")

    def test_keyword_module_folder_and_paging(self):
        search = "materials_search"
        for keyword in ("器件", "samPLE", "dEMo"):
            self.assertEqual(tools.call(USER, search, dict(keyword=keyword))["items"][0]["file_id"], FILE)
        self.assertEqual(tools.call(USER, search, dict(keyword="restricted"))["total"], 0)
        self.assertEqual(tools.call(USER, search, dict(module="pool"))["total"], 0)
        self.assertEqual(tools.call(USER, search, dict(folder_id=FOLDER2))["total"], 0)
        both = tools.call(PEER, search, dict(limit=1))
        self.assertEqual(both["items"][0]["file_id"], PRIVATE)
        tail = tools.call(PEER, search, dict(offset=both["next_offset"]))
        self.assertEqual(tail["items"][0]["file_id"], FILE)
        self.assertIsNone(tail["next_offset"])

    def test_detail_is_scoped_even_for_owner_of_other_product(self):
        for key in (PRIVATE, CE, "9" * 32):
            self.deny(404, tools.call, USER, "materials_detail", dict(file_id=key))
        for user in (PEER, OWNER):
            result = tools.call(user, "materials_detail", dict(file_id=PRIVATE))
            self.assertEqual(result["download_url"], ORIGIN + "/maimi/ai/materials/api/download/" + PRIVATE)
            self.assertEqual(result["editable_on_web"], user == OWNER)
            for field in (PEER, OWNER, USER, "INTERNAL", "readers", "editor"):
                self.assertNotIn(field, json.dumps(result))
        data = store.load()
        data["files"][1]["readers"] = []
        store.save(data)
        self.deny(404, tools.call, PEER, "materials_detail", dict(file_id=PRIVATE))

    def test_roster_rechecked_and_expiry(self):
        self.deny(403, tools.check_access, OTHER)
        self.members(lifetime=-1)
        self.deny(503, tools.call, USER, "materials_modules", {})
        with patch.dict(os.environ, IAM_IDENTITY_MODE="directory"):
            self.deny(403, tools.call, USER, "materials_search", {})

    def test_only_documented_parameters(self):
        for args in (dict(keyword="  "), dict(offset=-1), dict(limit=True), dict(limit=31),
                     dict(owner=OWNER), dict(module="missing")):
            self.deny(400, tools.call, USER, "materials_search", args)
        self.deny(400, tools.call, USER, "materials_apply", {})
        self.deny(400, tools.call, USER, "materials_preview", dict(name="a", module="pool", revision=1))

    def test_create_requires_explicit_browser_confirmation(self):
        args = dict(module="pool", name="  优选专题  ")
        before = store.load()
        preview = tools.call(USER, "materials_preview", args)
        self.assertEqual(store.load(), before)
        self.assertEqual(preview, dict(action="create", module="pool", module_name="事业部优选资源池",
                                       folder_id=None, revision=None, before=None, after="优选专题"))
        self.deny(409, tools.apply_confirmed, USER, dict(args, name="另一专题"), preview)
        self.assertEqual(store.load(), before)
        applied = tools.apply_confirmed(USER, args, preview)
        self.assertEqual(applied["revision"], 1)
        self.assertEqual(len(store.load()["folders"]), 3)
        self.assertEqual(store.load()["files"], before["files"])
        self.deny(409, tools.apply_confirmed, USER, args, preview)

    def test_rename_rechecks_version(self):
        args = dict(module="selection", folder_id=FOLDER, revision=3, name="调整")
        preview = tools.call(USER, "materials_preview", args)
        self.assertEqual((preview["before"], preview["after"]), ("器件", "调整"))
        self.assertEqual(store.load()["folders"][0]["name"], "器件")
        self.assertEqual(tools.apply_confirmed(USER, args, preview)["revision"], 4)
        self.deny(409, tools.apply_confirmed, USER, args, preview)
        self.assertEqual(store.load()["folders"][0]["name"], "调整")

    def test_membership_is_checked_inside_confirmation_lock(self):
        args = dict(module="review", name="演示")
        preview = tools.call(USER, "materials_preview", args)
        before = store.load()

        @contextmanager
        def lock():
            self.members(ids=(OWNER,))
            yield

        with patch.object(store, "locked", lock):
            self.deny(403, tools.apply_confirmed, USER, args, preview)
        self.assertEqual(store.load(), before)
