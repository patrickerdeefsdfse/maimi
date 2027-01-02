"""Reconstruct the worker copy plan offline and run the image's own checksum gate."""
import ast
from pathlib import Path, PurePosixPath
import runpy
import shlex
import shutil
import tempfile
import unittest


WORKER = Path(__file__).resolve().parents[1] / "worker"
BUILD = WORKER / "alpha4"
BRIDGES = ("personal-cloud/attachment-bridge.mjs", "personal-cloud/task-control-plugin.mjs")
ENTRY = "personal-cloud/worker.mjs"
LISTENER = "personal-cloud/startup-listener.mjs"


def common_overlay():
    stage = ast.parse((BUILD / "stage.py").read_text(encoding="utf-8"))
    return {path: path for stmt in stage.body if isinstance(stmt, ast.For)
            and isinstance(stmt.target, ast.Name) and stmt.target.id == "relative"
            for path in ast.literal_eval(stmt.iter)}


def role_copies(role):
    # Only consider files the stage copies before verifying this role. Do not
    # populate the image from the expected hashes or an omitted COPY would pass.
    name = "alpha-chat-base" if role == "chat" else "execution"
    active = False
    copies = {}
    for line in (WORKER / "Dockerfile").read_text(encoding="utf-8").splitlines():
        if line.startswith("FROM "):
            active = line.split()[-1] == name
        if not active:
            continue
        if f"/alpha4/verify-role-files.py {role}" in line:
            return copies
        if not line.startswith("COPY "):
            continue
        args = shlex.split(line)[1:]
        if "--from=alpha-native" in args and args[-2:] == ["/tmp/alpha/overlay/opt/", "/opt/"]:
            copies.update(common_overlay())
        elif not any(arg.startswith("--from=") for arg in args):
            target = args[-1].removeprefix("/opt/")
            for source in args[:-1]:
                if not source.startswith("--"):
                    dest = target + PurePosixPath(source).name if target.endswith("/") else target
                    copies[dest] = source
    raise AssertionError(f"Missing role verification in {name}")


class WorkerOverlayDelivery(unittest.TestCase):
    def test_both_images_replace_inherited_modules_and_verify_their_entry_points(self):
        checks = runpy.run_path(str(BUILD / "verify-role-files.py"))
        for role in ("chat", "execution"):
            with self.subTest(role=role), tempfile.TemporaryDirectory() as root:
                installed = Path(root)
                copies = role_copies(role)
                expected = checks["source_digests"](WORKER, role)
                self.assertEqual(copies[ENTRY], ENTRY if role == "chat" else "execution-overrides/" + ENTRY)
                required = (*BRIDGES, ENTRY, LISTENER) if role == "chat" else (*BRIDGES, ENTRY)
                for name in required:
                    self.assertIn(name, expected)
                    if name != ENTRY:
                        self.assertEqual(copies[name], name)
                for target, source in copies.items():
                    (installed / target).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(WORKER / source, installed / target)
                shutil.copytree(WORKER / "dsh/toolkit/skills", installed / "dsh/toolkit/skills")
                checks["verify"](installed, expected)
                for name in required:
                    with self.subTest(stale=name):
                        (installed / name).write_bytes(b"stale parent")
                        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                            checks["verify"](installed, expected)
                        shutil.copyfile(WORKER / copies[name], installed / name)
