"""Generate the gateway allowlist from the verified DSH frontend distribution."""
import argparse
import hashlib
from html.parser import HTMLParser
from pathlib import Path
import json
import re

MIME = {".js": "text/javascript", ".css": "text/css"}
ASSET = re.compile(r"(?:\./|/)?(assets/[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8,}\.(?:css|js))\Z")


class Entrypoints(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("type") == "module":
            value = attrs.get("src")
        elif tag == "link" and attrs.get("rel") in ("stylesheet", "modulepreload"):
            value = attrs.get("href")
        else:
            return
        match = ASSET.fullmatch(value or "")
        if not match:
            raise ValueError("Unexpected frontend entry in index.html")
        self.paths.add(match.group(1))


def build(dist):
    entries = Entrypoints()
    entries.feed((dist / "index.html").read_text(encoding="utf8"))
    if {Path(p).suffix for p in entries.paths} != MIME.keys():
        raise ValueError("The distribution must include a JS entry and a stylesheet")
    assets = {}
    for name in sorted(entries.paths):
        path = (dist / name).resolve(strict=True)
        if not path.is_relative_to(dist.resolve()) or not 0 < path.stat().st_size <= 2097152:
            raise ValueError("Frontend entry is outside the permitted distribution or size")
        data = path.read_bytes()
        assets["/" + name] = [len(data), hashlib.sha256(data).hexdigest(), MIME[path.suffix]]
    return assets


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_bytes((json.dumps(build(args.dist), indent=2, sort_keys=True) + "\n").encode())
