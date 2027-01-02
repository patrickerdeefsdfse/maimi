"""Read-only adapters for the managed material catalog and approved public knowledge bases."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
import zlib
from pathlib import Path
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from .ew_origin import origin_for
from .ew_tls import certificate_failure, observe_login


MATERIAL = "material-selection"
KNOWLEDGE = "enterprise-knowledge"
KEY_FILES = {MATERIAL: "MAIMI_EW_MATERIAL_API_KEY_FILE", KNOWLEDGE: "MAIMI_EW_KB_API_KEY_FILE"}
MAX_BODY = 2 * 1024 * 1024
TIMEOUT = httpx.Timeout(6, connect=2, pool=2)
_client: httpx.AsyncClient | None = None

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}$")]
ItemCode = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class ResultWindow(Input):
    """Gateway-only continuation within a single upstream result page."""
    result_offset: int = Field(default=0, ge=0, le=MAX_BODY, description="首查省略。续查沿用原条件及页码，复制 continuation 中的两个字段。")
    result_snapshot: str | None = Field(default=None, pattern=r"^[0-9a-f]{24}$")

    @model_validator(mode="after")
    def paired_continuation(self):
        if bool(self.result_offset) != (self.result_snapshot is not None):
            raise ValueError("Incomplete continuation")
        return self


class Categories(ResultWindow):
    category: ShortText | None = None


class Page(ResultWindow):
    page: int = Field(default=1, ge=1, le=1000)
    page_size: int = Field(default=10, ge=1, le=50)


class Parameter(Input):
    param: ShortText
    op: Literal["eq", "ne", "contains", "starts_with", "ends_with", "gt", "gte", "lt", "lte",
                "between", "empty", "not_empty"]
    value: ShortText | int | float | bool | None = None
    value2: ShortText | int | float | None = None

    @model_validator(mode="after")
    def operands(self):
        if self.op not in ("empty", "not_empty") and self.value is None:
            raise ValueError("value required")
        if self.op == "between" and self.value2 is None:
            raise ValueError("upper bound required")
        return self


class Materials(Page):
    q: Query | None = None
    q_mode: Literal["auto", "exact", "prefix", "fuzzy"] | None = None
    scope: Literal["material", "datasheet_only"] | None = None
    facets: list[Literal["manufacturer_name", "category", "m8_grade"]] | None = Field(
        default=None, min_length=1, max_length=3, description="按厂商、分类或优选等级统计本次候选。")
    sort: Literal["relevance", "m8_grade", "purchase_qty", "part_number"] | None = None
    category: ShortText | None = None
    manufacturers: list[ShortText] = Field(default_factory=list, max_length=12)
    m8_only_preferred: bool = False
    param_filters: list[Parameter] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def require_criteria(self):
        if not any((self.q, self.category, self.manufacturers, self.param_filters)):
            raise ValueError("search criteria required")
        if self.facets and len(self.facets) != len(set(self.facets)):
            raise ValueError("duplicate facet")
        return self


class Component(ResultWindow):
    id: int = Field(ge=1, le=2**53-1)


class Replacements(ResultWindow):
    item_code: ItemCode
    direction: Literal["out", "in"] = "out"
    page: int | None = Field(default=None, ge=1, le=1000)
    page_size: int | None = Field(default=None, ge=1, le=50)


class Datasheets(Page):
    q: Query


class Datasheet(Input):
    item_code: ItemCode
    part_number: ShortText | None = None
    offset: int = Field(default=0, ge=0, le=MAX_BODY)
    limit: int = Field(default=4000, ge=1, le=8000)


class SearchKB(Page):
    code: Identifier
    keyword: Query


EW_ACTIONS = {
    MATERIAL: {
        "categories": (Categories, "查询分类；指定分类可查看可筛参数", False),
        "search_materials": (Materials, "按关键词、分类、参数范围或优选条件查物料", False),
        "component_detail": (Component, "按数字 ID 查物料基本信息和分类参数", False),
        "search_replacements": (Replacements, "按编码查替代关系、级别与数据来源", False),
        "search_datasheets": (Datasheets, "在规格书正文中检索关键词", False),
        "read_datasheet": (Datasheet, "按料号分段读取规格书正文，offset 和 limit 的单位是字符", False),
    },
    KNOWLEDGE: {
        "list_repos": (ResultWindow, "列出已批准且全员公开的已发布知识库", False),
        "search_kb": (SearchKB, "在所选公共知识库检索原文与来源", False),
    },
}

_ERRORS = {
    "ew_configuration_missing": (503, "企业数据服务尚未配置只读接口或凭据，请联系管理员。"),
    "ew_user_key_missing": (409, "请在麦米的「EW 个人密钥」中绑定这个平台的 API Key。"),
    "ew_login_unverified": (403, "EW 未确认当前工号的物料访问身份。首次使用请先在 EW 开通，已开通请联系管理员核对物料接口。"),
    "ew_login_expired": (401, "无法确认当前登录身份，请重新登录麦米。"),
    "ew_user_key_invalid": (409, "EW 拒绝了当前绑定的个人 API Key，请检查有效期和平台，再到「EW 个人密钥」更换。"),
    "ew_public_scope_missing": (503, "尚未配置企业允许检索的公共知识库，请联系管理员。"),
    "ew_review_missing": (503, "知识库写入复核入口未配置，请联系管理员。"),
    "ew_binding_unavailable": (503, "暂时无法核实个人绑定状态，请稍后重试。"),
    "ew_unknown_action": (404, "该技能未提供这项操作。"),
    "ew_invalid_arguments": (400, "查询参数不符合接口要求，请核对后重试。"),
    "ew_auth_failed": (503, "企业数据服务拒绝了服务身份，请管理员核对只读凭据。"),
    "ew_repo_denied": (403, "该知识库当前不在允许检索的公共库范围。"),
    "ew_access_denied": (403, "企业数据服务拒绝了这项只读查询。"),
    "ew_not_found": (404, "没有找到所选资料，或其规格书尚未解析。"),
    "ew_busy": (429, "企业数据服务当前繁忙，请稍后重试。"),
    "ew_timed_out": (504, "企业数据服务查询超时，请稍后重试。"),
    "ew_material_tls_expired": (502, "EW 物料服务证书已过期，本次未完成核验。请等待管理员续签后再查询。"),
    "ew_material_tls_invalid": (502, "EW 物料服务证书校验失败，本次未完成核验。请联系管理员检查证书。"),
    "ew_unavailable": (502, "企业数据服务暂不可用。"),
    "ew_invalid_response": (502, "企业数据服务返回了无法识别的结果。"),
    "ew_result_too_large": (413, "结果过大，请缩小查询范围。"),
    "ew_result_changed": (409, "当前页的查询条件或结果已有变化，请移除续查参数后重新读取这一页。"),
}


class EwFailure(Exception):
    def __init__(self, code: str):
        self.code = code
        self.status, self.message = _ERRORS[code]
        super().__init__(code)


def _configuration(plugin, personal_key=None):
    try:
        origin = origin_for(plugin)
        if not origin:
            raise ValueError()
        if personal_key is not None:
            if not valid_personal_key(personal_key):
                raise EwFailure("ew_user_key_invalid")
            return origin, personal_key
        path = Path(os.environ.get(KEY_FILES[plugin], ""))
        if not origin or not path.is_absolute() or not path.is_file():
            raise ValueError()
        # Kubernetes projected Secret volumes rotate through symlinks.
        with path.open("rb") as key_file:
            raw = key_file.read(4097)
        key = raw.decode("ascii").strip()
        if len(raw) > 4096 or not valid_personal_key(key):
            raise ValueError()
        return origin, key
    except (KeyError, ValueError, OSError):
        raise EwFailure("ew_configuration_missing") from None


def valid_personal_key(key):
    return isinstance(key, str) and re.fullmatch(r"[!-~]{8,4096}", key) is not None


def setup_issue(plugin, *, personal=False, bound=False, check_public_scope=True):
    """Project only a fixed configuration message into an authorized employee's catalog."""
    try:
        if personal:
            if not origin_for(plugin):
                raise EwFailure("ew_configuration_missing")
            if not bound:
                raise EwFailure("ew_user_key_missing")
        else:
            _configuration(plugin)
        if plugin == KNOWLEDGE and check_public_scope:
            _public_codes(optional=personal)
    except EwFailure as exc:
        return exc.message
    except ValueError:
        return _ERRORS["ew_configuration_missing"][1]
    return ""


