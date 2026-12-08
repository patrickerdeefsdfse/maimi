"""Retain just the rc5 read_document RPC parser for chat generations still draining.

The published input is the pinned execution parent. No plugin, client, prompts
or old DSH/Cordis code is registered or installed in the new worker's catalog.
"""
import json
import shutil
import sys
from pathlib import Path


def copy_parser(source, target):
    packages = source / "node_modules"
    original = packages / "dsh-files"
    manifest = json.loads((original / "package.json").read_bytes())
    assert manifest["version"] == "0.6.2"
    target.mkdir(parents=True)
    (target / "package.json").write_text('{"private":true,"type":"module"}\n')
    for name in ("tool.js", "detect.js"):
        shutil.copyfile(original / "lib" / name, target / name)
    shutil.copytree(original / "lib/parse", target / "parse")
    shutil.copyfile(source / "plugins/managed/r73/files/LICENSE", target / "LICENSE")

    seen = set()

    def dependency(name, caller, optional=False):
        for directory in (caller, *caller.parents):
            if directory == source.parent:
                break
            found = directory / "node_modules" / name
            if (found / "package.json").is_file():
                break
        else:
            raise RuntimeError("unresolved parser dependency")
        if not (found / "package.json").is_file():
            if optional:
                return
            raise RuntimeError(f"missing parser dependency {name}")
        if found in seen:
            return
        seen.add(found)
        relative = found.relative_to(source)
        if relative.is_relative_to("node_modules/dsh-files"):
            relative = relative.relative_to("node_modules/dsh-files")
        dest = target / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(found, dest, ignore=shutil.ignore_patterns("node_modules"), symlinks=True)
        pkg = json.loads((found / "package.json").read_bytes())
        optional_deps = pkg.get("optionalDependencies", {})
        for dep in sorted(set(pkg.get("dependencies", {})) | set(optional_deps)):
            dependency(dep, found, dep in optional_deps)

    for dep in sorted(manifest["dependencies"]):
        dependency(dep, original)


if __name__ == "__main__":
    copy_parser(Path(sys.argv[1]), Path(sys.argv[2]))
