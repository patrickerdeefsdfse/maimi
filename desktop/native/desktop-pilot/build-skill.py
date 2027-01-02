"""Build the approved Windows grant ZIP only. Does not publish or grant access."""
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import zipfile


def main(target: Path):
    here = Path(__file__).resolve().parent
    src = here.parents[1] / "shell/maimi/managed-plugin-source/desktop-pilot"
    release = json.loads((src / "package.json").read_bytes())
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for p in (here / "manifest.json", src / "SKILL.md"):
            data = p.read_bytes().replace(b"\r\n", b"\n")
            entry = zipfile.ZipInfo(p.name, (2027, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    data = output.getvalue()
    digest = sha256(data).hexdigest()
    if digest != release["maimi"]["grantSha256"]:
        raise SystemExit("Grant digest mismatch. Verify the pinned release and build tools.")
    with target.open("xb") as stream:
        stream.write(data)
    print(digest)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass one new output ZIP path")
    main(Path(sys.argv[1]))