def _pool():
    global _client
    if _client is None:
        _client = httpx.AsyncClient(trust_env=False, timeout=TIMEOUT, follow_redirects=False,
                                    limits=httpx.Limits(max_connections=16, max_keepalive_connections=8))
    return _client


async def close_ew_readonly():
    global _client
    client, _client = _client, None
    if client is not None:
        await client.aclose()


def _raise_status(status):
    code = {400: "ew_invalid_arguments", 401: "ew_auth_failed", 403: "ew_access_denied",
            404: "ew_not_found", 409: "ew_busy", 429: "ew_busy", 504: "ew_timed_out"}.get(status)
    raise EwFailure(code or "ew_unavailable")


async def _response_body(response):
    encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
    if encoding not in ("identity", "gzip"):
        raise EwFailure("ew_invalid_response")
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
    # Read gzip before httpx decoding so both transfer and decoded sizes are bounded.
    stream = response.aiter_raw(32768) if inflater else response.aiter_bytes(32768)
    wire_bytes = 0
    body = bytearray()
    try:
        async for chunk in stream:
            wire_bytes += len(chunk)
            if wire_bytes > MAX_BODY:
                raise EwFailure("ew_result_too_large")
            if inflater:
                chunk = inflater.decompress(chunk, MAX_BODY - len(body) + 1)
            if len(chunk) > MAX_BODY - len(body):
                raise EwFailure("ew_result_too_large")
            body.extend(chunk)
        if inflater and (not inflater.eof or inflater.unused_data):
            raise EwFailure("ew_invalid_response")
    except zlib.error:
        raise EwFailure("ew_invalid_response") from None
    return body


