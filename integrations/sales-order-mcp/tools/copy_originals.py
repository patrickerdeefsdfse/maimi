"""Copy immutable originals between two exclusive volumes; print only totals.

Run after stopping the source order service, with its volume mounted read-only.
An interrupted copy can be safely resumed. A different existing file fails verification.
"""
import argparse
import hashlib
import json
import os
import stat
from pathlib import Path


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def inventory(root, *, exclude_staging=False):
    files = {}
    for folder, directories, names in os.walk(root, followlinks=False):
        if exclude_staging and Path(folder) == root and ".order-copy-staging" in directories:
            directories.remove(".order-copy-staging")
        for name in directories:
            if not stat.S_ISDIR((Path(folder) / name).lstat().st_mode):
                raise ValueError("Unexpected directory entry in originals volume")
        for name in names:
            path = Path(folder) / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Unexpected file type in originals volume")
            files[path.relative_to(root)] = (info.st_size, checksum(path))
    return files


def transfer(source, target, *, verify_only=False):
    for root in (source, target):
        if root.is_symlink() or not root.is_dir():
            raise ValueError("Expected an originals directory")
    source, target = source.resolve(), target.resolve()
    if source == target or source in target.parents or target in source.parents:
        raise ValueError("Independent source and destination required")
    expected = inventory(source)
    staging_dir = target / ".order-copy-staging"
    if any(path.parts[0] == staging_dir.name for path in expected):
        raise ValueError("Source uses the migration staging name")
    if staging_dir.is_symlink() or (staging_dir.exists() and not staging_dir.is_dir()):
        raise ValueError("Unexpected staging directory")
    existing = inventory(target, exclude_staging=True)
    if not existing.keys() <= expected.keys() or any(expected[path] != value for path, value in existing.items()):
        raise ValueError("Destination differs from source")
    if not verify_only:
        staging_dir.mkdir(mode=0o700, exist_ok=True)
        for path in sorted(expected.keys() - existing.keys()):
            dest = target / path
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            staging = staging_dir / hashlib.sha256(os.fsencode(path)).hexdigest()
            fd = os.open(staging, os.O_CREAT | os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            try:
                with (source / path).open("rb") as src, os.fdopen(fd, "wb") as out:
                    while chunk := src.read(1024**2):
                        out.write(chunk)
                    out.flush()
                    os.fsync(out.fileno())
                if checksum(Path(staging)) != expected[path][1]:
                    raise ValueError("Source changed during copy")
                os.link(staging, dest)
            finally:
                staging.unlink(missing_ok=True)
        # The service remains offline while the copy runs. Remove a completed copy's
        # stale temporary link if the prior process stopped between link() and unlink().
        for path in expected:
            (staging_dir / hashlib.sha256(os.fsencode(path)).hexdigest()).unlink(missing_ok=True)
        staging_dir.rmdir()
    if inventory(target) != expected:
        raise ValueError("Originals verification failed")
    return {"files": len(expected), "bytes": sum(size for size, _ in expected.values())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps(transfer(args.source, args.target, verify_only=args.verify_only)))
