"""Offline smoke and negative tests, Python 3.11+."""
import hashlib
import tempfile
import unittest
from pathlib import Path

from verify_gateway_delta import verify


def digest(data):
    return hashlib.sha256(data).hexdigest()


class GatewayDelta(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.image = "example/gateway@sha256:" + digest(b"parent")
        names = ("app/alias.js", "app/site.js", "maimi_projects/code.py", "migrations/init.sql")
        parent = {name: digest(name.encode()) for name in names}
        self.parent = dict(image=self.image, hashes=parent, file_count=len(names))
        self.plan = dict(base=self.image, verified=4, preserved=3, candidate=5, changed={
            "app/site.js": dict(before=parent["app/site.js"], after=digest(b"next")),
            "app/new.js": dict(before=None, after=digest(b"added")),
        })
        for name in names:
            file = self.folder / name
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(b"next" if name == "app/site.js" else name.encode())
        (self.folder / "app/new.js").write_bytes(b"added")

    def verify(self):
        return verify(self.parent, self.plan, self.image, self.folder)

    def test_exact_overlay(self):
        self.assertEqual(self.verify(), dict(verified=True, files=5, changes=2))

    def test_different_parent_image(self):
        self.image += "1"
        with self.assertRaises(ValueError):
            self.verify()

    def test_incorrect_source_pin(self):
        self.plan["changed"]["app/site.js"]["before"] = digest(b"stale")
        with self.assertRaises(ValueError):
            self.verify()

    def test_missing_legacy_alias(self):
        (self.folder / "app/alias.js").unlink()
        with self.assertRaises(ValueError):
            self.verify()

    def test_changed_bytes(self):
        (self.folder / "app/site.js").write_bytes(b"unknown")
        with self.assertRaises(ValueError):
            self.verify()

    def test_unapproved_extra(self):
        (self.folder / "app/stray.js").touch()
        with self.assertRaises(ValueError):
            self.verify()


if __name__ == "__main__":
    unittest.main()
