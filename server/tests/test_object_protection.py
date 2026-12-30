"""Synthetic offline storage checks. No network, production data or credentials."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


MODULE = Path(__file__).resolve().parents[2] / "deploy/maintenance/maimi_object_protection.py"
SPEC = importlib.util.spec_from_file_location("object_protection", MODULE)
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


class CapacityTests(unittest.TestCase):
    def alerts(self, **options):
        sample = dict(schema="maimi-production-nas-sample/v1", role="A2", status="observed",
                      environment="PRODUCTION", sampled_at=500, host_mount_rw=True, fstype="nfs",
                      source="example.invalid:/sample", mount="/data/maimi-production/nas",
                      total_bytes=200 * probe.GIB, available_bytes=180 * probe.GIB,
                      managed_budget_bytes=100 * probe.GIB, minimum_free_bytes=10 * probe.GIB,
                      inodes_total=1000, inodes_available=900, export_quota_verified=True)
        sample.update(options)
        result = probe.assess(sample, "A2", "example.invalid:/sample", now=501)
        self.assertNotIn("example.invalid", json.dumps(result))
        return {a["code"]: a["severity"] for a in result["alerts"]}

    def test_fresh_sample_and_unknown_quota(self):
        self.assertEqual(self.alerts(), {})
        self.assertEqual(self.alerts(export_quota_verified=False), {"NAS_QUOTA_UNVERIFIED": "warning"})

    def test_capacity_and_budget_thresholds_are_distinct(self):
        self.assertEqual(self.alerts(available_bytes=120 * probe.GIB), {"NAS_MANAGED_BUDGET": "warning"})
        self.assertEqual(self.alerts(available_bytes=110 * probe.GIB), {"NAS_MANAGED_BUDGET": "critical"})
        self.assertEqual(self.alerts(available_bytes=40 * probe.GIB)["NAS_CAPACITY"], "warning")
        self.assertEqual(self.alerts(available_bytes=20 * probe.GIB)["NAS_CAPACITY"], "critical")
        self.assertEqual(self.alerts(total_bytes=12 * probe.GIB, available_bytes=9 * probe.GIB),
                         {"NAS_CAPACITY": "critical"})

    def test_invalid_samples_never_report_healthy(self):
        for kwargs in ({"total_bytes": 0}, {"available_bytes": -1}, {"managed_budget_bytes": True},
                       {"sampled_at": 100}, {"sampled_at": 502}, {"role": "A1"}, {"host_mount_rw": False},
                       {"source": "other.invalid:/sample"}, {"fstype": "ext4"}):
            self.assertIn("critical", self.alerts(**kwargs).values())

    def test_inode_unknown_and_thresholds(self):
        self.assertEqual(self.alerts(inodes_total=0), {"NAS_INODES_UNKNOWN": "warning"})
        self.assertEqual(self.alerts(inodes_available=200), {"NAS_INODES": "warning"})
        self.assertEqual(self.alerts(inodes_available=100), {"NAS_INODES": "critical"})


class RestoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.src, self.restored = base / "snapshot", base / "restored"
        for root in (self.src, self.restored):
            for folder in (*probe.REQUIRED, ".hr-updates-v1", "additional"):
                (root / folder).mkdir(parents=True)
                (root / folder / "fixture.bin").write_bytes(b"synthetic")
        self.expected = probe.inventory(self.src)

    def test_full_tree_including_additional_areas(self):
        receipt = probe.verify(self.restored, self.expected)
        self.assertTrue(receipt["restore_match"])
        self.assertNotIn("fixture.bin", json.dumps(receipt))
        (self.restored / "additional" / "empty").mkdir()
        self.assertFalse(probe.verify(self.restored, self.expected)["restore_match"])

    def test_same_size_content_change(self):
        (self.restored / ".hr-updates-v1" / "fixture.bin").write_bytes(b"synthetiC")
        self.assertFalse(probe.verify(self.restored, self.expected)["restore_match"])

    def test_missing_area_rejected(self):
        (self.restored / ".heatsink-v1" / "fixture.bin").unlink()
        with self.assertRaises(ValueError):
            probe.inventory(self.restored)

    def test_extra_and_renamed_files(self):
        new = self.restored / "additional" / "renamed.bin"
        new.write_bytes(b"synthetic")
        self.assertFalse(probe.verify(self.restored, self.expected)["restore_match"])
        new.with_name("fixture.bin").unlink()
        self.assertFalse(probe.verify(self.restored, self.expected)["restore_match"])
