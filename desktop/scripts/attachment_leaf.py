"""Preserve the final file extension in long DSH attachment leaves on the pinned release."""
import argparse
import hashlib
import os
from pathlib import Path
import tempfile

ORIGINAL = "4c5391173deb95d8af1137711374b4a2fa8db6d151cc7cc88d07deba39ec85b6"
LEGACY = "2cedefb6f27266b59e318145660d948aff347ff639a4ef40583104638128b7df"
PATCHED = "b00dd0be1f9ab3fd436714b33de3ea66abf63044c6c7cc4efeec6c4f7f006a4f"
RELATIVE = Path("node_modules/@deepseek-ai/dsh-attachment-local/lib/index.js")
BEFORE = b'clean = utf8Prefix(clean, 255).replace(/[. ]+$/u, "");'
# Preserve DSH's initial separator, control and Windows device checks. Leave
# existing legal short references intact, including previously shortened names.
# Hash the sanitized name so names with the same long prefix stay distinct.
AFTER = rb'''if (Buffer.byteLength(clean) > 255) {
		const extension = /\.[A-Za-z0-9]{1,16}$/u.exec(clean)?.[0] ?? "";
		const tag = "~" + createHash("sha256").update(clean).digest("hex").slice(0, 12) + extension;
		clean = utf8Prefix(clean, 255 - Buffer.byteLength(tag)).replace(/[. ]+$/u, "") + tag;
	} else clean = utf8Prefix(clean, 255).replace(/[. ]+$/u, "");'''


def _windows_budget(data: bytes) -> bytes:
    # Apply only while writing. Existing durable references retain their
    # original 255-byte DSH validation and paths, including on rollback.
    if data.count(b"fileLeafName(input.name)") != 2:
        raise ValueError("Unexpected file attachment call sites")
    return data.replace(b"function fileLeafName(value) {",
                        b"function fileLeafName(value, root) {").replace(
        b"fileLeafName(input.name)", b"fileLeafName(input.name, root)").replace(
        b"if (Buffer.byteLength(clean) > 255) {",
        rb"""const budget = root && process.platform === "win32"
        ? 259 - join(root, "files", "00", "0".repeat(64)).length - 1 : Infinity;
    if (Buffer.byteLength(clean) > 255 || clean.length > budget) {""").replace(
        b'clean = utf8Prefix(clean, 255 - Buffer.byteLength(tag)).replace(/[. ]+$/u, "") + tag;',
        r"""if (budget < tag.length) throw new AttachmentError("附件目录路径过长，请联系 IT 核对用户目录。", "INVALID_ATTACHMENT_REF");
        let stem = "";
        for (const char of utf8Prefix(clean, 255 - Buffer.byteLength(tag))) {
            if (stem.length + char.length + tag.length > budget) break;
            stem += char;
        }
        clean = stem.replace(/[. ]+$/u, "") + tag;""".encode("utf-8"))


def patch_attachment_leaf(dsh: Path) -> str:
    path = Path(dsh) / RELATIVE
    original = path.read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    if digest == PATCHED:
        return digest
    if digest == ORIGINAL and original.count(BEFORE) == 1:
        original = original.replace(BEFORE, AFTER)
    if hashlib.sha256(original).hexdigest() != LEGACY:
        raise ValueError(f"Unknown DSH attachment store: {digest}")
    data = _windows_budget(original)
    if hashlib.sha256(data).hexdigest() != PATCHED:
        raise ValueError("Unexpected DSH attachment patch result")
    # The staging input may share a hard link with an earlier installation.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return PATCHED


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dsh", type=Path, help="Staged app/dsh before sealing")
    print(patch_attachment_leaf(parser.parse_args().dsh))