def _identity_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise EwFailure("ew_login_unverified")
    return obj


class _Reader:
    def __init__(self, plugin, trace_id, personal_key=None, *, login=None, credential=None):
        self.personal = personal_key is not None or login is not None
        self.deadline = None
        if login is not None:
            if plugin != MATERIAL or personal_key is not None or credential is None:
                raise EwFailure("ew_access_denied")
            self.origin, self.key = login.origin, credential.api_key
            self.deadline = credential.expires_at
        else:
            self.origin, self.key = _configuration(plugin, personal_key)
        self.headers = {"X-API-Key": self.key, "Accept": "application/json", "Accept-Encoding": "identity"}
        if re.fullmatch(r"[0-9a-fA-F]{32}", trace_id or ""):
            self.headers.update({"X-Trace-Id": trace_id, "X-Maimi-Trace-Id": trace_id})

    async def fetch(self, method, path, *, params=None, body=None):
        if self.deadline is not None and self.deadline <= time.time():
            raise EwFailure("ew_login_expired")
        # Build a fresh request so neither employee authorization nor upstream cookies are forwarded.
        request = httpx.Request(method, self.origin + "/api/v1/" + path, params=params, json=body,
                                headers=self.headers, extensions={"timeout": TIMEOUT.as_dict()})
        response = await _pool().send(request, stream=True, follow_redirects=False)
        try:
            if response.status_code != 200:
                if self.personal and response.status_code == 401:
                    raise EwFailure("ew_user_key_invalid")
                _raise_status(response.status_code)
            media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            if not (media_type == "application/json" or (media_type.startswith("application/") and media_type.endswith("+json"))):
                raise EwFailure("ew_invalid_response")
            wire = await _response_body(response)
            try:
                envelope = (json.loads(wire, object_pairs_hook=_identity_object)
                            if path == "auth/me" and self.deadline is not None else json.loads(wire))
            except (ValueError, RecursionError):
                raise EwFailure("ew_invalid_response") from None
            if not isinstance(envelope, dict) or type(envelope.get("code")) is not int:
                raise EwFailure("ew_invalid_response")
            if envelope["code"]:
                if self.personal and envelope["code"] // 100 == 401:
                    raise EwFailure("ew_user_key_invalid")
                _raise_status(envelope["code"] // 100)
            if not isinstance(envelope.get("data"), (list, dict)):
                raise EwFailure("ew_invalid_response")
            return envelope["data"]
        finally:
            await response.aclose()


# Only response fields relevant to the declared operation cross the gateway.
_MATERIAL_FIELDS = frozenset("""
    id component_basics_id item_code part_number manufacturer_name manufacturer category category_root root
    name name_cn label field param parameters params params_cn value value2 unit samples distribution
    key count is_select approx_value has_datasheet replacement_count m8_optimum_grade m8_grade
    device_description description category_name subcategory children total total_approximate page
    page_size has_more items categories summary parameters_cn variants replacement_summary
    by_level base direction replace_level data_source parameter_diff diff rule verdict flag base_value
    repl_value replacements base_part_number replace_part_number base_item_code replace_item_code level
    file_name md_page_count snippet excerpt highlight text source score page_number metadata spec_model
    file_pages md_parse_status datasheet component_id document_title title hits rows columns
    item_count parameter_name param_name name_en value_cn display_value highlights matched_text
    repl_item_code repl_part_number replacement_item_code replacement_part_number
""".split())
_DYNAMIC = {"params", "params_cn", "by_level", "highlight", "highlights"}
_RESULT_COLLECTIONS = ("items", "list", "replacements", "hits", "rows", "categories", "parameters")
_WINDOW_ROWS = 500
_MAX_FIELDS = 96
_PRIVATE_FIELD = re.compile(
    r"(?:token|apikey|accesskey|secret|passwd|password|credential|authorization|cookie|"
    r"private|internal|debug|traceid|stacktrace|rawquery|queryplan|connectionstring|"
    r"^acl|^accesscontrol|^permissions?|^hidden|^restricted|"
    r"url|uri$|filepath|storagepath|localpath|storagekey|objectkey|blobkey|"
    r"权限|令牌|口令|密码|密钥|凭据|私有|内部链接|访问地址|存储路径)"
)
_CONTROL_FIELDS = frozenset("""
    acl auth role roles grants scope scopes permissions visibility ispublic published ispublished ishidden
    isdraft publishstatus publicationstatus
    owner ownerid ownername uploader createdby updatedby hidden hiddenfields restrictedfields
    headers sql dsn authconfig config metadata env environment filesystem path href link links
    fileobj images attachments mine shared shares
""".split())
_REFERENCE = re.compile(r"(?:\b(?:[\w+.-]{1,20}://|(?:javascript|data):)|\\\\)[^\s<>\"']+", re.IGNORECASE)
_KB_FIELDS = frozenset("""
    id doc_id document_id file_id title doc_title document_title name source source_name file_name
    source_file page page_number page_no section location position chunk_id chunk_index
    content text chunk_text snippet excerpt summary body score relevance highlight
    highlights passage content_text document_name doc_name source_title doc_code filename chunks file_type remark
""".split())


def _business_field(key):
    if not key or len(key) > 100 or key.startswith("_") or not key.isprintable():
        return False
    compact = re.sub(r"[\W_]+", "", key.casefold())
    return bool(compact) and compact not in _CONTROL_FIELDS and not _PRIVATE_FIELD.search(compact)


def _check_public_row(value):
    for key, flag in value.items():
        name = re.sub(r"[\W_]+", "", key.casefold())
        if ((name == "visibility" and flag != "public")
                or (name in {"ishidden", "hidden", "isprivate", "private", "restricted"} and flag in (True, "true", "1"))
                or (name in {"ispublic", "ispublished", "published"} and flag not in (True, "true", "1"))
                or (name == "isdraft" and flag not in (False, "false", "0"))
                or (name in {"publishstatus", "publicationstatus"} and flag != "published")
                or (name in {"acl", "hiddenfields", "privatefields", "restrictedfields"} and flag)):
            raise EwFailure("ew_repo_denied")


def _project(value, fields, *, dynamic=False, depth=0, public_only=False, windowable=False):
    if depth > 7:
        raise EwFailure("ew_result_too_large")
    if isinstance(value, list):
        # Top-level catalogues can span more than one response. Keep the
        # original nested-array ceiling and fail explicitly on oversized rows.
        if len(value) > (5000 if windowable else _WINDOW_ROWS):
            raise EwFailure("ew_result_too_large")
        return [_project(v, fields, dynamic=dynamic, depth=depth+1, public_only=public_only) for v in value]
    if isinstance(value, dict):
        if public_only:
            _check_public_row(value)
        result = {}
        for key, v in value.items():
            if (key in fields or dynamic) and _business_field(key):
                if len(result) >= _MAX_FIELDS:
                    raise EwFailure("ew_result_too_large")
                child_dynamic = dynamic or (not public_only and key in _DYNAMIC)
                result[key] = _project(v, fields, dynamic=child_dynamic, depth=depth+1, public_only=public_only,
                                       windowable=windowable and depth == 0 and key in _RESULT_COLLECTIONS)
        return result
    if isinstance(value, str):
        # Apply filtering to the entire value before the whole-row size check.
        return _REFERENCE.sub("[链接已省略]", value)
    return value


def _published_row(row):
    # Public search items can have business-defined columns. Only scalar columns and
    # scalar arrays are dynamic; structures such as chunks use known citation/text fields.
    if not isinstance(row, dict):
        raise EwFailure("ew_invalid_response")
    result = _project(row, _KB_FIELDS, public_only=True)
    for key, value in row.items():
        if key in _KB_FIELDS or not _business_field(key) or isinstance(value, dict):
            continue
        if isinstance(value, list) and any(isinstance(item, (dict, list)) for item in value):
            continue
        if len(result) >= _MAX_FIELDS:
            raise EwFailure("ew_result_too_large")
        result[key] = _project(value, frozenset())
    if not result:
        raise EwFailure("ew_invalid_response")
    return result


def _public_codes(*, optional=False):
    configured = os.getenv("MAIMI_EW_KB_PUBLIC_CODES", "").strip()
    if optional and not configured:
        return None
    values = {s.strip() for s in configured.split(",") if s.strip()}
    if not values or len(values) > 500 or not all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}", x) for x in values):
        raise EwFailure("ew_public_scope_missing")
    return values


