"""Offline role-assembly checks for both worker variants. No container or cluster access."""
import ast
from pathlib import Path
import runpy
import shutil
import tempfile
import unittest

from app.ew_access import SCOPES


class WorkerDelivery(unittest.TestCase):
    def test_common_overlay_has_new_imports_and_both_roles_reject_stale_files(self):
        worker = Path(__file__).resolve().parents[1] / "worker"
        build = worker / "alpha4"
        checks = runpy.run_path(str(build / "verify-role-files.py"))
        # Read the actual manifest without running package installation or UI build steps.
        stage = ast.parse((build / "stage.py").read_text(encoding="utf-8"))
        overlay = {path for stmt in stage.body
                   if isinstance(stmt, ast.For) and isinstance(stmt.target, ast.Name)
                   and stmt.target.id == "relative" for path in ast.literal_eval(stmt.iter)}
        common = ("dsh/toolkit/connector-failure.mjs", "dsh/toolkit/adapter/index.mjs",
                  "personal-cloud/official-search-provider.mjs", "personal-cloud/search-host.mjs",
                  "personal-cloud/search-loopback.mjs", "personal-cloud/search-permits.mjs")
        self.assertTrue(set(common) <= overlay)
        # The Dockerfile copies the outputs bridge for both roles after the overlay.
        shared = (*common, "personal-cloud/outputs-bridge.mjs")
        for role in ("chat","execution"):
            with self.subTest(role=role), tempfile.TemporaryDirectory() as temp:
                installed = Path(temp)
                inputs = checks["ROLE_FILES"][role]
                for target, source in inputs.items():
                    (installed/target).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(worker/source, installed/target)
                for path in shared:
                    (installed/path).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(worker/path, installed/path)
                shutil.copytree(worker/"dsh/toolkit/skills", installed/"dsh/toolkit/skills")
                expected = checks["source_digests"](worker, role)
                self.assertTrue({f"dsh/toolkit/skills/{name}/SKILL.md" for name in SCOPES} <= expected.keys())
                checks["verify"](installed, expected)
                for path in (*shared, "dsh/toolkit/skills/knowledge-authoring/SKILL.md"):
                    (installed/path).write_text("old fixture", encoding="utf8")
                    with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                        checks["verify"](installed, expected)
                    shutil.copyfile(worker/path, installed/path)
