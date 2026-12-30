"""Synthetic authorization checks. No real employee, roster or IAM services."""
import json
import os
from pathlib import Path
import tempfile
import time
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException, Request

from app import materials_identity as auth


FIRST, SECOND, THIRD = "M90000001", "M90000002", "M91000001"


def request(user=FIRST, account=None):
    req = Request(dict(type="http", method="GET", path="/maimi/ai/materials/",
                       headers=[], query_string=b""))
    req.state.user = dict(user_no=user, account_no=user if account is None else account,
                          auth_provider="iam_direct")
    return req


def department(code, name="other", parent="", active=True):
    return dict(code=code, name=name, parent_code=parent, active=active)


def employee(user, *codes, active=True):
    return dict(user_no=user, account_no="account-" + user, active=active,
                organization_codes=list(codes), display_name="")


class MaterialsIdentity(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name).resolve()
        base.chmod(0o700)
        self.file = base / "members.json"
        self.directory = base / "snapshot.json"
        self.roster = dict(version=1, department="材料部品部", expires_at=int(time.time()) + 900,
                           members=[FIRST, SECOND])
        self.snapshot = dict(
            schema_version=1, generation="17b59a32-0c15-4cc8-bd73-a55e43500000",
            fetched_at=int(time.time()),
            organizations=[department("D", "材料部品部"), department("B", parent="D"),
                           department("A", parent="B"), department("C", "材料部品部支持")],
            accounts=[employee(FIRST, "C", "A"), employee(SECOND, "D"), employee(THIRD, "C")])
        env = patch.dict(os.environ, {"AUTH_MODE": "iam_direct", "IAM_IDENTITY_MODE": "sso_tokenkey",
            "IAM_DIRECTORY_SNAPSHOT_FILE": str(self.directory),
            "IAM_DIRECTORY_SNAPSHOT_MAX_AGE_SECONDS": "300"})
        env.start()
        self.addCleanup(env.stop)
        path = patch.object(auth, "ROSTER", self.file)
        path.start()
        self.addCleanup(path.stop)
        self.publish()

    def publish(self, raw=None):
        self.file.write_bytes(raw if raw is not None else json.dumps(self.roster).encode())
        self.file.chmod(0o600)

    def sync(self):
        os.environ["IAM_IDENTITY_MODE"] = "directory"
        self.directory.write_bytes(json.dumps(self.snapshot).encode())

    def denied(self, req, status=403):
        with self.assertRaises(HTTPException) as caught:
            auth.require_member(req)
        self.assertEqual(status, caught.exception.status_code)
        self.assertIn("no-store", caught.exception.headers["Cache-Control"])
        self.assertNotIn(FIRST, caught.exception.detail)

    def test_sso_revocation_and_exact_user(self):
        req = request()
        self.assertEqual(auth.require_member(req), auth.Member(FIRST, frozenset({FIRST, SECOND})))
        self.denied(request(THIRD))
        self.denied(request(FIRST.lower()))
        self.denied(request(FIRST, SECOND))
        self.roster["members"] = [SECOND]
        self.publish()
        self.denied(req)

    def test_no_actor_or_non_browser_iam(self):
        req = request()
        req.state.user = None
        self.denied(req, 401)
        req = request()
        req.state.trusted_actor = object()
        self.denied(req)
        req = request()
        req.state.user["auth_provider"] = "legacy"
        self.denied(req)
        os.environ["AUTH_MODE"] = "legacy"
        self.denied(request())

    def test_missing_roster_and_unknown_mode(self):
        os.environ["IAM_IDENTITY_MODE"] = "unknown"
        self.denied(request(), 503)
        os.environ["IAM_IDENTITY_MODE"] = "sso_tokenkey"
        self.file.unlink()
        self.denied(request(), 503)

    def test_invalid_roster_values(self):
        for changed in [dict(version=True), dict(expires_at=0), dict(department="材料部品部支持"),
                        dict(members=[FIRST, FIRST]), dict(members=[FIRST, "*"]),
                        dict(members=[FIRST, False]), dict(extra=0), dict(members=FIRST)]:
            with self.subTest(change=list(changed)):
                self.publish(json.dumps({**self.roster, **changed}).encode())
                self.denied(request(), 503)

    def test_duplicate_keys_malformed_or_oversized_roster(self):
        for raw in [b'{"version":1,' + json.dumps(self.roster).encode()[1:], b'{',
                    json.dumps(self.roster).encode() + b' ' * (256 * 1024)]:
            self.publish(raw)
            self.denied(request(), 503)

    def test_reject_uncontrolled_roster(self):
        if os.name == "posix":
            self.file.chmod(0o640)
            self.denied(request(), 503)
            self.file.chmod(0o600)
            self.file.parent.chmod(0o770)
            self.denied(request(), 503)
            self.file.parent.chmod(0o700)
        self.file.unlink()
        self.file.mkdir()
        self.denied(request(), 503)

    def test_directory_accepts_exact_department_and_descendants(self):
        self.sync()
        actor = auth.require_member(request(FIRST, "account-" + FIRST))
        self.assertEqual(actor.members, frozenset({FIRST, SECOND}))
        self.denied(request(THIRD, "account-" + THIRD))
        self.denied(request(FIRST, "account-" + SECOND))

    def test_directory_ignores_inactive_account_and_subtree(self):
        self.snapshot["accounts"][1]["active"] = False
        self.snapshot["organizations"][1]["active"] = False
        self.sync()
        for user in (FIRST, SECOND):
            self.denied(request(user, "account-" + user))

    def test_directory_requires_unique_account_per_employee(self):
        self.snapshot["accounts"].append(dict(employee(FIRST, "C"), account_no="duplicate"))
        self.sync()
        self.denied(request(FIRST, "account-" + FIRST))

    def test_directory_no_roster_fallback_on_stale_missing_or_invalid_directory(self):
        self.snapshot["fetched_at"] -= 600
        self.sync()
        req = request(FIRST, "account-" + FIRST)
        self.denied(req, 503)
        self.directory.unlink()
        self.denied(req, 503)
        os.environ.pop("IAM_DIRECTORY_SNAPSHOT_FILE")
        self.denied(req, 503)

    def test_directory_cycle_and_ambiguous_name(self):
        req = request(FIRST, "account-" + FIRST)
        self.snapshot["organizations"][0]["parent_code"] = "A"
        self.sync()
        self.denied(req, 503)
        self.snapshot["organizations"][0]["parent_code"] = ""
        self.snapshot["organizations"].append(department("E", "材料部品部"))
        self.sync()
        self.denied(req, 503)
