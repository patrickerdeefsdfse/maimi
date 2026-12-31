"""Shared, private object storage. Never extract, interpret or serve originals inline.

The gateway replicas serialize mutations with a transaction-scoped PG advisory
lock. No database schema changes. Directory lookup and metadata are refreshed
on each operation. File names provided by users never become paths.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time
from uuid import uuid4

from fastapi import HTTPException

ROOT = Path("/mnt/maimi-objects/.maimi-library-v1")
CHUNK = 524288
MIB = 1024**2
LIMIT = 24 * 1024 * MIB
SAFE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


def reject(code=400, message="请检查输入的资料信息。"):
    raise HTTPException(code, message, headers=SAFE)


def miss():
    reject(404, "找不到可访问的资料。")


def conflict():
    reject(409, "资料已变动，请刷新后重试。")


def now():
    return datetime.now(timezone.utc).isoformat()


def uid():
    return uuid4().hex


@contextmanager
def locked():
    from .db_pool import transaction
    with transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(165202612, 2516601)")
        yield


def check_file(path, mode):
    if path.resolve(strict=True) != path:
        raise ValueError
    if mode == 0o700:
        s = path.lstat()
        if not stat.S_ISDIR(s.st_mode):
            raise ValueError
    else:
        # A peer may just have extended or sealed this object. NFSv3 stat()
        # alone can still see the pre-close size and 0600 mode for seconds.
        # Open first for close-to-open consistency, then check the descriptor.
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
        try:
            s = os.fstat(fd)
            if not stat.S_ISREG(s.st_mode):
                raise ValueError
        finally:
            os.close(fd)
    if os.name == "posix" and (stat.S_IMODE(s.st_mode) != mode or s.st_uid != os.geteuid()):
        raise ValueError
    return s


def read_doc(path, limit=16*MIB):
    if check_file(path, 0o400).st_size > limit:
        raise ValueError
    return json.loads(path.read_bytes())


def open_verified(path, entry):
    """Check an immutable object before returning any bytes or a cache validator."""
    info = check_file(path, 0o400)
    if info.st_size != entry["size"]:
        raise ValueError
    fp = path.open("rb")
    try:
        if not os.path.samestat(info, os.fstat(fp.fileno())):
            raise ValueError
        if hashlib.file_digest(fp, "sha256").hexdigest() != entry["sha256"]:
            raise ValueError
        fp.seek(0)
        return fp
    except BaseException:
        fp.close()
        raise


def object_path(key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        miss()
    return ROOT / "objects" / key


def load():
    check_file(ROOT, 0o700)
    check_file(ROOT / "objects", 0o700)
    return read_doc(ROOT / "state.json")


def save(data):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    if len(payload) > 16*MIB:
        reject(507, "目录已满，请联系管理员。")
    tmp = ROOT / ("state-" + uid())
    try:
        with tmp.open("xb") as fp:
            os.chmod(tmp, 0o600)
            fp.write(payload)
            fp.flush()
            os.fsync(fp.fileno())
            os.chmod(tmp, 0o400)
        path = ROOT / "state.json"
        if os.name == "nt":
            path.chmod(0o600)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def clean(text, length, *, optional=False):
    if (not isinstance(text, str) or len(text) > length or not text.isprintable()
            or not optional and not text.strip()):
        reject()
    return text.strip()


def title(name, ce):
    value = clean(name, 180)
    suffix = value.rsplit(".", 1)[-1].lower()
    allow = {"zip"} if ce else set("xls xlsx doc docx ppt pptx pdf txt csv png jpg jpeg zip 7z".split())
    if (value.startswith(".") or "." not in value or suffix not in allow
            or re.search(r'[\\/:*?"<>|]', value) or len(value.encode()) > 240):
        reject(400, "请检查文件名、格式或长度。")
    return value


def find(rows, key):
    for row in rows:
        if row["id"] == key:
            return row
    miss()


def verify(row, data):
    if type(data.get("revision")) is not int or data["revision"] != row["revision"]:
        conflict()


def folder(state, user, data):
    module = data.get("module")
    if module not in ("selection", "review", "pool", "roadmap"):
        reject()
    name = clean(data.get("name"), 180)
    rows = state["folders"]
    if "id" in data:
        f = find(rows, data["id"])
        verify(f, data)
        if module != f["module"]:
            reject()
    else:
        f = dict(module=module, id=uid(), revision=0)
        rows.append(f)
    if any(d is not f and d["module"] == module and d["name"].casefold() == name.casefold() for d in rows):
        reject(409, "已有同名子模块。")
    f.update(name=name, revision=f["revision"] + 1, editor=user)
    return {"id": f["id"]}


def allowed(row, person):
    if not person.ce:
        return "kind" not in row and (not row["private"] or row["owner"] == person.user or person.user in row["readers"])
    return "kind" in row and (person.manager or row["owner"] == person.user)


def editable(row, person):
    return row["owner"] == person.user or not person.ce and not row["private"]


def metadata(state, person, data):
    private, readers = data.get("private"), data.get("readers")
    if (type(private) is not bool or not isinstance(readers, list) or len(readers) > 50
            or not private and readers or any(not isinstance(n, str) or n not in person.members for n in readers)):
        reject(400, "请核对保密设置和获授权成员工号。")
    dest = find(state["folders"], data.get("folder"))
    note = data.get("note", "")
    if not isinstance(note, str):
        reject()
    note = note.replace("\r\n", "\n").strip()
    clean(note.replace("\n", " "), 500, optional=True)
    result = dict(folder=dest["id"], note=note, private=private, readers=sorted(set(readers)-{person.user}))
    if "id" in data:
        row = find(state["files"], data["id"])
        if not allowed(row, person) or not editable(row, person):
            miss()
        verify(row, data)
        if row["owner"] != person.user and private:
            reject(403, "仅原上传者可以调整保密权限。")
        result.update(id=row["id"], revision=row["revision"])
    return result


def publish(state, person, meta, ticket=None):
    props = metadata(state, person, meta)
    if "id" in props:
        row = find(state["files"], props["id"])
    else:
        if not ticket:
            reject()
        row = dict(id=uid(), owner=person.user, revision=0)
        state["files"].append(row)
    name = ticket["name"] if ticket else row["name"]
    if any(r is not row and r.get("folder") == props["folder"] and allowed(r, person)
           and r["name"].casefold() == name.casefold() for r in state["files"]):
        reject(409, "已有同名附件，请选择更新或更改文件名。")
    if ticket:
        if "object" in row:
            state.setdefault("history", []).append({k:row[k] for k in ("object", "id", "size", "revision", "sha256")})
        row.update(name=name, object=ticket["upload"], size=ticket["size"], sha256=ticket["sha256"])
    row.update(props)
    row.update(revision=row["revision"]+1, updated=now(), editor=person.user)
    return {"id": row["id"], "revision": row["revision"]}


def pending(state, person, key):
    for entry in state["uploads"]:
        if entry["upload"] == key and entry["owner"] == person.user and entry["ce"] == person.ce:
            return entry
    miss()


def offset(ticket):
    s = check_file(object_path(ticket["upload"]), 0o600).st_size
    return s if s == ticket["size"] else s - s % CHUNK


def describe(ticket):
    return dict(upload=ticket["upload"], name=ticket["name"], size=ticket["size"],
                kind=ticket.get("kind"), chunk=CHUNK, offset=offset(ticket))


def catalog(state, person):
    result = {"me": person.user, "files": []}
    if person.ce:
        result["pending"] = [describe(t) for t in state["uploads"] if t["owner"] == person.user and t["ce"]]
    else:
        result["folders"] = [{k:r[k] for k in ("id","module","name","revision")} for r in state["folders"]]
    for r in state["files"]:
        if not allowed(r, person):
            continue
        out = {k:r[k] for k in ("id", "name", "size", "updated")}
        if person.ce:
            out.update(kind=r["kind"], mine=r["owner"] == person.user, sha256=r["sha256"])
        else:
            out.update(folder=r["folder"], note=r["note"], private=r["private"], revision=r["revision"],
                       owner=r["owner"] == person.user, manage=editable(r, person))
            if out["owner"]:
                out.update(readers=r["readers"])
        result["files"].append(out)
    return result


def start(state, person, data, *, intake=False):
    user = person.user
    name = title(data.get("name"), person.ce and not intake)
    size = data.get("size")
    ticket = dict(ce=person.ce, owner=user, upload=uid(), name=name, size=size, started=int(time.time()))
    maximum = 512*MIB
    if person.ce:
        kind = data.get("kind")
        sig = data.get("signature")
        if not isinstance(sig, str) or not re.fullmatch("[0-9a-f]{64}", sig):
            reject()
        if intake:
            if kind not in ("zip", "pdf", "xlsx") or name.rsplit(".", 1)[-1].lower() != kind:
                reject(400, "补交资料只支持 ZIP、PDF 或 XLSX。")
            maximum = 4096*MIB if kind == "zip" else 512*MIB
            ticket["intake"] = True
        elif kind in ("board", "skill"):
            maximum = 2048*MIB if kind == "board" else 20*MIB
        else:
            reject()
        ticket.update(kind=kind, signature=sig)
    else:
        ticket["meta"] = metadata(state, person, data)
    if type(size) is not int or not 0 < size <= maximum:
        reject(413, "文件大小超出限制，或为空文件。")
    if intake:
        for row in state["files"]:
            if (row.get("intake") and row["owner"] == user
                    and all(row[k] == ticket[k] for k in ("name", "size", "kind", "signature"))):
                return dict(upload=row["object"], name=name, size=size, kind=kind, chunk=CHUNK, offset=size)
    # Keep active transfers resumable. Expire abandoned tickets on the next write.
    stale = []
    for t in state["uploads"].copy():
        if time.time() - check_file(object_path(t["upload"]), 0o600).st_mtime > 7*86400:
            state["uploads"].remove(t)
            stale.append(t)
    own = [t for t in state["uploads"] if t["owner"] == user and t["ce"] == person.ce]
    for old in own:
        if person.ce and old["kind"] == ticket["kind"]:
            if all(old[k] == ticket[k] for k in ("signature","size","name")):
                return describe(old)
            if not intake:
                reject(409, "有其他待续传的原件，请先取消旧上传。")
    if len(own) >= 6:
        reject(409, "待传文件过多，请先取消或完成已有上传。")
    used = sum(t["size"] for k in ("files", "uploads", "history") for t in state.get(k, []))
    if used + size > LIMIT or shutil.disk_usage(ROOT).free < size + 10*1024*MIB:
        reject(507, "存储空间不足，请联系管理员。")
    path = object_path(ticket["upload"])
    with path.open("xb"):
        path.chmod(0o600)
    state["uploads"].append(ticket)
    try:
        save(state)
    except Exception:
        path.unlink()
        raise
    for t in stale:
        discard(t["upload"])
    return describe(ticket)


def discard(key):
    path = object_path(key)
    if os.name == "nt":
        path.chmod(0o600)
    path.unlink(missing_ok=True)


def chunk(t, index, body):
    pos = index * CHUNK
    if index < 0 or pos >= t["size"] or len(body) != min(CHUNK, t["size"]-pos):
        reject(400, "文件分块大小不符。")
    path = object_path(t["upload"])
    written = offset(t)
    if pos > written:
        conflict()
    with path.open("r+b") as stream:
        stream.seek(pos)
        if pos < written:
            if stream.read(len(body)) != body:
                conflict()
            return {"offset": written}
        stream.write(body)
        stream.truncate()
        stream.flush()
        os.fsync(stream.fileno())
    return {"offset": pos + len(body)}


def digest(t):
    # Hash outside the metadata lock. Completed uploads cannot accept changed chunks.
    path = object_path(t["upload"])
    if check_file(path, 0o600).st_size != t["size"]:
        conflict()
    h, parts = hashlib.sha256(), hashlib.sha256()
    with path.open("rb") as stream:
        while buf := stream.read(CHUNK):
            h.update(buf)
            if t["ce"]:
                parts.update(hashlib.sha256(buf).hexdigest().encode("ascii"))
    if t["ce"] and parts.hexdigest() != t["signature"]:
        reject(409, "文件校验不一致，请取消后重新选择原件。")
    return h.hexdigest()


def finish(state, person, key, checksum):
    t = pending(state, person, key)
    t["sha256"] = checksum
    old = None
    if t.get("intake"):
        # Keep corrections separate. Never overwrite an approved object or an earlier submission.
        row = dict(id=uid(), object=key, intake=True, kind=t["kind"], owner=person.user, size=t["size"],
                   name=t["name"], signature=t["signature"], sha256=checksum, updated=now())
        state["files"].append(row)
        result = {"sha256": checksum, "id": row["id"]}
    elif person.ce:
        old = next((r for r in state["files"] if r.get("kind") == t["kind"] and r["owner"] == person.user), None)
        if old:
            state["files"].remove(old)
        state["files"].append(dict(id=uid(), object=key, kind=t["kind"], owner=person.user, size=t["size"],
                                   name=t["name"], sha256=checksum, updated=now()))
        result = {"sha256": checksum}
    else:
        result = publish(state, person, t["meta"], t)
    state["uploads"].remove(t)
    file = object_path(key)
    file.chmod(0o400)
    try:
        save(state)
    except Exception:
        file.chmod(0o600)
        raise
    if old:
        discard(old["object"])
    return result

