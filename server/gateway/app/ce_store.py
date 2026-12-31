"""CE worksheet, permissions and private attachments on the shared object volume.

The importer publishes the initial read-only documents. Every subsequent edit
replaces a single document while holding the existing shared library lock.
"""
from datetime import date, datetime, timedelta, timezone
import json
import os
import re
from threading import Lock

from . import materials_identity as identity, materials_store as library


ROOT = library.ROOT.parent / ".ce-board-v1"
WIDTH = 144
BOARD_LIMIT = 64 * library.MIB
LIMITS = {"board": BOARD_LIMIT, "access": 4 * library.MIB, "attachments": 16 * library.MIB, "admins": 4096}
DEFAULT = {"role": "inherit", "attachments": False, "disabled": False}
ROLES = ("inherit", "read", "edit")
FILE_ID = re.compile("[0-9a-f]{32}")


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def require(ok, message="请核对提交的内容。"):
    if not ok:
        library.reject(400, message)


def allow(ok):
    if not ok:
        library.reject(403, "当前账号没有此操作权限。")


def load(name):
    library.check_file(ROOT, 0o700)
    data = library.read_doc(ROOT / (name + ".json"), LIMITS[name])
    if name != "admins" and data.get("version") != 1:
        raise ValueError
    return data


def save(name, state):
    data = json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode()
    if len(data) > LIMITS[name]:
        library.reject(507, "看板数据已超过容量，请联系管理员。")
    path, tmp = ROOT / (name + ".json"), ROOT / ("pending-" + library.uid())
    try:
        with tmp.open("xb") as fp:
            os.chmod(tmp, 0o600)
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
        tmp.chmod(0o400)
        if os.name == "nt":
            path.chmod(0o600)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            if os.name == "nt":
                tmp.chmod(0o600)
            tmp.unlink()


def employee(user):
    return isinstance(user, str) and identity._EMPLOYEE.fullmatch(user) is not None


def permissions(person):
    admins = load("admins")["admins"]
    acl = load("access")
    if (not isinstance(admins, list) or len(admins) != 2 or not all(map(employee, admins)) or len(set(admins)) != 2
            or type(acl["revision"]) is not int or acl["revision"] < 1 or not isinstance(acl["users"], dict)):
        raise ValueError
    for user, entry in acl["users"].items():
        if (not employee(user) or set(entry) != set(DEFAULT) or entry["role"] not in ROLES
                or type(entry["disabled"]) is not bool or type(entry["attachments"]) is not bool):
            raise ValueError
    special = acl["users"].get(person.user, DEFAULT)
    read = person.manager or not special["disabled"]
    return dict(user=person.user, manager=person.manager, admin=person.user in admins,
                read=read, edit=read and (person.manager or special["role"] != "read"),
                attachments=read and (person.manager or special["attachments"])), acl


def grants(me, acl):
    allow(me["admin"])
    users = [dict(user=k, **v) for k, v in sorted(acl["users"].items())]
    return dict(revision=acl["revision"], users=users)


def set_grants(me, acl, payload):
    allow(me["admin"])
    library.verify(acl, payload)
    action, users = payload.get("action"), payload.get("users")
    require(isinstance(users, list) and 1 <= len(users) <= 200 and all(map(employee, users))
            and len(set(users)) == len(users), "请填写 1 至 200 个不同的有效工号。")
    manager = library.read_doc(identity.ROSTER.parent / "ce.json", 4096)["manager"]
    require(manager not in users, "看板负责人权限固定，不可修改。")
    extras = set(payload) - {"action", "users", "revision"}
    require(action in ("set", "remove", "disable", "restore"))
    if action == "set":
        require(bool(extras) and extras <= {"role", "attachments"})
        require(payload.get("role", "inherit") in ROLES and type(payload.get("attachments", False)) is bool)
    else:
        require(not extras)
    for user in users:
        values = acl["users"].get(user, DEFAULT).copy()
        if action == "remove":
            values = DEFAULT
        elif action == "set":
            values.update({key: payload[key] for key in extras})
        else:
            values["disabled"] = action == "disable"
        if values == DEFAULT:
            acl["users"].pop(user, None)
        else:
            acl["users"][user] = values
    acl["revision"] += 1
    save("access", acl)
    return dict(ok=True, revision=acl["revision"])