async def _public_repos(reader):
    approved = _public_codes(optional=reader.personal)
    restricted = getattr(reader, "repo_codes", None)
    if restricted is not None:
        approved = restricted if approved is None else approved & restricted
    data = await reader.fetch("GET", "kb/my-repos")
    if not isinstance(data, dict) or not isinstance(data.get("public"), list):
        raise EwFailure("ew_invalid_response")
    repos = {}
    for row in data["public"]:
        if not isinstance(row, dict) or not isinstance(row.get("code"), str):
            continue
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}", row["code"]):
            continue
        if (approved is not None and row["code"] not in approved) or row.get("visibility", "public") != "public" or row.get("status", "published") != "published":
            continue
        try:
            _check_public_row(row)
        except EwFailure:
            # A conflicting restriction overrides membership in the public group.
            continue
        repos[row["code"]] = {k: _REFERENCE.sub("[链接已省略]", row[k])
                              for k in ("code", "name", "description") if isinstance(row.get(k), str)}
    return repos, _search_status({}, data)


def _search_status(result, *sources):
    # Do not forward upstream diagnostic strings, query plans or error details.
    for source in sources:
        if not isinstance(source, dict):
            continue
        debug = source.get("debug")
        if source.get("degraded") is True or (isinstance(debug, dict) and debug.get("degraded") is True):
            return {"degraded": True, "warning": "检索服务已降级，结果可能不完整。即使本次返回空列表，也不能判断没有相关资料，请稍后重试。",
                    **result}
    if any(isinstance(source, dict) and source.get("degraded") is False for source in sources):
        return {**result, "degraded": False}
    return result


