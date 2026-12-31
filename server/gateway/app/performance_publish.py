"""Compile one immutable, permission-limited HTML response per HR scope.

Uploads supply five JSON literals only. HTML, scripts, embedded permissions
and saved display edits never become a source of authority or executable code.
"""
from __future__ import annotations

import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
from uuid import uuid4

from .performance_scope import project

ROOT = Path("/mnt/maimi-objects/.hr-performance-v1")
NAMES = ("INLINE_DATA", "HRBP_SCOPES", "HIST_ALL_B64", "PROC_DATA", "AI_C_D_VERDICTS")
LIMIT = 32 * 1024**2
ID = re.compile(r"[0-9a-f]{32}")
EMPLOYEE = re.compile(r"M[0-9]{8}")
HEX = re.compile(r"[0-9a-f]{64}")
DATA = "/*__HR_PRIVATE_DATA__*/"


def require(value):
    if not value:
        raise ValueError("Invalid performance snapshot")


def pairs(items):
    obj = dict(items)
    require(len(obj) == len(items))
    return obj


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def unpack(raw):
    require(0 < len(raw) <= LIMIT)
    text = raw.decode("utf-8-sig")
    decoder = json.JSONDecoder(object_pairs_hook=pairs, parse_constant=lambda _: require(False))
    data = {}
    for name in NAMES:
        pattern = re.compile(r"^[ \t]*const\s+" + name + r"\s*=\s*", re.M)
        start = pattern.search(text)
        require(start and not pattern.search(text, start.end()))
        part, end = decoder.raw_decode(text, start.end())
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


def read(path, limit=1024**2):
    directory(path.parent)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 < st.st_size <= limit)
        require(os.name != "posix" or (st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) in (0o400, 0o600)))
        buf = fh.read(st.st_size + 1)
        require(len(buf) == st.st_size)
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


def render(template, data, admin):
    require(template.count(DATA) == 1 and template.count("<!--HR_ADMIN_LINK-->") == 1)
    nonce = secrets.token_hex(16)
    require("__HR_NONCE__" in template)
    code = "\n".join("const " + n + " = " + dump(data[n]) + ";" for n in NAMES)
    code = code.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    code = code.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    admin_link = '<a href="/maimi/ai/hr/performance/manage/">更新绩效看板</a>' if admin else ""
    body = template.replace("__HR_NONCE__", nonce).replace("<!--HR_ADMIN_LINK-->", admin_link)
    before, after = body.split(DATA)
    result = gzip.compress((before + code + after).encode("utf-8"), compresslevel=3, mtime=0)
    require(0 < len(result) <= LIMIT)
    return nonce, result


def generate(raw, revision, pulse=lambda n, total: None):
    """Build a new version. The caller switches the pointer only after success."""
    require(ID.fullmatch(revision))
    cfg = config()
    template = read(ROOT / "template.html", 2 * 1024**2)
    require(sha256(template).hexdigest() == cfg["template"])
    shell = template.decode("utf-8")
    data = unpack(raw)
    folder = ROOT / revision
    require(shutil.disk_usage(ROOT).free >= 1024**3)
    folder.mkdir(mode=0o700)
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
            nonce, buf = render(shell, filtered, key[0])
            del filtered
            digest = sha256(buf).hexdigest()
            file = folder / (digest + ".gz")
            write(file, buf)
            require(sha256(read(file, LIMIT)).hexdigest() == digest)
            seen[key] = dict(sha256=digest, nonce=nonce)
            del buf
        mapping[emp] = seen[key]
    require(set(mapping) == set(cfg["grants"]) and config() == cfg)
    manifest = dict(revision=revision, policy=sha256(dump(cfg).encode()).hexdigest(),
                    mappings=mapping, source=sha256(raw).hexdigest())
    write(folder / "index.json", manifest)
    return {"revision": revision, "index": sha256(read(folder / "index.json")).hexdigest()}


def report(user, cfg):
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
    require(HEX.fullmatch(pin["sha256"]) and ID.fullmatch(pin["nonce"]))
    data = read(folder / (pin["sha256"] + ".gz"), LIMIT)
    require(sha256(data).hexdigest() == pin["sha256"])
    return pin["nonce"], data