def text(value, maximum=4096):
    require(isinstance(value, str) and len(value) <= maximum
            and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]", value),
            f"请输入不超过 {maximum} 字的文本。")
    return value.replace("\r\n", "\n").replace("\r", "\n")


def parse_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        library.reject(400, "请填写有效的完成期限。")
    try:
        return date.fromisoformat(value)
    except ValueError:
        library.reject(400, "请填写有效的完成期限。")


def edit_row(me, board, payload):
    allow(me["edit"])
    require(set(payload) <= {"id", "revision", "changes", "due", "reminder"})
    changes = payload.get("changes", {})
    require(isinstance(changes, dict) and (changes or "due" in payload or "reminder" in payload))
    adding = "id" not in payload
    if adding:
        allow(me["manager"])
        library.verify(board, payload)
        new_id = max((r["id"] for r in board["rows"]), default=1) + 1
        row = dict(id=new_id, revision=0, values=[""] * WIDTH, created=today().isoformat(),
                   due="", reminder="")
    else:
        require(type(payload["id"]) is int)
        row = library.find(board["rows"], payload["id"])
        library.verify(row, payload)
    values = row["values"].copy()
    if len(values) != WIDTH:
        raise ValueError
    for key, value in changes.items():
        require(re.fullmatch(r"0|[1-9][0-9]{0,2}", key) and int(key) < WIDTH)
        allow(me["manager"] or int(key) >= 10)
        values[int(key)] = text(value)
    if adding or "1" in changes:
        require(bool(values[1].strip()), "请填写物料编码。")
    if "due" in payload or "reminder" in payload:
        allow(me["manager"])
    if "due" in payload:
        due = payload["due"]
        if due != "":
            parse_date(due)
        if due != row["due"]:
            row.update(due=due, assigned=today().isoformat() if due else "")
    if "reminder" in payload:
        row["reminder"] = text(payload["reminder"], 500)
    row.update(values=values, revision=row["revision"] + 1)
    if adding:
        board["rows"].append(row)
    board["revision"] += 1
    save("board", board)
    return dict(ok=True, id=row["id"], revision=row["revision"], boardRevision=board["revision"])


def settings(me, board, payload):
    allow(me["manager"])
    require(set(payload) <= {"revision", "headers", "announcement"}
            and ("headers" in payload or "announcement" in payload))
    library.verify({"revision": board["settingsRevision"]}, payload)
    if "headers" in payload:
        headers = payload["headers"]
        require(isinstance(headers, list) and len(headers) == WIDTH)
        headers = [text(h, 200) for h in headers]
        if headers != board["headers"]:
            # Existing web clients submit column indexes and a row revision.
            # Invalidate outstanding edits if those indexes changed meaning.
            board["headers"] = headers
            for row in board["rows"]:
                row["revision"] += 1
    if "announcement" in payload:
        board["announcement"] = text(payload["announcement"], 2000)
    board["settingsRevision"] += 1
    board["revision"] += 1
    save("board", board)
    return dict(ok=True, revision=board["settingsRevision"])


def numbers(params):
    def number(field, default, maximum):
        value = params.get(field, default)
        require(bool(re.fullmatch(r"[0-9]{1,8}", value)) and 1 <= int(value) <= maximum)
        return int(value)
    return number("page", "1", 1000000), number("size", "20", 100)


def keywords(params):
    return text(params.get("q", ""), 200).strip().casefold()


def reminder_stage(row, current, closed):
    if closed or not row["due"]:
        return ""
    due = parse_date(row["due"])
    if due <= current:
        return "due" if current == due else "overdue"
    if row.get("assigned"):
        start = parse_date(row["assigned"])
        if 2 * (current - start).days >= (due - start).days:
            return "mid"
    return ""


def metrics():
    return dict(total=0, risk=0, today=0, open=0, closed=0, overdue=0, todo=0)


