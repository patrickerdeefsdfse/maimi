"""Guard the execution-only native Office overlay; the build fixture checks real documents."""
import hashlib
import os
from pathlib import Path
import runpy
import tempfile
import unittest

WORKER = Path(__file__).resolve().parents[1] / "worker"


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


class ExecutionOfficeTableTextTest(unittest.TestCase):
    def setUp(self):
        loaded = runpy.run_path(str(WORKER / "alpha4" / "office_table_text.py"))
        self.apply = loaded["patch_office_table_text"]
        self.transform = loaded["transform"]
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dsh = Path(tmp.name)
        self.folder = self.dsh / loaded["ROOT"]
        self.folder.mkdir(parents=True)
        # Small fragments stand in for the pinned release in this unit test only.
        # Use a fresh module namespace per test so production pins never change.
        self.original = {
            "index.js": (
                "\t\t\t\tawait runNative(native, resolvedOptions, {\n"
                "\t\t\t\t\tbytes: sourceBytes,\n"
                "\t\t\t\t\tformat: extension\n"
                "\t\t\t\t}, path, profile, result.fonts, result.substitutions, stopped, request);"
            ),
            "worker.js": (
                "for (const [name, data] of Object.entries(files)) {\n"
                'parser.on("opentag", (tag) => {\n'
                "codePoints: [...codePoints]\nfonts: fonts.files,"
            ),
        }
        self.patched = {}
        for name, source in self.original.items():
            (self.folder / name).write_bytes(source.encode())
            self.patched[name] = self.transform(name, source).encode()
            loaded["ORIGINAL"][name] = digest(source.encode())
            loaded["PATCHED"][name] = digest(self.patched[name])

    def test_compatibility_and_permissions(self):
        template = self.dsh / "untouched.js"
        os.link(self.folder / "index.js", template)
        self.apply(self.dsh)
        self.apply(self.dsh)
        for name, expected in self.patched.items():
            actual = self.folder / name
            self.assertEqual(actual.read_bytes(), expected)
            if os.name == "posix":
                self.assertEqual(actual.stat().st_mode & 0o777, 0o644)
        self.assertEqual(template.read_bytes(), self.original["index.js"].encode())

    def test_unknown_worker_rejected_before_any_replacement(self):
        path = self.folder / "worker.js"
        path.write_bytes(b"unreviewed")
        with self.assertRaises(ValueError):
            self.apply(self.dsh)
        self.assertEqual(path.read_bytes(), b"unreviewed")
        self.assertEqual((self.folder / "index.js").read_bytes(), self.original["index.js"].encode())

    def test_only_the_execution_role_is_patched(self):
        docker = (WORKER / "Dockerfile").read_text(encoding="utf8")
        execution = docker.split(" AS execution\n", 1)[1].split("\nFROM ", 1)[0]
        self.assertEqual(docker.count("alpha4/office_table_text.py"), 1)
        self.assertIn("alpha4/office_table_text.py /opt/dsh", execution)
        self.assertNotIn("alpha4/attachment_leaf.py", execution)
        self.assertIn(b'process.platform === "linux" && extension === "docx" && format === "txt" && result.hasWordTable',
                      self.patched["index.js"])


if __name__ == "__main__":
    unittest.main()