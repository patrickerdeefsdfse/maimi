"""EW knowledge writes made by the browser confirmation handler for a single employee."""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import hmac
import http.client
import io
import json
import math
import re
from urllib.parse import urlsplit

from .ew_origin import origin_for
from .ew_readonly import KNOWLEDGE, EwFailure, _result_window, valid_personal_key
from .ew_access import AUTHORING


class KbWriteFailure(Exception):
    def __init__(self, code, status, message, *, unknown=False):
        super().__init__(code)
        self.code, self.status, self.message, self.outcome_unknown = code, status, message, unknown


def _invalid():
    return KbWriteFailure("kb_invalid_draft", 400, "知识库、字段或正文格式有误，请修改草稿。")


def _denied():
    return KbWriteFailure("kb_write_denied", 403, "EW 未授权当前员工向这个知识库写入，请核对账号、库和密钥权限。")


def _unconfirmed(post):
    if post:
        return KbWriteFailure("kb_write_unknown", 502, "未收到可核验的写入回执，请先到 EW 核对记录，再决定是否重新提交。", unknown=True)
    return KbWriteFailure("kb_preflight_failed", 502, "暂时无法从 EW 核实权限或知识库结构，请稍后再试。")


_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}")
_COLUMN = re.compile(r"[a-z][a-z0-9_]{0,62}")
_TABLE = re.compile(r"kb_[a-z0-9][a-z0-9_]{0,59}")
_TYPES = {"keyword": ("VARCHAR(191)", "keyword"), "text": ("TEXT", "text"), "integer": ("BIGINT", "long"),
          "number": ("DOUBLE", "double"), "date": ("DATE", "date"), "boolean": ("BOOLEAN", "boolean")}
_MAX_BYTES = 2 * 1024 * 1024


def _text(v, limit):
    return isinstance(v, str) and bool(v.strip()) and len(v) <= limit and "\x00" not in v


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _shape(value, required, optional=()):
    return isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional)


def _number(v):
    return type(v) is int and 0 < v <= 2**53 - 1


def _valid_value(v, depth=0):
    if depth > 3:
        return False
    if v is None or isinstance(v, bool):
        return True
    if isinstance(v, str):
        return len(v) <= 100_000 and "\x00" not in v
    if isinstance(v, int):
        return -(2**53-1) <= v <= 2**53-1
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, list):
        return len(v) <= 200 and all(_valid_value(item, depth+1) for item in v)
    return (isinstance(v, dict) and len(v) <= 60 and
            all(_matches(_COLUMN, k) and _valid_value(x, depth+1) for k, x in v.items()))


def validate_draft(action, payload):
    if not isinstance(payload, dict) or not _matches(_CODE, payload.get("code")):
        raise _invalid()
    if action == "basic_document":
        if (not _shape(payload, ("code","doc_title","content"), ("file_type","remark"))
                or not _text(payload["doc_title"],500) or not _text(payload["content"], 1_000_000)
                or "file_type" in payload and not _matches(re.compile(r"[a-zA-Z0-9]{1,20}"),payload["file_type"])
                or "remark" in payload and not _text(payload["remark"],1000)):
            raise _invalid()
    elif action == "blueprint":
        if (not _shape(payload, ("code","datasource_id","table","fields","key_column","title_column"))
                or not _number(payload["datasource_id"]) or not _matches(_TABLE,payload["table"])
                or not isinstance(payload["fields"],list) or not 2 <= len(payload["fields"]) <= 64):
            raise _invalid()
        fields = {}
        for f in payload["fields"]:
            if (not _shape(f,("name","label","type")) or not _matches(_COLUMN,f["name"]) or f["name"] in fields
                    or not _text(f["label"],120) or not isinstance(f["type"],str) or f["type"] not in _TYPES):
                raise _invalid()
            fields[f["name"]] = f["type"]
        pk, title = payload["key_column"], payload["title_column"]
        if (not _matches(_COLUMN, pk) or not _matches(_COLUMN,title) or pk == title
                or fields.get(pk) not in ("keyword","integer") or fields.get(title) not in ("keyword","text")):
            raise _invalid()
    elif action == "insert_rows":
        if (not _shape(payload, ("code","table","rows")) or not _matches(_TABLE,payload["table"])
                or not isinstance(payload["rows"],list) or not 1 <= len(payload["rows"]) <= 500
                or not all(isinstance(row,dict) and 1 <= len(row) <= 64 and
                           all(_matches(_COLUMN,k) and _valid_value(v) for k,v in row.items()) for row in payload["rows"])):
            raise _invalid()
    else:
        raise _invalid()
    try:
        wire = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",",":")).encode()
    except (ValueError, TypeError, UnicodeError):
        raise _invalid() from None
    if len(wire) > _MAX_BYTES:
        raise KbWriteFailure("kb_draft_too_large", 413, "本次提交过大，请将资料分成较小的草稿。")
    return json.loads(wire)


