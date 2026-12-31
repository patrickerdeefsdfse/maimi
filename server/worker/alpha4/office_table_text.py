"""Normalize tabular DOCX via native ODT only for Linux OfficeKit TXT export."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile

ROOT = Path("node_modules/@deepseek-ai/libreoffice-kit/lib")
ORIGINAL = {
    "index.js": "316e76ba243b139aae70f231f020499bfa40ee616eabdcdcdbf5932b7e486bad",
    "worker.js": "8b1f790435dd6e3d3c5c1c0b59d74550948c9204d62abc1bf63f61fbe7145aa1",
}
PATCHED = {
    "index.js": "196599d8970315d39e971223f19f6536e55b3f6cea2b2570cf4547cb240eb993",
    "worker.js": "afda5cb70257e2ab932acc93c1839b2f04a73f34566d33925896c77978d77839",
}


def replace(source, before, after):
    if source.count(before) != 1:
        raise ValueError("Unrecognized OfficeKit transform anchor")
    return source.replace(before, after)


def transform(name, source):
    if name == "worker.js":
        # Reuse the native bounded ZIP inspection and namespace-aware SAX pass.
        source = replace(source, "for (const [name, data] of Object.entries(files)) {",
                         "let hasWordTable = false;\n\tfor (const [name, data] of Object.entries(files)) {")
        opening = 'parser.on("opentag", (tag) => {'
        source = replace(source, opening, opening + r'''
			if (name === "word/document.xml" && tag.local === "tbl" && /wordprocessingml\/(?:2006\/)?main$/.test(tag.uri)) hasWordTable = true;''')
        source = replace(source, "codePoints: [...codePoints]", "hasWordTable,\n\t\tcodePoints: [...codePoints]")
        return replace(source, "fonts: fonts.files,", "hasWordTable: document.hasWordTable,\n\t\t\tfonts: fonts.files,")
    if name != "index.js":
        raise ValueError(name)
    # Keep both passes inside the same output reservation, deadline, cancellation
    # signal and private operation scratch directory. Do not cache the ODT.
    before = '''				await runNative(native, resolvedOptions, {
					bytes: sourceBytes,
					format: extension
				}, path, profile, result.fonts, result.substitutions, stopped, request);'''
    after = '''				let source = { bytes: sourceBytes, format: extension };
				let inspection = result;
				if (process.platform === "linux" && extension === "docx" && format === "txt" && result.hasWordTable) {
					// Linux Writer can stall on direct DOCX table export. Normalize a private
					// copy with the same native engine, revalidating it before the TXT pass.
					const stage = join(scratch, "normalize");
					const firstProfile = join(stage, "profile");
					const intermediate = join(stage, "source.odt");
					await mkdir(stage, { mode: 448 });
					await mkdir(firstProfile, { mode: 448 });
					await runNative(native, resolvedOptions, source, intermediate, firstProfile, result.fonts, result.substitutions, stopped, { format: "odt", recalculate: false });
					const data = await readBounded(intermediate, Math.min(resolvedOptions.maxOutputBytes, resolvedOptions.maxInputBytes), stopped, "output");
					validateOutput(data, "odt");
					source = { bytes: data, format: "odt" };
					inspection = await runWorker({
						bytes: data, extension: "odt", operation: request, options: resolvedOptions,
						engine, scratch: stage, fontFaces: fonts.faces, fontCache: [...shared.fontCache.values()]
					}, stopped, (entries) => mergeCache(fonts.generation, entries));
					stopped.throwIfAborted();
				}
				await runNative(native, resolvedOptions, source, path, profile, inspection.fonts, inspection.substitutions, stopped, request);'''
    return replace(source, before, after)


def patch_office_table_text(dsh: Path) -> dict[str, str]:
    folder = Path(dsh) / ROOT
    pending = {}
    for name in ORIGINAL:
        path = folder / name
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest == PATCHED[name]:
            continue
        if digest != ORIGINAL[name]:
            raise ValueError(f"Unrecognized OfficeKit {name}: {digest}")
        patched = transform(name, data.decode("utf-8")).encode("utf-8")
        if hashlib.sha256(patched).hexdigest() != PATCHED[name]:
            raise ValueError(f"Unverified OfficeKit {name} transform")
        pending[path] = patched
    # Verify both modules before changes and never edit hard-linked carriers in place.
    for path, data in pending.items():
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
        try:
            temporary.write_bytes(data)
            temporary.chmod(0o644)  # Execution runs as a non-root account.
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return dict(PATCHED)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dsh", type=Path, help="Staged execution /opt/dsh before verification")
    print(json.dumps(patch_office_table_text(parser.parse_args().dsh)))
