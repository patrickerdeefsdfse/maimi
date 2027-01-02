"""Compare a frozen gateway file tree with a trusted image inventory and approved delta.

Input manifests stay with the release operator. No registry or cluster access.
Run before packaging. Validate the independently obtained parent image digest,
every existing file and the exact set of expected runtime files, including aliases.
"""
import argparse
from hashlib import file_digest
import json
from pathlib import Path
import re
import stat

RUNTIME = ("app", "maimi_projects", "migrations")


def require(value):
    if not value:
        raise ValueError("Gateway inventory mismatch")


def unique(items):
    result = dict(items)
    require(len(result) == len(items))
    return result


def verify(parent, plan, parent_image, directory):
    require(parent_image == parent["image"] == plan["base"])
    require(re.fullmatch(r"[^\s@]+@sha256:[0-9a-f]{64}", parent_image))
    expected = dict(parent["hashes"])
    require(len(expected) == parent["file_count"] == plan["verified"])
    require(all(any(key.startswith(area + "/") for key in expected) for area in RUNTIME))
    for key, change in plan["changed"].items():
        require(change["before"] == expected.get(key))
        require(re.fullmatch(r"[0-9a-f]{64}", change["after"]))
        require(change["after"] != change["before"])
        expected[key] = change["after"]
    require(len(expected) == plan["candidate"])
    require(len(expected) - len(plan["changed"]) == plan["preserved"])
    found = set()
    device = directory.lstat().st_dev

    def regular(path):
        mode = path.lstat()
        require(mode.st_dev == device and not stat.S_ISLNK(mode.st_mode))
        require(not getattr(mode, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return mode.st_mode

    require(stat.S_ISDIR(regular(directory)))
    pending = [directory / area for area in RUNTIME]
    while pending:
        folder = pending.pop()
        require(stat.S_ISDIR(regular(folder)))
        for path in folder.iterdir():
            mode = regular(path)
            if stat.S_ISDIR(mode):
                pending.append(path)
                continue
            key = path.relative_to(directory).as_posix()
            require(stat.S_ISREG(mode) and key in expected)
            with path.open("rb") as stream:
                require(file_digest(stream, "sha256").hexdigest() == expected[key])
            found.add(key)
    require(found == set(expected))
    return dict(verified=True, files=len(found), changes=len(plan["changed"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--parent-image", required=True)
    parser.add_argument("--tree", type=Path, required=True)
    args = parser.parse_args()
    try:
        parent, plan = (json.loads(path.read_bytes(), object_pairs_hook=unique)
                        for path in (args.baseline, args.plan))
        result = verify(parent, plan, args.parent_image, args.tree)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        print('{"verified":false}')
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
