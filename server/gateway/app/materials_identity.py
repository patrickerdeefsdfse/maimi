"""Authorize the materials library from a current server-side membership source.

The platform middleware authenticates the browser first. Recheck on every
operation including downloads. Never serialize Member or log its grant set.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import stat
import time

from fastapi import HTTPException, Request

from .iam_directory import DirectoryError, JsonDirectoryStore


ROSTER = Path("/mnt/maimi-objects/.materials-access/members.json")
DEPARTMENT = "材料部品部"
_EMPLOYEE = re.compile(r"M[0-9]{8}")
_MAX_BYTES = 256 * 1024


@dataclass(frozen=True)
class Member:
    user: str
    members: frozenset[str] = field(repr=False)


def _error(status: int) -> HTTPException:
    return HTTPException(status, {
        401: "materials_login_required",
        403: "materials_forbidden",
        503: "materials_access_unavailable",
    }[status], headers={"Cache-Control": "private, no-store"})


def _unique_object(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _roster_members() -> frozenset[str]:
    # Only SSO username mode uses the operator-managed, expiring roster. No
    # user-controlled directory, upload data or filename participates in grants.
    if ROSTER.resolve(strict=True) != ROSTER:
        raise ValueError
    parent = ROSTER.parent.stat()
    if os.name == "posix" and (parent.st_uid != os.geteuid()
                               or stat.S_IMODE(parent.st_mode) != 0o700):
        raise ValueError
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(ROSTER, flags | getattr(os, "O_BINARY", 0)), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_BYTES:
            raise ValueError
        if os.name == "posix" and (info.st_uid != os.geteuid()
                                   or stat.S_IMODE(info.st_mode) not in {0o400, 0o600}):
            raise ValueError
        data = stream.read(_MAX_BYTES + 1)
        if len(data) != info.st_size:
            raise ValueError
    doc = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
    if (not isinstance(doc, dict) or set(doc) != {"version", "department", "expires_at", "members"}
            or type(doc["version"]) is not int or doc["version"] != 1
            or doc["department"] != DEPARTMENT
            or type(doc["expires_at"]) is not int or doc["expires_at"] <= time.time()
            or not isinstance(doc["members"], list)
            or any(not isinstance(n, str) or not _EMPLOYEE.fullmatch(n) for n in doc["members"])):
        raise ValueError
    members = frozenset(doc["members"])
    if len(members) != len(doc["members"]):
        raise ValueError
    return members


def _directory_members(user: str, account: str) -> frozenset[str]:
    # Use the same freshness and schema checks as IAM, with no roster fallback.
    path = os.environ["IAM_DIRECTORY_SNAPSHOT_FILE"]
    age = int(os.getenv("IAM_DIRECTORY_SNAPSHOT_MAX_AGE_SECONDS", "300"))
    snapshot = JsonDirectoryStore(path).load(max_age_seconds=age)
    roots = []
    children = defaultdict(list)
    for org in snapshot["organizations"]:
        if org["active"]:
            if org.get("name") == DEPARTMENT:
                roots.append(org["code"])
            children[org.get("parent_code")].append(org["code"])
    if len(roots) != 1:
        raise ValueError
    codes = set()
    while roots:
        code = roots.pop()
        if code in codes:
            raise ValueError
        codes.add(code)
        roots.extend(children.get(code, ()))

    # Grant by employee only when a single active IAM account owns that ID.
    active = [row for row in snapshot["accounts"] if row["active"]]
    counts = Counter(row["user_no"] for row in active)
    if not any(row["user_no"] == user and row["account_no"] == account for row in active):
        raise _error(403)
    return frozenset(row["user_no"] for row in active
                     if counts[row["user_no"]] == 1 and _EMPLOYEE.fullmatch(row["user_no"])
                     and not codes.isdisjoint(row["organization_codes"]))


def require_member(request: Request) -> Member:
    """Synchronous dependency. Call on a worker thread when using async routes."""
    actor = getattr(request.state, "user", None)
    if not isinstance(actor, dict):
        raise _error(401)
    user, account = actor.get("user_no"), actor.get("account_no")
    if (os.getenv("AUTH_MODE", "iam_direct").lower() != "iam_direct"
            or actor.get("auth_provider") != "iam_direct"
            or getattr(request.state, "trusted_actor", None) is not None
            or not isinstance(user, str) or not _EMPLOYEE.fullmatch(user)
            or not isinstance(account, str) or not account):
        raise _error(403)
    mode = os.getenv("IAM_IDENTITY_MODE", "directory")
    try:
        if mode == "sso_tokenkey":
            if account != user:
                raise _error(403)
            members = _roster_members()
        elif mode == "directory":
            members = _directory_members(user, account)
        else:
            raise _error(503)
    except (DirectoryError, KeyError, OSError, RuntimeError, TypeError, ValueError, OverflowError):
        raise _error(503) from None
    if user not in members:
        raise _error(403)
    return Member(user, members)