class Snapshot:
    """One read-only search index. Access rules and attachments never enter this cache."""

    def __init__(self, board, current):
        self.rows, self.owners, self.risks, self.stats = [], set(), set(), metrics()
        self.revision = board["revision"]
        self.settings = board["settingsRevision"]
        self.headers, self.announcement = board["headers"], board["announcement"]
        if len(self.headers) != WIDTH:
            raise ValueError
        iso = current.isoformat()
        for row in board["rows"]:
            values = row["values"]
            if len(values) != WIDTH:
                raise ValueError
            level, owner = values[29].strip(), values[7].strip()
            if level:
                self.risks.add(level)
            if owner:
                self.owners.add(owner)
            closed = values[78].strip() == "是"
            passive = bool(re.search("电阻|电容", values[5].strip() or values[4]))
            stage = reminder_stage(row, current, closed)
            flags = dict(risk=level == "高风险", today=row["created"] == iso, open=not closed,
                         closed=closed, overdue=stage == "overdue",
                         todo=bool(not closed and (stage or row["reminder"].strip())))
            self.stats["total"] += 1
            for k, value in flags.items():
                self.stats[k] += value
            item = dict(id=row["id"], revision=row["revision"], values=values, created=row["created"],
                        due=row["due"], reminder=row["reminder"], reminderStage=stage, **flags)
            self.rows.append((item, level, owner, passive, "\x00".join(values).casefold()))


_index_lock = Lock()
_index = None


def snapshot():
    """Reopen for NFS close-to-open consistency. Every save replaces the inode."""
    global _index
    with _index_lock:
        library.check_file(ROOT, 0o700)
        info = library.check_file(ROOT / "board.json", 0o400)
        day = today()
        stamp = (ROOT, day, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if _index is None or _index[0] != stamp:
            _index = (stamp, Snapshot(load("board"), day))
        return _index[1]


def attachment_info(entry):
    # Only called for attachment readers. The importer's label is a hint for
    # opening the original file, never a reason to change authorization.
    return dict(id=entry["id"], name=entry["name"], size=entry["size"],
                protected=entry.get("protected") is True)


def board_page(me, params):
    require(set(params) <= {"q", "page", "size", "filter", "risk", "owner", "column", "high", "excludePassive"})
    q = keywords(params)
    page, size = numbers(params)
    key = params.get("filter", "all")
    require(key in ("all", "risk", "today", "open", "closed", "overdue", "todo"))
    require(all(params.get(k, "0") in ("0", "1") for k in ("high", "excludePassive")))
    column = params.get("column", "")
    require(not column or re.fullmatch(r"[0-9]{1,3}", column) and int(column) < WIDTH)
    column = int(column) if column else None
    high = params.get("high") == "1"
    exclude = params.get("excludePassive") == "1"
    risk = text(params.get("risk", ""), 4096)
    owner = text(params.get("owner", ""), 4096)
    result = dict(me=me, page=page, size=size, total=0, rows=[], revision=0, settingsRevision=0,
                  headers=[], announcement="", owners=[], risks=[], stats=metrics())
    if not me["read"]:
        return result
    index = snapshot()
    result.update(revision=index.revision, settingsRevision=index.settings, headers=index.headers,
                  announcement=index.announcement, stats=index.stats,
                  owners=sorted(index.owners), risks=sorted(index.risks))
    start = (page-1) * size
    for row, level, person, passive, search in index.rows:
        if ((key != "all" and not row[key]) or (high and not row["risk"]) or (exclude and passive)
                or (risk and risk != level) or (owner and owner != person)):
            continue
        if q and q not in (search if column is None else row["values"][column].casefold()):
            continue
        if start <= result["total"] < start + size:
            result["rows"].append(row.copy())
        result["total"] += 1
    if me["attachments"] and result["rows"]:
        selected = {row["id"]: row for row in result["rows"]}
        for entry in load("attachments")["files"]:
            for row_id in entry["rows"]:
                if row_id in selected:
                    selected[row_id].setdefault("files", []).append(attachment_info(entry))
    return result


def file_page(me, params):
    allow(me["attachments"])
    require(set(params) <= {"q", "page", "size"})
    q = keywords(params)
    page, size = numbers(params)
    rows = [f for f in load("attachments")["files"] if q in f["name"].casefold()]
    return dict(page=page, size=size, total=len(rows), files=[
        dict(attachment_info(f), rows=f["rows"]) for f in rows[(page-1)*size:page*size]])


def open_attachment(me, key):
    allow(me["attachments"])
    if not FILE_ID.fullmatch(key):
        library.miss()
    entry = library.find(load("attachments")["files"], key)
    library.check_file(ROOT / "objects", 0o700)
    path = ROOT / "objects" / key
    return entry, library.open_verified(path, entry)