async def _knowledge(reader, action, args):
    repos, listing = await _public_repos(reader)
    if action == "list_repos":
        return {"items": list(repos.values()), **listing}
    code = args.pop("code")
    if code not in repos:
        raise EwFailure("ew_repo_denied")
    data = await reader.fetch("POST", f"kb/{code}/search", body=args)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise EwFailure("ew_invalid_response")
    # Recheck after an in-flight search so withdrawal of publication suppresses the result.
    fresh, recheck = await _public_repos(reader)
    if code not in fresh:
        raise EwFailure("ew_repo_denied")
    if len(data["items"]) > args["page_size"]:
        raise EwFailure("ew_invalid_response")
    rows = [_published_row(row) for row in data["items"]]
    result = {"repository": repos[code], "items": rows, "page": args["page"]}
    if type(data.get("total")) is int and data["total"] >= 0:
        result["total"] = data["total"]
    if type(data.get("has_more")) is bool:
        result["has_more"] = data["has_more"]
    return _search_status(result, data, listing, recheck)


def _search_hints(data, requested):
    """Project only documented summary fields, never internal aggregations or debug data."""
    hints = {}
    facets = data.get("facets")
    if isinstance(facets, dict):
        for name in requested or ():
            buckets = facets.get(name)
            if isinstance(buckets, list):
                counts = []
                for row in buckets[:50]:
                    if (not isinstance(row, dict) or not isinstance(row.get("key"), str)
                            or type(row.get("count")) is not int or row["count"] < 0):
                        continue
                    # A shortened key could match a different manufacturer or category.
                    if len(row["key"]) > 160:
                        hints["facets_partial"] = True
                        continue
                    counts.append({"key": _REFERENCE.sub("[链接已省略]", row["key"]), "count": row["count"]})
                hints.setdefault("facets", {})[name] = counts
                if len(buckets) > 50:
                    hints["facets_partial"] = True
    suggestions = data.get("suggestions")
    if isinstance(suggestions, list):
        hints["suggestions"] = [_REFERENCE.sub("[链接已省略]", text)
                                for text in suggestions[:5] if isinstance(text, str) and len(text) <= 200]
        if len(suggestions) > 5 or any(isinstance(text, str) and len(text) > 200 for text in suggestions[:5]):
            hints["suggestions_partial"] = True
    return hints


