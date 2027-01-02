"""Compile one immutable, permission-limited HTML response per HR scope.

Uploads supply five JSON literals only. HTML, scripts, embedded permissions
and saved display edits never become a source of authority or executable code.
"""
from __future__ import annotations

from contextlib import contextmanager
import gzip
from hashlib import sha256
from io import BytesIO
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
from uuid import uuid4
import zlib

from .performance_scope import project

ROOT = Path("/mnt/maimi-objects/.hr-performance-v1")
NAMES = ("INLINE_DATA", "HRBP_SCOPES", "HIST_ALL_B64", "PROC_DATA", "AI_C_D_VERDICTS")
DECLARATION = re.compile(r"^[ \t]*const\s+(" + "|".join(map(re.escape, NAMES)) + r")\s*=\s*", re.M)
LIMIT = 32 * 1024**2
# The pinned shell, extra fields and script escaping can expand an upload.
HTML_LIMIT = 64 * 1024**2
BLOCK = 256 * 1024
ID = re.compile(r"[0-9a-f]{32}")
EMPLOYEE = re.compile(r"M[0-9]{8}")
HEX = re.compile(r"[0-9a-f]{64}")
DATA = "/*__HR_PRIVATE_DATA__*/"
LOGGER = logging.getLogger(__name__)


def require(value):
    if not value:
        raise ValueError("Invalid performance snapshot")


def pairs(items):
    obj = dict(items)
    require(len(obj) == len(items))
    return obj


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _finite(text):
    value = float(text)
    require(math.isfinite(value))
    return value


def unpack(raw):
    require(0 < len(raw) <= LIMIT)
    text = raw.decode("utf-8-sig")
    positions = {}
    for match in DECLARATION.finditer(text):
        name = match[1]
        require(name not in positions)
        positions[name] = match.end()
    require(len(positions) == len(NAMES))
    decoder = json.JSONDecoder(object_pairs_hook=pairs, parse_float=_finite, parse_constant=_finite)
    data = {}
    for name in NAMES:
        part, end = decoder.raw_decode(text, positions[name])
        require(text[end:end+32].lstrip().startswith(";"))
        require(isinstance(part, str if name == "HIST_ALL_B64" else dict))
        data[name] = part
    doc = data["INLINE_DATA"]
    require(all(isinstance(doc.get(k), list) for k in ("periods", "flows", "matrixRows", "hrbps")))
    require(doc["periods"] and data["PROC_DATA"].get("r") and data["HIST_ALL_B64"])
    return data


def directory(folder):
    require(folder.resolve(strict=True) == folder and folder.is_dir())
    info = folder.lstat()
    require(os.name != "posix" or (info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700))


@contextmanager
def _opened(path, limit):
    directory(path.parent)
    require(path.resolve(strict=True) == path)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 < st.st_size <= limit)
        require(os.name != "posix" or (st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) in (0o400, 0o600)))
        yield fh, st.st_size


def read(path, limit=1024**2):
    with _opened(path, limit) as (fh, size):
        buf = fh.read(size + 1)
        require(len(buf) == size)
        return buf