def _request(origin, method, path, headers, body=None):
    # http.client with debugging disabled does not emit request URLs to HTTPX/APM loggers.
    # In the build protocol even the path is a credential. Do not propagate upstream exceptions.
    post = method == "POST"
    endpoint = urlsplit(origin)
    cls = http.client.HTTPSConnection if endpoint.scheme == "https" else http.client.HTTPConnection
    conn = cls(endpoint.hostname, endpoint.port, timeout=12)
    conn.set_debuglevel(0)
    try:
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode() if post else None
        header = {"Accept":"application/json", "Accept-Encoding":"identity", **headers}
        if post:
            header["Content-Type"] = "application/json"
        conn.request(method, "/api/v1/"+path, body=data, headers=header)
        reply = conn.getresponse()
        if reply.status not in (200,201):
            if reply.status in (401,403,404):
                raise _denied()
            if reply.status in (400,409,413,422):
                raise _invalid()
            raise _unconfirmed(post)
        media = reply.getheader("Content-Type","").split(";")[0].strip().lower()
        if media != "application/json" and not (media.startswith("application/") and media.endswith("+json")):
            raise _unconfirmed(post)
        raw = reply.read(_MAX_BYTES+1)
        if len(raw) > _MAX_BYTES:
            raise _unconfirmed(post)
        encoding = reply.getheader("Content-Encoding","identity").lower().strip()
        if encoding == "gzip":
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as source:
                raw = source.read(_MAX_BYTES+1)
        elif encoding != "identity":
            raise _unconfirmed(post)
        if len(raw) > _MAX_BYTES:
            raise _unconfirmed(post)
        envelope = json.loads(raw)
        if not isinstance(envelope,dict) or type(envelope.get("code")) is not int:
            raise _unconfirmed(post)
        if envelope["code"] != 0:
            status = envelope["code"] // 100
            if status in (401,403,404):
                raise _denied()
            if status in (400,409,413,422):
                raise _invalid()
            raise _unconfirmed(post)
        if not isinstance(envelope.get("data"),dict):
            raise _unconfirmed(post)
        return envelope["data"]
    except (OSError, EOFError, ValueError, RecursionError, http.client.HTTPException):
        raise _unconfirmed(post) from None
    finally:
        conn.close()


async def _call(origin, method, path, headers, body=None):
    return await asyncio.to_thread(_request, origin, method, path, headers, body)


def _eligible_repos(owner, identity, repos):
    user = identity.get("user", identity)
    if not isinstance(user,dict) or str(user.get("username","")).upper() != owner.upper():
        raise _denied()
    groups = ["mine"]
    # Only explicit upstream superadmin status grants the documented exception.
    # Ordinary visibility, a shared read role and local Maimi admin status are insufficient.
    if user.get("is_super_admin") is True or user.get("role") in ("super_admin","superadmin"):
        groups += ["shared","public"]
    seen = set()
    for group in groups:
        for item in repos.get(group,[]) if isinstance(repos.get(group),list) else ():
            code = item.get("code") if isinstance(item,dict) else None
            if _matches(_CODE, code) and code not in seen:
                seen.add(code)
                yield item


