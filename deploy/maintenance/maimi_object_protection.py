"""Read-only NAS sample checks and isolated object restore drill, Python 3.10+."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import time


GIB = 1 << 30
ROLES = ("A1", "A2", "C")
REQUIRED = (".hr-authorized-v1", ".hr-access-v1", ".ce-board-v1",
            ".maimi-library-v1", ".materials-access", ".heatsink-v1")
LIVE = (Path("/mnt/maimi-objects"), Path("/data/maimi-production/nas"))


def assess(row, role, source, now=None):
    """Evaluate the local v1 collector output without opening the NFS mount."""
    now = time.time() if now is None else now
    if role not in ROLES or not source:
        raise ValueError("role and expected export required")
    alerts = []
    result = dict(alerts=alerts, quota_verified=False)

    def add(code, severity="critical"):
        alerts.append(dict(code=code, scope=role, severity=severity))

    def pressure(code, used, total, emergency=False):
        if emergency or used * 10 >= total * 9:
            add(code)
        elif used * 10 >= total * 8:
            add(code, "warning")

    if (not isinstance(row, dict) or row.get("schema") != "maimi-production-nas-sample/v1"
            or row.get("environment") != "PRODUCTION" or row.get("role") != role
            or row.get("status") != "observed" or row.get("host_mount_rw") is not True
            or row.get("fstype") not in ("nfs", "nfs4") or row.get("mount") != LIVE[1].as_posix()):
        add("NAS_MOUNT_UNAVAILABLE")
        return result
    sampled = row.get("sampled_at")
    if type(sampled) not in (int, float) or not math.isfinite(sampled) or not 0 <= now - sampled <= 120:
        add("COLLECTOR_STALE")
        return result
    if row.get("source") != source:
        add("NAS_SOURCE_MISMATCH")
        return result
    total, free = row.get("total_bytes"), row.get("available_bytes")
    budget, floor = row.get("managed_budget_bytes"), row.get("minimum_free_bytes")
    if (any(type(v) is not int or v < 0 for v in (total, free, budget, floor))
            or not total or free > total or not budget):
        add("STORAGE_METRICS_UNAVAILABLE")
        return result
    used = total - free
    pressure("NAS_CAPACITY", used, total, free < max(10 * GIB, floor))
    # Export usage is conservative if other applications share the export.
    pressure("NAS_MANAGED_BUDGET", used, budget)
    result.update(total_bytes=total, available_bytes=free, used_bytes=used,
                  managed_budget_bytes=budget, quota_verified=row.get("export_quota_verified") is True)
    if not result["quota_verified"]:
        add("NAS_QUOTA_UNVERIFIED", "warning")
    count, spare = row.get("inodes_total"), row.get("inodes_available")
    if type(count) is int and type(spare) is int and 0 <= spare <= count and count > 0:
        pressure("NAS_INODES", count - spare, count)
    else:
        add("NAS_INODES_UNKNOWN", "warning")
    return result


def _stamp(s):
    # Windows lstat and fstat may report different notions of ctime.
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_mode,
            s.st_ctime_ns if os.name == "posix" else None)


def inventory(path):
    """Digest an offline read-only export. Output never includes object paths."""
    if Path(path).is_symlink():
        raise ValueError("unexpected link")
    root = Path(path).resolve(strict=True)
    if root.parent == root or any(root == live or live in root.parents for live in LIVE):
        raise ValueError("live mount or filesystem root")
    base = root.lstat()
    if not stat.S_ISDIR(base.st_mode):
        raise ValueError("directory required")
    digest = hashlib.sha256(b"maimi-object-tree/v1\n")
    dirs, files, size = 0, 0, 0
    covered = set()

    def visit(entry, before):
        nonlocal dirs, files, size
        if (before.st_dev != base.st_dev or stat.S_ISLNK(before.st_mode)
                or getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("unexpected link or filesystem")
        key = entry.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(key).to_bytes(8, "big") + key)
        if stat.S_ISDIR(before.st_mode):
            dirs += 1
            digest.update(b"d")
            for child in sorted(entry.iterdir(), key=lambda p: p.name):
                visit(child, child.lstat())
        elif stat.S_ISREG(before.st_mode):
            with open(entry, "rb", opener=lambda p, flags: os.open(p, flags | getattr(os, "O_NOFOLLOW", 0))) as f:
                if _stamp(os.fstat(f.fileno())) != _stamp(before):
                    raise ValueError("source changed")
                content = hashlib.sha256()
                while block := f.read(1024 * 1024):
                    content.update(block)
                if f.tell() != before.st_size or _stamp(os.fstat(f.fileno())) != _stamp(before):
                    raise ValueError("source changed")
            digest.update(b"f" + before.st_size.to_bytes(8, "big") + content.digest())
            files += 1
            size += before.st_size
            if before.st_size > 0 and b"/" in key:
                top = entry.relative_to(root).parts[0]
                if top in REQUIRED:
                    covered.add(top)
        else:
            raise ValueError("unexpected special file")
        if _stamp(entry.lstat()) != _stamp(before):
            raise ValueError("source changed")

    visit(root, base)
    if covered != set(REQUIRED):
        raise ValueError("missing application data")
    return dict(schema="maimi-object-tree/v1", sha256=digest.hexdigest(), directories=dirs,
                files=files, bytes=size, required_areas=len(covered))


def verify(restored, expected):
    """Compare an independent restored tree with the approved snapshot inventory."""
    result = inventory(restored)
    return dict(restore_match=result == expected, **result)


def _receipt(path):
    with path.open("rb") as f:
        data = f.read(65537)
    if len(data) > 65536:
        raise ValueError("oversized receipt")
    return json.loads(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    cap = commands.add_parser("capacity")
    cap.add_argument("sample", type=Path)
    cap.add_argument("--role", choices=ROLES, required=True)
    commands.add_parser("inventory").add_argument("snapshot", type=Path)
    check = commands.add_parser("verify")
    check.add_argument("restored", type=Path)
    check.add_argument("--expected", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "capacity":
            result = assess(_receipt(args.sample), args.role, os.environ.get("MAIMI_EXPECTED_NAS_SOURCE"))
            code = max((2 if a["severity"] == "critical" else 1 for a in result["alerts"]), default=0)
        elif args.action == "inventory":
            result, code = inventory(args.snapshot), 0
        else:
            result = verify(args.restored, _receipt(args.expected))
            code = 0 if result["restore_match"] else 2
    except (OSError, ValueError, RuntimeError, OverflowError):
        result, code = dict(check=args.action, status="unverified"), 2
    print(json.dumps(result, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