def write(path, content):
    directory(path.parent)
    if isinstance(content, dict):
        content = dump(content).encode()
    temp = path.parent / ("." + uuid4().hex)
    try:
        fd = os.open(temp, os.O_EXCL | os.O_CREAT | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
            fh.flush()
            if os.name == "posix":
                os.fchmod(fd, 0o400)
            os.fsync(fd)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def meta(path):
    obj = json.loads(read(path), object_pairs_hook=pairs)
    require(isinstance(obj, dict))
    return obj


def config():
    doc = meta(ROOT / "policy.json")
    require(doc["format"] == 1 and HEX.fullmatch(doc["template"]))
    grants = doc["grants"]
    require(isinstance(grants, dict) and 1 <= len(grants) <= 256)
    for user, grant in grants.items():
        require(EMPLOYEE.fullmatch(user) and isinstance(grant, dict) and type(grant["admin"]) is bool)
        scopes = grant["paths"]
        require(isinstance(scopes, list) and len(scopes) <= 100 and bool(scopes) != grant["admin"])
        for path in scopes:
            require(isinstance(path, str) and len(path) <= 300 and all(v.strip() for v in path.split("-")))
    require(any(g["admin"] for g in grants.values()))
    return doc


def predicate(scopes, aliases):
    # Anchor a complete department path at its first segment. Never match a
    # similarly named sibling, a substring or a department in another branch.
    paths = {tuple(x.strip() for x in scope.split("-")) for scope in scopes}

    def allow(top, sub, path):
        parts = tuple(x.strip() for x in path.removeprefix("MEGMEET-").split("-"))
        if not top or parts[0] != top or (parts + ("",))[1] != sub or not all(parts):
            return False
        parts = (aliases.get(top, top), *parts[1:])
        return any(parts[:len(base)] == base for base in paths)

    return allow


def _literal(value):
    """Keep the compact JSON spelling, batching the large arrays of records."""
    if isinstance(value, dict):
        yield "{"
        for i, (key, item) in enumerate(value.items()):
            yield ("," if i else "") + dump(key) + ":"
            if isinstance(item, list) and len(item) > 256:
                yield "["
                for offset in range(0, len(item), 256):
                    if offset:
                        yield ","
                    yield dump(item[offset:offset + 256])[1:-1]
                yield "]"
            else:
                yield dump(item)
        yield "}"
    else:
        # The history literal can contain many MiB of base64 text.
        require(isinstance(value, str))
        yield '"'
        for offset in range(0, len(value), BLOCK):
            yield dump(value[offset:offset + BLOCK])[1:-1]
        yield '"'


def _render(template, data, admin):
    require(template.count(DATA) == 1 and template.count("<!--HR_ADMIN_LINK-->") == 1)
    nonce = secrets.token_hex(16)
    require("__HR_NONCE__" in template)
    admin_link = '<a href="/maimi/ai/hr/performance/manage/">更新绩效看板</a>' if admin else ""
    body = template.replace("__HR_NONCE__", nonce).replace("<!--HR_ADMIN_LINK-->", admin_link)
    before, after = body.split(DATA)
    packed = BytesIO()
    compressor = zlib.compressobj(level=3, wbits=31)
    checksum = sha256()
    length = 0

    def emit(text):
        nonlocal length
        raw = text.encode("utf-8")
        length += len(raw)
        require(length <= HTML_LIMIT)
        checksum.update(raw)
        packed.write(compressor.compress(raw))
        require(packed.tell() <= LIMIT)

    emit(before)
    for i, key in enumerate(NAMES):
        emit(("\n" if i else "") + "const " + key + " = ")
        for piece in _literal(data[key]):
            for start in range(0, len(piece), BLOCK):
                text = piece[start:start + BLOCK]
                text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
                emit(text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
        emit(";")
    emit(after)
    packed.write(compressor.flush())
    require(0 < packed.tell() <= LIMIT)
    result = packed.getvalue()
    pin = dict(sha256=sha256(result).hexdigest(), nonce=nonce, size=len(result),
               raw_size=length, raw_sha256=checksum.hexdigest())
    return pin, result


def render(template, data, admin):
    pin, result = _render(template, data, admin)
    return pin["nonce"], result


@contextmanager
def staging():
    """Only remove files in this invocation's private, unpublished directory."""
    directory(ROOT)
    folder = ROOT / (".building-" + uuid4().hex)
    folder.mkdir(mode=0o700)
    owner = folder.lstat()
    try:
        yield folder
    finally:
        # The successful rename consumes the directory. Never walk revisions,
        # follow links or reclaim a directory left by another publisher.
        try:
            if os.path.lexists(folder):
                directory(folder)
                require(os.path.samestat(owner, folder.lstat()))
                for path in folder.iterdir():
                    if (path.name in {"index.json", "publisher.json", "previous.json"}
                            or re.fullmatch(r"[a-f0-9]{64}\.gz", path.name)):
                        info = path.lstat()
                        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
                        path.unlink()
                folder.rmdir()
        except (OSError, RuntimeError, ValueError):
            LOGGER.warning("performance staging cleanup incomplete")


def install(folder, revision):
    require(ID.fullmatch(revision) and folder.parent == ROOT and folder.name.startswith(".building-"))
    directory(folder)
    target = ROOT / revision
    require(not os.path.lexists(target))
    folder.rename(target)
    return target


def generate(raw, revision, pulse=lambda n, total: None, folder=None):
    """Build a new version. The caller switches the pointer only after success."""
    require(ID.fullmatch(revision))
    if folder is None:
        with staging() as temp:
            current = generate(raw, revision, pulse, temp)
            install(temp, revision)
            return current
    require(folder.parent == ROOT and re.fullmatch(r"\.building-[0-9a-f]{32}", folder.name))
    directory(folder)
    cfg = config()
    template = read(ROOT / "template.html", 2 * 1024**2)
    require(sha256(template).hexdigest() == cfg["template"])
    shell = template.decode("utf-8")
    source = sha256(raw).hexdigest()
    data = unpack(raw)
    del raw
    require(shutil.disk_usage(ROOT).free >= 1024**3)
    mapping, seen = {}, {}
    for i, (emp, rule) in enumerate(cfg["grants"].items()):
        pulse(i, len(cfg["grants"]))
        key = rule["admin"], tuple(sorted(rule["paths"]))
        if key not in seen:
            require(shutil.disk_usage(ROOT).free > 512 * 1024**2)
            filtered = project(data, predicate(key[1], cfg["aliases"]), admin=key[0])
            # A display-only exception from the approved source must never
            # be present as literal employee information in another BP's JS.
            if cfg.get("matrix_exception"):
                dept, name = cfg["matrix_exception"]
                for flow in filtered["INLINE_DATA"]["flows"]:
                    if flow["topDept"] == dept and name in flow["hrbpNames"]:
                        flow["matrixHrbpNames"] = [n for n in flow["hrbpNames"] if n != name]
            pin, buf = _render(shell, filtered, key[0])
            del filtered
            file = folder / (pin["sha256"] + ".gz")
            write(file, buf)
            del buf
            require(sha256(read(file, LIMIT)).hexdigest() == pin["sha256"])
            seen[key] = pin
        mapping[emp] = seen[key]
    require(set(mapping) == set(cfg["grants"]) and config() == cfg)
    manifest = dict(revision=revision, policy=sha256(dump(cfg).encode()).hexdigest(),
                    mappings=mapping, source=source)
    expected = dump(manifest).encode()
    write(folder / "index.json", expected)
    require(read(folder / "index.json") == expected)
    return {"revision": revision, "index": sha256(expected).hexdigest()}


def _inflate(packed, pin, keep):
    # Always cap actual output, including concatenated members and old blobs
    # with no raw length. Read through EOF so gzip also checks its trailer.
    limit = pin.get("raw_size", HTML_LIMIT)
    length = 0
    checksum = sha256()
    result = BytesIO() if keep else None
    with gzip.GzipFile(fileobj=BytesIO(packed), mode="rb") as stream:
        while block := stream.read(min(BLOCK, limit - length + 1)):
            length += len(block)
            require(length <= limit)
            checksum.update(block)
            if keep:
                result.write(block)
    require(length > 0)
    if "raw_size" in pin:
        require(length == limit and checksum.hexdigest() == pin["raw_sha256"])
    return result.getvalue() if keep else b"", length


def payload(folder, pin, *, compressed, head=False, verify=False):
    """Verify bytes before delivery. A new HEAD trusts the pinned lengths."""
    require(HEX.fullmatch(pin["sha256"]) and ID.fullmatch(pin["nonce"]))
    legacy = not ({"size", "raw_size", "raw_sha256"} & pin.keys())
    if legacy:
        require(not verify)
    else:
        require(type(pin.get("size")) is int and 0 < pin["size"] <= LIMIT
                and type(pin.get("raw_size")) is int and 0 < pin["raw_size"] <= HTML_LIMIT
                and HEX.fullmatch(pin.get("raw_sha256", "")))
    with _opened(folder / (pin["sha256"] + ".gz"), LIMIT) as (fh, size):
        if not legacy:
            require(size == pin["size"])
            if head and not verify:
                return b"", size if compressed else pin["raw_size"]
        packed = fh.read(size + 1)
        require(len(packed) == size and sha256(packed).hexdigest() == pin["sha256"])
    if verify or legacy or not compressed:
        plain, length = _inflate(packed, pin, keep=not (verify or compressed or head))
        if not compressed:
            return plain, length
    return b"" if head or verify else packed, size


def load_report(user, cfg, compressed, head):
    directory(ROOT)
    current = meta(ROOT / "current.json")
    revision = current["revision"]
    require(ID.fullmatch(revision) and user in cfg["grants"])
    folder = ROOT / revision
    raw = read(folder / "index.json")
    require(sha256(raw).hexdigest() == current["index"])
    idx = json.loads(raw, object_pairs_hook=pairs)
    require(idx["revision"] == revision and idx["policy"] == sha256(dump(cfg).encode()).hexdigest())
    pin = idx["mappings"][user]
    data, length = payload(folder, pin, compressed=compressed, head=head)
    return pin["nonce"], data, length, current


def report(user, cfg):
    nonce, data, _, _ = load_report(user, cfg, compressed=True, head=False)
    return nonce, data


def still_current(cfg, current):
    # Bind the complete policy and the index digest, including a same-ID
    # snapshot replacement. Compare the same canonical bytes as load_report.
    return dump(config()) == dump(cfg) and meta(ROOT / "current.json") == current
