"""Heatsink profile library API, allowlist ACL and page shell tests. Synthetic data only."""
from __future__ import annotations

import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from fastapi import FastAPI
import httpx

from app import cosmic_entry, heatsink_board, heatsink_store as store, iam_oauth, materials_store as library


ADMIN1, ADMIN2, ADMIN3, VIEWER, EDITOR, OUTSIDER, NEW_USER = (
    f"M{n:08d}" for n in range(99000001, 99000008)
)
PREFIX = "/maimi/ai/heatsink/api/"
SAMPLE_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><rect width="20" height="20"/></svg>'
SAMPLE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def write_ro(path: Path, data: bytes | dict) -> None:
    if path.exists():
        path.chmod(0o600)
    raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode("utf-8")
    path.write_bytes(raw)
    path.chmod(0o400)


class HeatsinkBoardTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = base / "heatsink"
        (self.root / "objects").mkdir(parents=True, mode=0o700)
        self.root.chmod(0o700)
        self.enterContext(patch.dict(os.environ, AUTH_MODE="iam_direct", IAM_IDENTITY_MODE="sso_tokenkey"))
        self.enterContext(patch.object(store, "ROOT", self.root))
        self.enterContext(patch.object(store, "_snap", None))
        lock = Lock()
        self.enterContext(patch.object(store, "locked", lambda: lock))

        write_ro(self.root / "admins.json", {"admins": [ADMIN1, ADMIN2, ADMIN3]})
        write_ro(self.root / "access.json", {
            "version": 1, "revision": 1,
            "users": {
                ADMIN1: {"role": "edit", "disabled": False, "note": "管理员"},
                VIEWER: {"role": "read", "disabled": False, "note": "研发"},
                EDITOR: {"role": "edit", "disabled": False, "note": "维护"},
            },
        })
        svg_sha = sha256(SAMPLE_SVG).hexdigest()
        svg_id = svg_sha[:32]
        png_sha = sha256(SAMPLE_PNG).hexdigest()
        png_id = png_sha[:32]
        self.svg_id = svg_id
        self.svg_sha = svg_sha
        write_ro(self.root / "objects" / svg_id, SAMPLE_SVG)
        write_ro(self.root / "objects" / png_id, SAMPLE_PNG)
        write_ro(self.root / "assets.json", {
            "version": 1, "revision": 1,
            "files": {
                "MXC-A97001.svg": {"id": svg_id, "mime": "image/svg+xml", "size": len(SAMPLE_SVG), "sha256": svg_sha},
                "rivet/sheet-0.png": {"id": png_id, "mime": "image/png", "size": len(SAMPLE_PNG), "sha256": png_sha},
            },
        })
        profiles = [
            store.normalize_profile({
                "id": "MXC-A97001", "code": "MXC-A97001", "w": 30, "h": 30, "area_mm2": 130,
                "meter_kg_m": 0.35, "fin_thickness_mm": 1.1, "base_thickness_mm": 2.1,
                "wave_fin": "yes", "wave_fin_source": "note", "form_group": "常规均衡截面类",
                "models": ["DEMO-REF-77777777"], "notes": ["示例说明"], "svg": "MXC-A97001.svg", "cad_xy": [1.25, 2.75],
            }),
            store.normalize_profile({
                "id": "DEMO-001", "code": "DEMO-001", "manufacturer": "示例厂家甲", "source_type": "vendor",
                "vendor_series": "示例系列", "w": 31, "h": 30, "area_mm2": 140, "meter_kg_m": 0.378,
                "form_group": "常规均衡截面类", "wave_fin": "unknown", "wave_fin_source": "vendor_no_mark",
            }),
        ]
        meta, summary = store.rebuild_meta_and_summary({"name": "合成散热器型材库", "source_file": "synthetic.dwg"}, profiles)
        write_ro(self.root / "library.json", {
            "version": 1, "revision": 1, "meta": meta, "profiles": profiles,
            "rivets": {"cylinder": [{"code": "DEMO-REF-77777777", "name": "Ø1.5铆脚", "A": "1.5", "B": "3", "C": "2", "D": "1", "L": "6"}],
                       "common_notes": ["共性要求"], "source_region_hint": "原图右侧", "sheet_images": ["rivet/sheet-0.png"]},
            "summary": summary,
        })

        app = FastAPI()
        app.include_router(heatsink_board.router)

        @app.middleware("http")
        async def synthetic_iam(request, call_next):
            user = request.headers.get("test-user")
            if user:
                request.state.user = dict(user_no=user, auth_provider="iam_direct", account_no=user)
            return await call_next(request)

        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="https://heatsink.invalid" + PREFIX))

    def test_public_shell_and_directory_entry(self):
        directory = cosmic_entry.ASSETS["/maimi/ai/"][0].decode("utf-8")
        self.assertIn('href="/maimi/ai/heatsink/"', directory)
        self.assertIn("散热器型材库", directory)
        shell = cosmic_entry.ASSETS["/maimi/ai/heatsink/"][0].decode("utf-8")
        self.assertNotIn("{{", shell)
        self.assertNotIn("MXC-A97001", shell)
        self.assertNotIn(ADMIN1, shell)
        self.assertEqual(iam_oauth.FIXED_RETURNS["/maimi/ai/heatsink/"], "heatsink.")

    async def test_allowlist_isolation_and_gzip_library(self):
        self.assertEqual((await self.client.get("library")).status_code, 401)
        self.assertEqual((await self.client.get("library", headers={"test-user": OUTSIDER})).status_code, 403)
        self.assertEqual((await self.client.get("asset/" + self.svg_id, headers={"test-user": OUTSIDER})).status_code, 403)

        r = await self.client.get("library", headers={"test-user": VIEWER, "Accept-Encoding": "gzip"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("content-encoding"), "gzip")
        self.assertIn("no-store", r.headers["cache-control"])
        data = r.json()
        self.assertEqual(data["me"], dict(user=VIEWER, admin=False, read=True, edit=False, role="read"))
        self.assertEqual(len(data["profiles"]), 2)
        self.assertEqual(data["profiles"][0]["asset_id"], self.svg_id)
        self.assertEqual(len(data["rivets"]["sheet_asset_ids"]), 1)

    async def test_same_size_corruption_fails_before_preview_download_or_304(self):
        write_ro(self.root / "objects" / self.svg_id, b"X" * len(SAMPLE_SVG))
        path = "asset/" + self.svg_id
        for query, extra in (("", {}), ("?download=1", {}), ("", {"If-None-Match": f'"{self.svg_sha}"'})):
            with self.subTest(query=query, conditional=bool(extra)):
                r = await self.client.get(path + query, headers={"test-user": VIEWER, **extra})
                self.assertEqual(r.status_code, 503)
                self.assertNotIn("etag", r.headers)

    async def test_asset_etag_304_and_download(self):
        r = await self.client.get("asset/" + self.svg_id, headers={"test-user": VIEWER})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, SAMPLE_SVG)
        self.assertEqual(r.headers["etag"], f'"{self.svg_sha}"')
        r304 = await self.client.get("asset/" + self.svg_id, headers={"test-user": VIEWER, "If-None-Match": r.headers["etag"]})
        self.assertEqual(r304.status_code, 304)
        dl = await self.client.get("asset/" + self.svg_id, params={"download": "1", "name": "MXC-A97001"},
                                   headers={"test-user": VIEWER})
        self.assertEqual(dl.status_code, 200)
        self.assertIn("attachment;", dl.headers["content-disposition"])

    async def test_admin_batch_acl_and_fixed_admin_protection(self):
        self.assertEqual((await self.client.get("access", headers={"test-user": VIEWER})).status_code, 403)
        self.assertEqual((await self.client.get("access", headers={"test-user": EDITOR})).status_code, 403)
        acl = (await self.client.get("access", headers={"test-user": ADMIN2})).json()
        self.assertEqual(acl["admins"], [ADMIN1, ADMIN2, ADMIN3])
        rev = acl["revision"]

        # Fixed admin cannot be modified or removed
        bad = await self.client.post("access", json={"action": "remove", "users": [ADMIN1], "revision": rev},
                                     headers={"test-user": ADMIN2, "X-Maimi-Heatsink": "1"})
        self.assertEqual(bad.status_code, 400)

        # Missing CSRF header rejected
        no_hdr = await self.client.post("access", json={"action": "add", "users": [NEW_USER], "role": "read", "revision": rev},
                                        headers={"test-user": ADMIN2})
        self.assertEqual(no_hdr.status_code, 403)

        # Batch add, upgrade to edit, disable, restore, remove
        r1 = await self.client.post("access", json={"action": "add", "users": [NEW_USER, OUTSIDER], "role": "read", "note": "结构组", "revision": rev},
                                    headers={"test-user": ADMIN2, "X-Maimi-Heatsink": "1"})
        self.assertEqual(r1.status_code, 200)
        rev = r1.json()["revision"]
        self.assertEqual((await self.client.get("library", headers={"test-user": NEW_USER})).status_code, 200)

        r2 = await self.client.post("access", json={"action": "disable", "users": [NEW_USER], "revision": rev},
                                    headers={"test-user": ADMIN3, "X-Maimi-Heatsink": "1"})
        self.assertEqual(r2.status_code, 200)
        rev = r2.json()["revision"]
        self.assertEqual((await self.client.get("library", headers={"test-user": NEW_USER})).status_code, 403)

        r3 = await self.client.post("access", json={"action": "restore", "users": [NEW_USER], "revision": rev},
                                    headers={"test-user": ADMIN3, "X-Maimi-Heatsink": "1"})
        rev = r3.json()["revision"]
        self.assertEqual((await self.client.get("library", headers={"test-user": NEW_USER})).status_code, 200)

        r4 = await self.client.post("access", json={"action": "remove", "users": [NEW_USER, OUTSIDER], "revision": rev},
                                    headers={"test-user": ADMIN1, "X-Maimi-Heatsink": "1"})
        self.assertEqual(r4.status_code, 200)
        self.assertEqual((await self.client.get("library", headers={"test-user": NEW_USER})).status_code, 403)

    async def test_profile_upsert_svg_sanitization_and_batch_import(self):
        # Viewer cannot write
        deny = await self.client.post("profile", json={"revision": 1, "profile": {"code": "MXC-B97006", "w": 20, "h": 20}},
                                      headers={"test-user": VIEWER, "X-Maimi-Heatsink": "1"})
        self.assertEqual(deny.status_code, 403)

        dirty_svg = '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>alert(2)</script><rect width="10" height="10" onclick="evil()"/></svg>'
        ok = await self.client.post("profile", json={
            "revision": 1,
            "profile": {"code": "B97006", "w": 25, "h": 25, "area_mm2": 100},
            "svg_name": "MXC-B97006.svg",
            "svg_text": dirty_svg,
        }, headers={"test-user": EDITOR, "X-Maimi-Heatsink": "1"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["code"], "MXC-B97006")
        rev = ok.json()["revision"]

        lib = (await self.client.get("library", headers={"test-user": VIEWER})).json()
        added = next(p for p in lib["profiles"] if p["code"] == "MXC-B97006")
        self.assertAlmostEqual(added["meter_kg_m"], 0.27, places=4)
        svg_body = (await self.client.get("asset/" + added["asset_id"], headers={"test-user": VIEWER})).text
        self.assertNotIn("<script", svg_body.lower())
        self.assertNotIn("onload", svg_body.lower())
        self.assertNotIn("onclick", svg_body.lower())

        # Non-admin editor cannot replace entire library
        no_rep = await self.client.post("import", json={"revision": rev, "mode": "replace", "profiles": [{"code": "MXC-A97002", "w": 10, "h": 10}]},
                                        headers={"test-user": EDITOR, "X-Maimi-Heatsink": "1"})
        self.assertEqual(no_rep.status_code, 403)

        # Admin merge import
        imp = await self.client.post("import", json={"revision": rev, "mode": "merge", "profiles": [{"code": "MXC-B97005", "w": 40, "h": 20}]},
                                     headers={"test-user": ADMIN1, "X-Maimi-Heatsink": "1"})
        self.assertEqual(imp.status_code, 200)
        self.assertEqual(imp.json()["record_count"], 4)

    async def test_import_requires_fresh_revision_and_unique_ids(self):
        headers = {"test-user": EDITOR, "X-Maimi-Heatsink": "1"}
        profiles = [{"code": "A97003"}]
        for rev in ({}, {"revision": 0}):
            result = await self.client.post("import", headers=headers, json={"profiles": profiles, **rev})
            self.assertEqual(result.status_code, 409)
        bad = await self.client.post("import", headers=headers, json={
            "revision": 1, "profiles": profiles + [{"code": "MXC-A97003"}],
        })
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(store.snapshot().revision, 1)

    async def test_svg_link_requires_unique_exact_stem_or_explicit_row(self):
        headers = {"test-user": EDITOR, "X-Maimi-Heatsink": "1"}
        svg = '<svg><path d="M0 0 L1 1"/></svg>'
        rows = [{"code": "MXC-A97001", "id": "MXC-A97001#2"}, {"code": "MXC-A970016"}]
        for name in ("MXC-A97001.svg", "MXC-A97001-extra.svg"):
            bad = await self.client.post("import", headers=headers, json={
                "revision": 1, "profiles": rows, "svg_map": {name: svg},
            })
            self.assertEqual(bad.status_code, 400)
        good = await self.client.post("import", headers=headers, json={
            "revision": 1, "profiles": rows, "svg_map": {"MXC-A970016.svg": svg},
        })
        self.assertEqual(good.status_code, 200)
        snap = store.snapshot()
        self.assertEqual(snap.by_id["MXC-A97001"]["svg"], "MXC-A97001.svg")
        self.assertIsNone(snap.by_id["MXC-A97001#2"]["svg"])
        self.assertIn(snap.by_id["MXC-A970016"]["svg"], snap.assets_by_name)
        bad = await self.client.post("profile", headers=headers, json={
            "revision": 2, "profile": {"code": "A97001", "h": 43},
        })
        self.assertEqual(bad.status_code, 400)
        specific = await self.client.post("import", headers=headers, json={
            "revision": 2, "profiles": [{**rows[0], "svg": "MXC-A97001.svg"}],
            "svg_map": {"MXC-A97001.svg": svg},
        })
        self.assertEqual(specific.status_code, 200)
        snap = store.snapshot()
        self.assertEqual(snap.assets_by_name["MXC-A97001.svg"]["id"], self.svg_id)
        self.assertNotEqual(snap.by_id["MXC-A97001#2"]["svg"], "MXC-A97001.svg")

    async def test_interrupted_publish_preserves_old_view_and_retry(self):
        headers = {"test-user": EDITOR, "X-Maimi-Heatsink": "1"}
        svg = '<svg><circle r="5"/></svg>'
        new_id = sha256(store.sanitize_svg(svg)).hexdigest()[:32]
        update = {"revision": 1, "profile": {"code": "A97001", "id": "MXC-A97001", "w": 31},
                  "svg_name": "MXC-A97001.svg", "svg_text": svg}
        save = store._save_doc

        def interrupt(name, data):
            if name == "library":
                raise OSError("synthetic write interrupted")
            save(name, data)

        with patch.object(store, "_save_doc", interrupt):
            result = await self.client.post("profile", headers=headers, json=update)
            self.assertEqual(result.status_code, 503)
        self.assertTrue((self.root / "objects" / new_id).exists())
        self.assertEqual((await self.client.get("asset/" + new_id, headers=headers)).status_code, 404)
        before = (await self.client.get("library", headers=headers)).json()
        self.assertEqual(before["revision"], 1)
        self.assertEqual(before["profiles"][0]["asset_id"], self.svg_id)
        self.assertEqual(before["profiles"][0]["w"], 30)
        retry = await self.client.post("profile", headers=headers, json=update)
        self.assertEqual(retry.status_code, 200)
        after = (await self.client.get("library", headers=headers)).json()
        self.assertEqual(after["revision"], 2)
        self.assertEqual(after["profiles"][0]["asset_id"], new_id)
        self.assertEqual(after["profiles"][0]["w"], 31)
        self.assertEqual(after["profiles"][0]["cad_xy"], [1.25, 2.75])
        self.assertEqual((await self.client.get("asset/" + self.svg_id, headers=headers)).status_code, 404)

    async def test_capacity_rejection_does_not_write_any_assets(self):
        headers = {"test-user": EDITOR, "X-Maimi-Heatsink": "1"}
        before = set((self.root / "objects").iterdir())
        with patch.dict(store.LIMITS, library=(self.root / "library.json").stat().st_size):
            result = await self.client.post("profile", headers=headers, json={
                "revision": 1, "profile": {"code": "B97004", "notes": ["x" * 400] * 10},
                "svg_text": "<svg/>",
            })
        self.assertEqual(result.status_code, 507)
        self.assertEqual(set((self.root / "objects").iterdir()), before)
        self.assertEqual(store._read_doc("assets")["revision"], 1)

    async def test_merge_patch_retains_fields_and_zero_or_false(self):
        headers = {"test-user": EDITOR, "X-Maimi-Heatsink": "1"}
        data = store._read_doc("library")
        row = data["profiles"][0]
        row.update(cell=[0, 1, 2, 3], ref_codes=["R-1"], area_conf="high", vendor_seq=9,
                   flags=["deprecated"], vendor_finish="anodized", meter_kg_m=1.5)
        write_ro(self.root / "library.json", data)
        result = await self.client.post("import", headers=headers, json={
            "revision": 1, "profiles": [{"code": "A97001", "flags": [], "cell": None, "vendor_finish": "  ",
                                          "wave_fin": "no", "has_fins": False, "vendor_seq": 0}]})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(store.snapshot().by_id[row["id"]], dict(row, wave_fin="no", has_fins=False, vendor_seq=0))

    async def test_merge_by_id_updates_derived_values_and_implicit_asset(self):
        data = store._read_doc("library")
        data["profiles"][0]["meter_kg_m"] = 0.351  # 130 mm2 at 2.7 g/cm3
        write_ro(self.root / "library.json", data)
        headers = {"test-user": EDITOR, "X-Maimi-Heatsink": "1"}
        result = await self.client.post("import", headers=headers, json={
            "revision": 1, "profiles": [{"id": "MXC-A97001", "w": "40", "area_mm2": 150}],
            "svg_map": {"MXC-A97001.svg": "<svg/>"}})
        self.assertEqual(result.status_code, 200)
        row = store.snapshot().by_id["MXC-A97001"]
        self.assertEqual((row["spec_w"], row["spec_h"], row["fill_ratio"]), (40, 30, 0.125))
        self.assertEqual(row["meter_kg_m"], 0.405)
        self.assertTrue(row["svg"].startswith("by-content/"))

    async def test_merge_invalid_number_and_replace_do_not_conflate_modes(self):
        headers = {"test-user": ADMIN1, "X-Maimi-Heatsink": "1"}
        bad = await self.client.post("import", headers=headers, json={
            "revision": 1, "profiles": [{"code": "A97001", "w": "bad"}]})
        self.assertEqual(bad.status_code, 400)
        result = await self.client.post("import", headers=headers, json={
            "revision": 1, "mode": "replace", "profiles": [{"code": "A97001", "w": 4}]})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(store.snapshot().profiles, [store.normalize_profile({"code": "A97001", "w": 4})])

    async def test_space_guard_includes_index_objects_and_metadata_before_writing(self):
        from types import SimpleNamespace
        headers = {"test-user": EDITOR, "X-Maimi-Heatsink": "1"}
        paths = [self.root / name for name in ("library.json", "assets.json")]
        before = [f.read_bytes() for f in paths]
        originals = set((self.root / "objects").iterdir())
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=10 * 1024**3 + 10)):
            for route, body in (("profile", {"profile": {"code": "B97011"}}),
                                ("import", {"svg_map": {"MXC-A97001.svg": "<svg/>"}})):
                result = await self.client.post(route, headers=headers, json={"revision": 1, **body})
                self.assertEqual(result.status_code, 507)
        self.assertEqual([f.read_bytes() for f in paths], before)
        self.assertEqual(set((self.root / "objects").iterdir()), originals)