def _repo_for(owner, code, identity, repos):
    for item in _eligible_repos(owner,identity,repos):
        if item["code"] == code:
            return item
    raise _denied()


def _columns(manifest, table_name):
    tables = manifest.get("tables",[])
    if isinstance(tables,dict):
        tables = [{"table_name":k, **v} for k,v in tables.items() if isinstance(v,dict) and v.get("table_name",k) == k]
    if not isinstance(tables,list):
        return set()
    for table in tables:
        if isinstance(table,dict) and table.get("table_name",table.get("name")) == table_name:
            names = table.get("columns",table.get("fields",[]))
            if isinstance(names,dict):
                return set(names)
            if isinstance(names,list):
                columns = set()
                for item in names:
                    name = item.get("name",item.get("column_name")) if isinstance(item,dict) else item
                    if _matches(_COLUMN,name):
                        columns.add(name)
                return columns
    return set()


_BUILD = """import { Client } from '@elastic/elasticsearch';
export async function run(ctx) {
  const es = new Client({node: ctx.es.protocol + '://' + ctx.es.host + ':' + ctx.es.port,
    ...(ctx.es.username ? {auth: {username: ctx.es.username, password: ctx.es.password}} : {})});
  const index = ctx.manifest.index_name;
  try {
    const exists = await es.indices.exists({index});
    if (!(exists === true || exists.body === true)) {
      await es.indices.create({index, body:{settings: ctx.params.proposal.settings, mappings: ctx.params.proposal.mapping}});
    }
    let count = 0;
    const batch = Math.max(1, Math.min(Number(ctx.batchLimit) || 200, 500));
    while (true) {
      const result = await ctx.db.query('SELECT * FROM __TABLE__ ORDER BY __KEY__ LIMIT ? OFFSET ?', [batch,count]);
      const rows = Array.isArray(result[0]) ? result[0] : result;
      if (!rows.length) break;
      const body = rows.flatMap(row => [{index:{_index:index,_id:String(row['__PK__'])}}, row]);
      const bulk = await es.bulk({body});
      if ((bulk.body || bulk).errors) throw Error('KB_INDEX_ROWS_FAILED');
      count += rows.length;
    }
    await es.indices.refresh({index});
    return {rows_processed: count};
  } finally {await es.close();}
}"""


def _make_blueprint(p):
    table, key, title = p["table"], p["key_column"], p["title_column"]
    ddl, columns, meta, props = [], [], {}, {}
    for f in p["fields"]:
        name = f["name"]
        sql, es = _TYPES[f["type"]]
        required = name in (key,title)
        ddl.append(f"`{name}` {sql}" + (" NOT NULL" if required else ""))
        columns.append({"name":name, "type":sql, "not_null":required})
        meta[name] = {"label":f["label"], "semantic":{"integer":"number","boolean":"scalar"}.get(f["type"],f["type"]),
                      "searchable":f["type"] in ("text","keyword"), "filterable":f["type"] != "text"}
        props[name] = {"type":es}
    ddl.append(f"PRIMARY KEY (`{key}`)")
    script = _BUILD.replace("__TABLE__", f"`{table}`").replace("__KEY__", f"`{key}`").replace("__PK__",key)
    return {"repo":{"code":p["code"],"datasource_id":p["datasource_id"],"main_table":table,"key_column":key,"title_column":title},
            "tables":[{"table_name":table,"alias":table,"is_main":True,"join_column":"","relation_note":"",
                       "ddl":f"CREATE TABLE `{table}` ("+", ".join(ddl)+")","columns":columns,"field_meta":meta,"sample_rows":[]}],
            "es_proposal":{"index_name":table,"description":table,"settings":{"number_of_shards":1,"number_of_replicas":0},
                           "mapping":{"properties":props},"retrieval":{"full_text":[k for k,v in meta.items() if v["searchable"]],
                           "filterable":[k for k,v in meta.items() if v["filterable"]],"range":[],"aggregation":[],"fuzzy":[]}},
            "scripts":[{"name":"build_main","type":"build","activate":True,"content":script}]}