async def _material(reader, action, args):
    if action == "categories":
        data = await reader.fetch("GET", "search/metadata", params=args)
    elif action == "component_detail":
        path = f"components/{args['id']}"
        # Join at the call site without leaving orphaned requests running on failure.
        details = await asyncio.gather(reader.fetch("GET", path), reader.fetch("GET", path+"/parameters"),
                                       return_exceptions=True)
        for detail in details:
            if isinstance(detail, BaseException):
                raise detail
        return _search_status({"component": _project(details[0], _MATERIAL_FIELDS),
                               "parameters": _project(details[1], _MATERIAL_FIELDS, dynamic=True,
                                                      windowable=isinstance(details[1], list))}, *details)
    elif action == "read_datasheet":
        data = await reader.fetch("GET", "datasheets/md-text/" + args["item_code"],
                                  params={"part_number": args["part_number"]} if args.get("part_number") else None)
        if not isinstance(data, dict) or not isinstance(data.get("md_text"), str):
            raise EwFailure("ew_invalid_response")
        text = data["md_text"]
        start, stop = args["offset"], args["offset"] + args["limit"]
        if data.get("item_code") not in (None, args["item_code"]):
            raise EwFailure("ew_invalid_response")
        if not text.strip():
            raise EwFailure("ew_not_found")
        return _search_status({**_project(data, _MATERIAL_FIELDS), "md_text": text[start:stop], "offset": start,
                               "length": len(text), "next_offset": stop if stop < len(text) else None}, data)
    else:
        path = {"search_materials": "search/materials", "search_replacements": "search/replacements",
                "search_datasheets": "search/datasheets"}[action]
        data = await reader.fetch("POST", path, body=args)
    fields = _MATERIAL_FIELDS
    if action == "search_replacements":
        if not isinstance(data, dict) or not any(isinstance(data.get(k), list) for k in ("list", "items", "replacements")):
            raise EwFailure("ew_invalid_response")
        fields = fields | {"list"}
    projected = _project(data, fields, windowable=True)
    if data and not projected:
        raise EwFailure("ew_invalid_response")
    # A schema mismatch must not appear as an empty search to the employee.
    if action == "search_materials" and not (isinstance(data, dict) and isinstance(data.get("items"), list)):
        raise EwFailure("ew_invalid_response")
    if action == "search_materials":
        projected.update(_search_hints(data, args.get("facets")))
    if action == "categories" and not (isinstance(data, dict) and any(isinstance(data.get(k), list) for k in ("categories", "parameters"))):
        raise EwFailure("ew_invalid_response")
    if isinstance(projected, dict):
        for name in ("items", "hits", "replacements", "list"):
            rows = projected.get(name)
            if isinstance(rows, list) and any(not isinstance(row, dict) or not row for row in rows):
                raise EwFailure("ew_invalid_response")
    return _search_status(projected, data)


def _fits_tool(encoded):
    # The two MCP clients budget JS UTF-16 units. Leave room for the connector envelope.
    return len(encoded.encode("utf-8")) <= 192 * 1024 and len(encoded.encode("utf-16-le")) <= 86_000 * 2


