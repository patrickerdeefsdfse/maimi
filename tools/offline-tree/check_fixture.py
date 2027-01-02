"""Compare frozen CLI output against the reference using only synthetic fixtures."""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'deploy/maintenance'))
import maimi_object_protection as reference


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)

    def trial(path, expected):
        result = subprocess.run([binary, "--offline", path], capture_output=True, timeout=60)
        if expected is None:
            if result.returncode != 2 or json.loads(result.stdout) != {"check":"inventory", "status":"unverified"}:
                raise ValueError("Expected a rejected tree")
        elif result.returncode or json.loads(result.stdout) != expected:
            raise ValueError("Rust inventory differs from reference")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        (root / "empty").mkdir()
        (root / "empty.txt").touch()
        for area in reference.REQUIRED:
            directory = root / area
            directory.mkdir()
            (directory / "模拟数据.csv").write_bytes(b"x,1\n")
        for i in range(100):
            (root / f"test-{i}").write_bytes(bytes([i])*2048)
        large = root / "large"
        large.write_bytes(b"test" * (1 << 20))
        expected = reference.inventory(root)
        trial(root, expected)
        large.write_bytes(b"next" * (1 << 20))
        changed = reference.verify(root, expected)
        if changed.pop('restore_match'):
            raise ValueError("Expected a changed tree")
        trial(root, changed)
        (root / reference.REQUIRED[0] / "模拟数据.csv").write_bytes(b"")
        trial(root, None)
    print("Synthetic fixture, changed bytes and missing area passed")


if __name__ == "__main__":
    main()