def _session_matches(data, repo, p):
    nested = data.get("repo")
    info = nested if isinstance(nested,dict) else data
    code, rid = info.get("code",info.get("repo_code")), info.get("id",info.get("repo_id"))
    if code is not None and code != p["code"]:
        return False
    if rid is not None and (not _number(rid) or rid != repo.get("id")):
        return False
    if code is None and rid is None:
        return False
    ds = info.get("datasource_id",data.get("datasource_id",repo.get("datasource_id")))
    if not _number(ds) or ds != p["datasource_id"]:
        return False
    # The callback replaces the whole blueprint. This operation only initializes empty drafts.
    return "blueprint" in data and data["blueprint"] in (None,{}) and not data.get("versions")


def _receipt(action, data, p):
    if action == "basic_document":
        if (not _number(data.get("id")) or not _number(data.get("chunk_count")) or not _number(data.get("content_chars"))
                or data.get("doc_title",p["doc_title"]) != p["doc_title"]):
            raise _unconfirmed(True)
        return {k:data[k] for k in ("id","chunk_count","content_chars")}
    if action == "insert_rows":
        count = next((data[k] for k in ("inserted","inserted_count","affected_rows","affected") if k in data),None)
        if not _number(count) or count != len(p["rows"]):
            raise _unconfirmed(True)
        return {"inserted":count}
    version = next((data[k] for k in ("version","version_no","version_id") if k in data),None)
    if not _number(version):
        raise _unconfirmed(True)
    return {"version":version}


async def _context(actor, svc, binding_fingerprint):
    owner = actor.user_no
    await svc.require_readonly_access(actor, AUTHORING)
    bound = await svc.store.ew_binding(owner, KNOWLEDGE)
    if binding_fingerprint is not None and (not _matches(re.compile(r"[0-9a-f]{64}"), binding_fingerprint) or not isinstance(bound,str)
            or not hmac.compare_digest(hashlib.sha256(bound.encode()).hexdigest(), binding_fingerprint)):
        raise KbWriteFailure("kb_key_changed",409,"个人密钥已经改变，请重新核对并确认。")
    secret = svc.unseal(owner,bound) if bound else None
    if (not isinstance(secret,dict) or secret.get("purpose") != "ew-api-key" or secret.get("connector") != KNOWLEDGE
            or not valid_personal_key(secret.get("key"))):
        raise KbWriteFailure("kb_personal_key_missing",409,"请先在麦米绑定本人知识库平台的个人 API Key。")
    try:
        origin = origin_for(KNOWLEDGE)
    except ValueError:
        origin = None
    if not origin:
        raise KbWriteFailure("kb_not_configured",503,"麦米尚未配置知识库服务地址。")
    headers = {"X-API-Key":secret["key"]}
    identity, repos = await asyncio.gather(_call(origin,"GET","auth/me",headers),_call(origin,"GET","kb/my-repos",headers))
    return owner, bound, origin, headers, identity, repos


async def _still_bound(actor, svc, owner, bound):
    await svc.require_readonly_access(actor, AUTHORING)
    if await svc.store.ew_binding(owner, KNOWLEDGE) != bound:
        raise KbWriteFailure("kb_key_changed",409,"个人密钥已经改变，请重新核对并确认。")