def _result_window(result, encoded, query, offset, snapshot):
    fields = [k for k in _RESULT_COLLECTIONS if isinstance(result.get(k), list) and result[k]]
    if not offset and all(len(result[k]) <= _WINDOW_ROWS for k in fields) and _fits_tool(encoded):
        return result
    # Repeat the authorized query for each continuation. Bind the cursor to the
    # exact query, public projection and next index, without caching employee data.
    digest = hashlib.sha256(json.dumps(query, sort_keys=True, ensure_ascii=False).encode())
    digest.update(encoded.encode())
    if len(fields) > 1:
        # Previous cursors counted rows of only the largest collection.
        digest.update(b"\0multi-collection-v1")

    def cursor(index):
        state = digest.copy()
        state.update(str(index).encode("ascii"))
        return state.hexdigest()[:24]

    if offset and snapshot != cursor(offset):
        raise EwFailure("ew_result_changed")
    if not fields:
        raise EwFailure("ew_result_too_large")
    # The continuation counts rows across all collections in a fixed order.
    # Each window identifies the active collection and its field-local offset.
    # Do not repeat another collection as metadata or report it as empty.
    base = 0
    for field in fields:
        rows = result[field]
        if offset < base + len(rows):
            break
        base += len(rows)
    else:
        raise EwFailure("ew_result_changed")
    start = offset - base
    metadata = {key: value for key, value in result.items() if key not in fields}

    def window(stop):
        part = {"window": {"field": field, "offset": start, "count": stop - start, "page_rows": len(rows)}}
        if stop < len(rows) or field != fields[-1]:
            next_offset = base + stop
            part["continuation"] = {"result_offset": next_offset, "result_snapshot": cursor(next_offset)}
        return {**part, **metadata, field: rows[start:stop]}

    # Find the largest whole-row slice. Never send truncated JSON or advance the
    # upstream page until this one has been consumed.
    # A terminal slice lacks the cursor overhead, so check it independently.
    if len(rows) - start <= _WINDOW_ROWS:
        final = window(len(rows))
        if _fits_tool(json.dumps(final, ensure_ascii=False, allow_nan=False)):
            return final
    low, high, best = start + 1, min(len(rows) - 1, start + _WINDOW_ROWS), None
    while low <= high:
        stop = (low + high) // 2
        part = window(stop)
        if _fits_tool(json.dumps(part, ensure_ascii=False, allow_nan=False)):
            best = part
            low = stop + 1
        else:
            high = stop - 1
    if best is None:
        raise EwFailure("ew_result_too_large")
    return best


async def invoke_ew(connector: str, action: str, validated_args: dict, *, trace_id="", personal_key=None,
                    repo_codes=None, login=None) -> dict:
    spec = EW_ACTIONS.get(connector, {}).get(action)
    if not spec:
        raise EwFailure("ew_unknown_action")
    try:
        args = spec[0].model_validate(validated_args).model_dump(exclude_none=True)
    except ValidationError:
        raise EwFailure("ew_invalid_arguments") from None
    if login is not None and (connector != MATERIAL or personal_key is not None or repo_codes is not None):
        raise EwFailure("ew_access_denied")
    credential = await login.credential() if login is not None else None
    reader = _Reader(connector, trace_id, personal_key, login=login, credential=credential)
    reader.repo_codes = repo_codes
    offset = args.pop("result_offset", 0)
    snapshot = args.pop("result_snapshot", None)
    operation = _knowledge if connector == KNOWLEDGE else _material
    try:
        async with asyncio.timeout(20 if connector == KNOWLEDGE else 15):
            if login is not None:
                await login.verify(reader)
                observe_login(login.origin, None)
            data = await operation(reader, action, dict(args))
            if login is not None:
                await login.authorize()
                if credential.expires_at <= time.time():
                    raise EwFailure("ew_login_expired")
        result = data if isinstance(data, dict) else {"items": data}
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True)
        if json.dumps(reader.key, ensure_ascii=False)[1:-1] in encoded:
            raise EwFailure("ew_invalid_response")
        if not issubclass(spec[0], ResultWindow):
            if not _fits_tool(encoded):
                raise EwFailure("ew_result_too_large")
            return result
        return _result_window(result, encoded, (connector, action, args), offset, snapshot)
    except EwFailure as exc:
        if login is not None and exc.code == "ew_user_key_invalid":
            raise EwFailure("ew_login_unverified") from None
        raise
    except (httpx.TimeoutException, asyncio.TimeoutError):
        raise EwFailure("ew_timed_out") from None
    except httpx.HTTPError as exc:
        if connector == MATERIAL:
            reason = certificate_failure(exc)
            if reason in ("expired", "invalid"):
                if login is not None:
                    observe_login(login.origin, reason)
                raise EwFailure("ew_material_tls_" + reason) from None
        raise EwFailure("ew_unavailable") from None
    except (UnicodeError, ValueError, RecursionError):
        raise EwFailure("ew_invalid_response") from None
