"""Build immutable DSH batch pins from a verified, isolated chat worker capture."""
import argparse
import hashlib
import json
from pathlib import Path
import re

LIMIT = 16 * 1024 * 1024
MODULE = re.compile(r"@deepseek-ai/dsh-[a-z0-9-]+|@megmeet/dsh-company-ui|maimi-managed-plugins|@changfenhuang/dsh-genui")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build(capture):
    """Verify every static segment and the generated source-map trailer before pinning."""
    source = json.loads((capture / "results.json").read_bytes())
    result = {}
    for batch in source["batches"]:
        query = batch["query"]
        match = re.fullmatch(r"\?(.+)&rev=([0-9a-f]{12})", query)
        if not match or len(query) > 3072:
            raise ValueError("Unexpected DSH batch reference")
        files, revision = match.groups()
        parts = files.split(",")
        modules = [f.removesuffix("/client.js") for f in parts]
        if (not 0 < len(set(parts)) == len(parts) <= 100
                or any(not f.endswith("/client.js") for f in parts)
                or any(not MODULE.fullmatch(m) for m in modules)):
            raise ValueError("Unknown batch module or duplicate")
        sha = batch["sha256"]
        if not re.fullmatch(r"[a-f0-9]{64}", sha):
            raise ValueError("Invalid capture digest")
        path = (capture / (sha + ".js")).resolve(strict=True)
        if not path.is_relative_to(capture.resolve()) or not 0 < path.stat().st_size <= LIMIT:
            raise ValueError("Unexpected DSH script path or size")
        data = path.read_bytes()
        if len(data) != batch["size"] or digest(data) != sha:
            raise ValueError("Capture integrity check failed")
        offset = 0
        for module in modules:
            size, checksum = source["segments"][module]
            if size < 1 or digest(memoryview(data)[offset:offset+size]) != checksum:
                raise ValueError("Captured segment changed")
            offset += size
        expected = "//# sourceMappingURL=??" + ",".join(f + ".map" for f in parts) + "&rev=" + revision + "\n"
        if data[offset:] != expected.encode("ascii"):
            raise ValueError("Unexpected DSH batch trailer")
        key = digest(files.encode("ascii"))
        if key in result:
            raise ValueError("Duplicate DSH batch")
        result[key] = [offset, digest(memoryview(data)[:offset])]
    if not result:
        raise ValueError("Empty DSH capture")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("captures", metavar="VERSION=PATH", nargs="+")
    args = parser.parse_args()
    entries = {}
    for spec in args.captures:
        version, directory = spec.split("=", 1)
        if version in entries:
            parser.error("Duplicate worker version")
        entries[version] = build(Path(directory))
    args.output.write_bytes((json.dumps(entries, sort_keys=True, indent=2) + "\n").encode())
