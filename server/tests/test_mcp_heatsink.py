"""Read-only MCP tests for the heatsink profile library. Synthetic data only."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException

from app import heatsink_store as store, mcp_heatsink as mcp


ADMIN, VIEWER, OUTSIDER = (f"M{n:08d}" for n in range(99000001, 99000004))
ORIGIN = "https://heatsink.example.invalid"


def write_ro(path: Path, data: dict) -> None:
    path.write_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"))
    path.chmod(0o400)


class HeatsinkMCPTests(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        root = base / "heatsink"
        (root / "objects").mkdir(parents=True, mode=0o700)
        root.chmod(0o700)
        self.enterContext(patch.dict(os.environ, {
            "MAIMI_DEPLOYMENT_MODE": "production-ha",
            "AUTH_MODE": "iam_direct",
            "IAM_IDENTITY_MODE": "sso_tokenkey",
            "IAM_PUBLIC_ORIGIN": ORIGIN,
        }))
        self.enterContext(patch.object(store, "ROOT", root))
        self.enterContext(patch.object(store, "_snap", None))
        write_ro(root / "admins.json", {"admins": [ADMIN]})
        write_ro(root / "access.json", {
            "version": 1, "revision": 1,
            "users": {VIEWER: {"role": "read", "disabled": False, "note": ""}},
        })
        write_ro(root / "assets.json", {"version": 1, "revision": 1, "files": {}})
        profiles = [
            store.normalize_profile({
                "id": "MXC-A970011", "code": "MXC-A970011", "w": 30, "h": 30, "area_mm2": 130,
                "meter_kg_m": 0.35, "fin_thickness_mm": 1.1, "base_thickness_mm": 2.1,
                "wave_fin": "yes", "wave_fin_source": "note", "form_group": "常规均衡截面类",
                "models": ["DEMO-REF-77777777"], "notes": ["示例说明"], "cad_xy": [1.25, 2.75],
            }),
            store.normalize_profile({
                "id": "MXC-B97003", "code": "MXC-B97003", "w": 40, "h": 30, "area_mm2": 160,
                "meter_kg_m": 0.432, "fin_thickness_mm": 1.4, "base_thickness_mm": 2.2,
                "wave_fin": "no", "wave_fin_source": "geometry", "form_group": "宽扁鳍片类",
            }),
            store.normalize_profile({
                "id": "DEMO-001", "code": "DEMO-001", "manufacturer": "示例厂家甲", "source_type": "vendor",
                "vendor_series": "示例系列", "w": 31, "h": 30, "area_mm2": 140, "meter_kg_m": 0.378,
                "wave_fin": "unknown", "wave_fin_source": "vendor_no_mark", "form_group": "常规均衡截面类",
            }),
        ]
        meta, summary = store.rebuild_meta_and_summary({"name": "麦格米特散热器型材库"}, profiles)
        write_ro(root / "library.json", {
            "version": 1, "revision": 1, "meta": meta, "profiles": profiles,
            "rivets": {
                "cylinder": [{"code": "DEMO-REF-77777777", "name": "Ø1.5 铆脚", "A": "1.5", "B": "3", "C": "2", "D": "1", "L": "6"}],
                "common_notes": ["共性铆接说明"], "source_region_hint": "原图右侧", "sheet_images": [],
            },
            "summary": summary,
        })

    def test_access_control(self):
        mcp.check_access(ADMIN)
        mcp.check_access(VIEWER)
        with self.assertRaises(HTTPException) as ctx:
            mcp.check_access(OUTSIDER)
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual([t["name"] for t in mcp.TOOLS],
                         ["heatsink_summary", "heatsink_match", "heatsink_search", "heatsink_detail", "heatsink_rivets"])
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in mcp.TOOLS))

    def test_summary_search_match_detail_and_rivets(self):
        s = mcp.call(VIEWER, "heatsink_summary", {})
        self.assertEqual(s["meta"]["record_count"], 3)
        self.assertEqual(s["url"], ORIGIN + "/maimi/ai/heatsink/")

        m = mcp.call(VIEWER, "heatsink_match", {"length_mm": 100, "width_mm": 30, "height_mm": 30, "weight": 35, "limit": 5})
        self.assertEqual(m["items"][0]["code"], "MXC-A970011")
        self.assertGreater(m["items"][0]["score"], 95)
        self.assertEqual(m["items"][1]["code"], "DEMO-001")

        # Hard geometric filter drops profiles missing fin_thickness_mm (DEMO-001)
        m_geo = mcp.call(VIEWER, "heatsink_match", {"width_mm": 30, "height_mm": 30, "fin_thickness_mm": 1.1, "fin_tolerance_pct": 10})
        self.assertEqual([x["code"] for x in m_geo["items"]], ["MXC-A970011"])

        sr = mcp.call(VIEWER, "heatsink_search", {"keyword": "B97003"})
        self.assertEqual([x["code"] for x in sr["items"]], ["MXC-B97003"])

        sr_dim = mcp.call(VIEWER, "heatsink_search", {"keyword": "30*40"})
        self.assertEqual([x["code"] for x in sr_dim["items"]], ["MXC-B97003"])

        det = mcp.call(VIEWER, "heatsink_detail", {"code_or_id": "A970011"})
        self.assertEqual(det["matches"][0]["code"], "MXC-A970011")
        self.assertEqual(det["matches"][0]["cad_zoom_command"], "Z C 1.25,2.75 160")

        rv = mcp.call(VIEWER, "heatsink_rivets", {"keyword": "DEMO-REF-7777"})
        self.assertEqual(rv["total"], 1)
        self.assertEqual(rv["cylinder"][0]["code"], "DEMO-REF-77777777")

    def test_validation_rejects_bad_arguments(self):
        with self.assertRaises(HTTPException) as ctx:
            mcp.call(VIEWER, "heatsink_match", {})
        self.assertEqual(ctx.exception.status_code, 400)
        with self.assertRaises(HTTPException) as ctx2:
            mcp.call(VIEWER, "heatsink_detail", {"code_or_id": "DOES-NOT-EXIST"})
        self.assertEqual(ctx2.exception.status_code, 404)

    def test_duplicate_code_with_id_collision_and_explicit_record_links(self):
        store.import_batch({"user": ADMIN, "edit": True}, {
            "revision": 1,
            "profiles": [{"code": "A970011", "id": "MXC-A970011#2", "w": 40, "h": 15}],
        })
        detail = mcp.call(VIEWER, "heatsink_detail", {"code_or_id": "MXC-A970011"})
        self.assertTrue(detail["requires_selection"])
        self.assertEqual(detail["total"], 2)
        self.assertTrue(detail["url"].endswith("#code=MXC-A970011"))
        self.assertTrue(detail["matches"][1]["web_url"].endswith("#id=MXC-A970011%232"))
        exact = mcp.call(VIEWER, "heatsink_detail", {"code_or_id": "id:MXC-A970011"})
        self.assertFalse(exact["requires_selection"])
        self.assertEqual(exact["url"], detail["matches"][0]["web_url"])
        self.assertEqual(exact["matches"][0]["w_mm"], 30)
        by_id = mcp.call(VIEWER, "heatsink_detail", {"code_or_id": "MXC-A970011#2"})
        self.assertEqual(by_id["matches"][0]["w_mm"], 40)
        self.assertEqual(by_id["url"], detail["matches"][1]["web_url"])
        results = mcp.call(VIEWER, "heatsink_search", {"keyword": "A970011"})
        self.assertEqual(len({p["web_url"] for p in results["items"]}), 2)
        with self.assertRaises(HTTPException) as ctx:
            mcp.call(VIEWER, "heatsink_detail", {"code_or_id": "id:MXC-A97001"})
        self.assertEqual(ctx.exception.status_code, 404)