async def list_write_targets(actor, svc, *, result_offset=0, result_snapshot=None):
    """Return exact EW repository codes and supported operations for this employee only."""
    try:
        owner,bound,_,headers,identity,repos = await _context(actor,svc,None)
        actions = {("basic","published"):["basic_document"], ("deep","draft"):["blueprint"],
                   ("deep","published"):["insert_rows"]}
        items = []
        for repo in _eligible_repos(owner,identity,repos):
            mode, status = repo.get("mode"),repo.get("status")
            if not isinstance(mode,str) or not isinstance(status,str) or (mode,status) not in actions:
                continue
            code, name = repo["code"],repo.get("name")
            items.append({"code":code,"name":name if isinstance(name,str) else code,"mode":mode,"status":status,
                          "actions":actions[mode,status]})
        await _still_bound(actor,svc,owner,bound)
        # Re-read rights and identity on every page. Never store a list of writable
        # targets in a client cursor, nor truncate the target the employee chooses.
        result = {"items": items, "total": len(items), "truncated": False}
        encoded = json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False)
        if json.dumps(headers["X-API-Key"], ensure_ascii=False)[1:-1] in encoded:
            raise EwFailure("ew_invalid_response")
        query = (AUTHORING, "list_write_targets", owner, hashlib.sha256(bound.encode()).hexdigest())
        return _result_window(result, encoded, query, result_offset, result_snapshot)
    except (KbWriteFailure, EwFailure):
        raise
    except Exception as exc:
        if getattr(exc,"status",None) in (401,403):
            raise _denied() from None
        raise _unconfirmed(False) from None


async def _prepare(actor, svc, action, p, parse_binding, binding_fingerprint):
    owner,bound,origin,headers,identity,repos = await _context(actor,svc,binding_fingerprint)
    repo = _repo_for(owner,p["code"],identity,repos)
    if action == "blueprint":
        if repo.get("status") != "draft" or repo.get("mode") != "deep":
            raise _denied()
        binding = svc.unseal(owner,parse_binding) if parse_binding else None
        if (not isinstance(binding,dict) or binding.get("purpose") != "ew-kb-parse" or binding.get("connector") != KNOWLEDGE
                or binding.get("code") != p["code"] or not _matches(re.compile(r"[a-fA-F0-9]{64}"),binding.get("token"))):
            raise KbWriteFailure("kb_parse_binding_missing",409,"请先绑定 EW 为这个草稿库签发的解析令牌。")
        token = binding["token"]
        headers = {"X-KB-Parse-Token":token}
        prefix = f"kb/build/{token}/"
        ctx = await _call(origin,"GET",prefix+"session",headers)
        if not _session_matches(ctx,repo,p):
            raise KbWriteFailure("kb_build_scope_changed",409,"请核对构建令牌对应的知识库、数据源及现有方案。")
        path, body = prefix+"blueprint", _make_blueprint(p)
    else:
        if repo.get("status") != "published" or repo.get("mode") != ("basic" if action == "basic_document" else "deep"):
            raise _denied()
        prefix = "kb/"+p["code"]+"/"
        if action == "basic_document":
            path = prefix+"basic-docs"
            body = {k:v for k,v in p.items() if k != "code"}
        else:
            manifest = await _call(origin,"GET",prefix+"manifest",headers)
            fields = _columns(manifest,p["table"])
            if not fields or any(row.keys()-fields for row in p["rows"]):
                raise KbWriteFailure("kb_field_mismatch",409,"表或字段与 EW 当前发布的结构不一致，请重新核对。")
            path, body = prefix+"tables/"+p["table"]+"/rows/batch", {"mode":"insert","rows":p["rows"]}
    await _still_bound(actor,svc,owner,bound)
    return origin, path, headers, body


async def write_confirmed(actor, svc, action, payload, *, parse_binding=None, binding_fingerprint=None):
    """Caller must atomically claim the employee-confirmed draft before entering this method."""
    p = validate_draft(action,payload)
    try:
        origin, path, headers, body = await _prepare(actor,svc,action,p,parse_binding,binding_fingerprint)
    except KbWriteFailure:
        raise
    except Exception as exc:
        if getattr(exc,"status",None) in (401,403):
            raise _denied() from None
        raise _unconfirmed(False) from None
    try:
        data = await _call(origin,"POST",path,headers,body)
    except KbWriteFailure:
        raise
    except Exception:
        raise _unconfirmed(True) from None
    return {"code":p["code"],"action":action, **_receipt(action,data,p)}
