"""Heatsink profile library, allowlist permissions and content-addressed drawings.

The gateway replicas serialize mutations with a transaction-scoped PG advisory
lock. No database schema changes. Directory lookup, ACLs and library metadata
are refreshed on each operation via close-to-open file checks. User-supplied
filenames never become filesystem paths.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
from threading import Lock
import xml.etree.ElementTree as ET

from . import materials_identity as identity, materials_store as library


ROOT = library.ROOT.parent / ".heatsink-v1"
LIMITS = {
    "library": 32 * library.MIB,
    "assets": 8 * library.MIB,
    "access": 4 * library.MIB,
    "admins": 4096,
}
MAX_ASSET_BYTES = 8 * library.MIB
MIN_FREE = 10 * 1024 * library.MIB
MAX_PROFILES = 12000
MAX_IMPORT_PROFILES = 5000
MAX_IMPORT_ASSETS = 3000
ASSET_ID = re.compile(r"[0-9a-f]{32}")
ROLES = ("read", "edit")
DEFAULT_ENTRY = {"role": "read", "disabled": False, "note": ""}
CLASS_LABEL = {"A": "A类优选", "B": "B类常规", "C": "C类慎用"}
MFR_ORDER = ("麦格米特", "示例厂家甲", "示例厂家乙", "示例厂家丙", "示例厂家丁")
ALLOWED_IMAGE_MIMES = {
    "image/svg+xml": ".svg",
    "image/jpeg": ".jpg",
    "image/png": ".png",
}
_FORBIDDEN_SVG_TAGS = frozenset({
    "script", "foreignobject", "iframe", "object", "embed",
    "audio", "video", "animate", "animatemotion", "animatetransform",
    "set", "handler", "listener", "meta", "link", "base",
})
_CODE_MXC_SHORT = re.compile(r"^[ABC]\d+$")
_CODE_MXC_FULL = re.compile(r"^MXC-[ABC]\d+$")
_CODE_VENDOR = re.compile(r"^[\u4e00-\u9fa5A-Z0-9#._\-/（）()\s]+$")
_ID_VALID = re.compile(r"^[A-Z0-9#_.\-\u4e00-\u9fa5]+$", re.I)
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")


def today_iso() -> str:
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def require(ok: bool, message: str = "请核对提交的内容。") -> None:
    if not ok:
        library.reject(400, message)


def allow(ok: bool, message: str = "当前账号没有此操作权限。") -> None:
    if not ok:
        library.reject(403, message)


def employee(user: object) -> bool:
    return isinstance(user, str) and identity._EMPLOYEE.fullmatch(user) is not None


def clean_text(value: object, maximum: int = 500, *, allow_newline: bool = False) -> str:
    require(isinstance(value, str) and len(value) <= maximum and not _CTRL.search(value),
            f"请输入不超过 {maximum} 字的有效文本。")
    out = value.replace("\r\n", "\n").replace("\r", "\n")
    if not allow_newline:
        out = out.replace("\n", " ")
    return out.strip()


@contextmanager
def locked():
    from .db_pool import transaction
    with transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(165202612, 3018101)")
        yield


def _read_doc(name: str) -> dict:
    library.check_file(ROOT, 0o700)
    data = library.read_doc(ROOT / (name + ".json"), LIMITS[name])
    if name != "admins" and data.get("version") != 1:
        raise ValueError("invalid version: " + name)
    return data


def _encode_doc(name: str, state: dict) -> bytes:
    data = json.dumps(state, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(data) > LIMITS[name]:
        library.reject(507, "型材库数据已超过容量上限，请联系管理员。")
    return data


def _save_doc(name: str, state: dict | bytes) -> None:
    data = state if isinstance(state, bytes) else _encode_doc(name, state)
    path, tmp = ROOT / (name + ".json"), ROOT / ("pending-" + library.uid())
    try:
        with tmp.open("xb") as fp:
            os.chmod(tmp, 0o600)
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
        tmp.chmod(0o400)
        if os.name == "nt" and path.exists():
            path.chmod(0o600)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            if os.name == "nt":
                tmp.chmod(0o600)
            tmp.unlink()


def _store_object(raw: bytes) -> tuple[str, str]:
    require(0 < len(raw) <= MAX_ASSET_BYTES, "预览图体积超出限制（单张最大 8 MiB）。")
    digest = hashlib.sha256(raw).hexdigest()
    key = digest[:32]
    obj_dir = ROOT / "objects"
    library.check_file(obj_dir, 0o700)
    target = obj_dir / key
    if target.exists():
        info = library.check_file(target, 0o400)
        if info.st_size != len(raw) or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError("object hash collision")
        return key, digest
    tmp = obj_dir / ("pending-" + library.uid())
    try:
        with tmp.open("xb") as fp:
            os.chmod(tmp, 0o600)
            fp.write(raw)
            fp.flush()
            os.fsync(fp.fileno())
        tmp.chmod(0o400)
        if os.name == "nt" and target.exists():
            target.chmod(0o600)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            if os.name == "nt":
                tmp.chmod(0o600)
            tmp.unlink()
    return key, digest


def load_admins() -> list[str]:
    doc = _read_doc("admins")
    admins = doc.get("admins")
    if (not isinstance(admins, list) or not 1 <= len(admins) <= 20
            or not all(employee(u) for u in admins) or len(set(admins)) != len(admins)):
        raise ValueError("invalid admins.json")
    return sorted(admins)


def load_access() -> dict:
    acl = _read_doc("access")
    if (type(acl.get("revision")) is not int or acl["revision"] < 1
            or not isinstance(acl.get("users"), dict)):
        raise ValueError("invalid access.json")
    for user, entry in acl["users"].items():
        if (not employee(user) or not isinstance(entry, dict)
                or set(entry) != set(DEFAULT_ENTRY)
                or entry["role"] not in ROLES
                or type(entry["disabled"]) is not bool
                or not isinstance(entry["note"], str) or len(entry["note"]) > 80):
            raise ValueError("invalid access entry")
    return acl


def permissions(user: str) -> tuple[dict, dict, list[str]]:
    if not employee(user):
        raise ValueError("invalid user")
    admins = load_admins()
    acl = load_access()
    is_admin = user in admins
    entry = acl["users"].get(user)
    if is_admin:
        me = dict(user=user, admin=True, read=True, edit=True, role="admin")
    elif entry is not None:
        can_read = not entry["disabled"]
        can_edit = can_read and entry["role"] == "edit"
        me = dict(user=user, admin=False, read=can_read, edit=can_edit,
                  role="disabled" if entry["disabled"] else entry["role"])
    else:
        me = dict(user=user, admin=False, read=False, edit=False, role="none")
    return me, acl, admins


def list_access(me: dict, acl: dict, admins: list[str]) -> dict:
    allow(me["admin"])
    admin_set = set(admins)
    rows = []
    seen = set()
    for u in admins:
        entry = acl["users"].get(u, DEFAULT_ENTRY)
        rows.append(dict(user=u, admin=True, role="edit", disabled=False, note=entry.get("note", "")))
        seen.add(u)
    for u, entry in sorted(acl["users"].items()):
        if u in seen:
            continue
        rows.append(dict(user=u, admin=u in admin_set, role=entry["role"],
                         disabled=entry["disabled"], note=entry["note"]))
    return dict(revision=acl["revision"], admins=admins, users=rows)


def mutate_access(me: dict, acl: dict, admins: list[str], payload: dict) -> dict:
    allow(me["admin"])
    library.verify(acl, payload)
    action = payload.get("action")
    users = payload.get("users")
    require(isinstance(users, list) and 1 <= len(users) <= 200
            and all(employee(u) for u in users) and len(set(users)) == len(users),
            "请填写 1 至 200 个不同的有效工号（M 后接 8 位数字）。")
    admin_set = set(admins)
    protected = [u for u in users if u in admin_set]
    require(not protected, "固定管理员权限受保护，不可修改、停用或移出：" + ", ".join(protected))
    extras = set(payload) - {"action", "users", "revision"}
    require(action in ("add", "set", "disable", "restore", "remove"), "不支持的权限操作。")
    if action in ("add", "set"):
        require(extras <= {"role", "disabled", "note"}, "包含无效的权限字段。")
        if "role" in payload:
            require(payload["role"] in ROLES, "角色仅支持查看（read）或维护（edit）。")
        if "disabled" in payload:
            require(type(payload["disabled"]) is bool, "停用标记必须为布尔值。")
        note = clean_text(payload["note"], 80) if "note" in payload else None
        for u in users:
            entry = acl["users"].get(u, dict(DEFAULT_ENTRY)).copy()
            if "role" in payload:
                entry["role"] = payload["role"]
            if action == "add" and "disabled" not in payload:
                entry["disabled"] = False
            elif "disabled" in payload:
                entry["disabled"] = payload["disabled"]
            if note is not None:
                entry["note"] = note
            acl["users"][u] = entry
    else:
        require(not extras, "该操作不接受额外参数。")
        if action == "remove":
            for u in users:
                acl["users"].pop(u, None)
        else:
            missing = [u for u in users if u not in acl["users"]]
            require(not missing, "以下工号尚未在授权名单中，请先添加：" + ", ".join(missing[:10]))
            for u in users:
                acl["users"][u]["disabled"] = (action == "disable")
    acl["revision"] += 1
    _save_doc("access", acl)
    return dict(ok=True, revision=acl["revision"], count=len(acl["users"]))


def sanitize_svg(text: str) -> bytes:
    require(isinstance(text, str) and 0 < len(text.encode("utf-8")) <= MAX_ASSET_BYTES,
            "SVG 文件为空或超过 8 MiB 限制。")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)\b", text, re.I):
        library.reject(400, "SVG 包含不安全的 DTD 声明。")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        library.reject(400, "不是有效的 SVG 文件。")
    local = root.tag.rsplit("}", 1)[-1].lower()
    require(local == "svg", "根节点必须为 svg。")

    def clean_elem(elem: ET.Element) -> None:
        for child in list(elem):
            tag = child.tag.rsplit("}", 1)[-1].lower() if isinstance(child.tag, str) else ""
            if not tag or tag in _FORBIDDEN_SVG_TAGS:
                elem.remove(child)
            else:
                clean_elem(child)
        for attr in list(elem.attrib):
            aname = attr.rsplit("}", 1)[-1].lower()
            aval = elem.attrib[attr]
            if aname.startswith("on"):
                del elem.attrib[attr]
                continue
            if aname in ("href", "src", "action", "formaction"):
                v = aval.strip().lower()
                if not v.startswith("#"):
                    del elem.attrib[attr]
                continue
            if "javascript:" in aval.lower() or "vbscript:" in aval.lower() or "expression(" in aval.lower():
                del elem.attrib[attr]

    clean_elem(root)
    if not root.tag.startswith("{"):
        root.set("xmlns", "http://www.w3.org/2000/svg")
    else:
        ET.register_namespace("", "http://www.w3.org/2000/svg")
    raw = ET.tostring(root, encoding="utf-8", xml_declaration=False)
    require(0 < len(raw) <= MAX_ASSET_BYTES, "清理后的 SVG 超出大小限制。")
    return raw


def decode_data_url_image(data_url: str) -> tuple[bytes, str]:
    require(isinstance(data_url, str) and data_url.startswith("data:image/"), "无效的图片数据格式。")
    head, sep, body = data_url.partition(",")
    require(sep == "," and ";base64" in head, "仅支持 base64 编码的图片数据。")
    mime = head[5:].split(";", 1)[0].strip().lower()
    require(mime in ("image/jpeg", "image/png"), "仅支持 PNG 或 JPEG 预览图。")
    try:
        raw = base64.b64decode(body, validate=True)
    except Exception:
        library.reject(400, "图片 base64 解码失败。")
    require(0 < len(raw) <= MAX_ASSET_BYTES, "单张图片超过 8 MiB 限制。")
    if mime == "image/png":
        require(raw.startswith(b"\x89PNG\r\n\x1a\n"), "PNG 文件头校验失败。")
    elif mime == "image/jpeg":
        require(raw.startswith(b"\xff\xd8\xff"), "JPEG 文件头校验失败。")
    return raw, mime


def safe_asset_name(v: object) -> str | None:
    if not v or not isinstance(v, str):
        return None
    s = v.replace("\\", "/").strip()
    parts = [seg for seg in s.split("/") if seg and seg not in (".", "..")]
    if not parts or len(parts) > 3:
        return None
    joined = "/".join(parts)
    if len(joined) > 220 or _CTRL.search(joined):
        return None
    return joined


def _to_num(v: object) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        try:
            n = float(s)
            return n if math.isfinite(n) else None
        except ValueError:
            return None
    return None


def _arr_val(v: object, limit: int = 200) -> list[str]:
    if isinstance(v, list):
        items = [str(x).strip() for x in v if str(x).strip()]
    else:
        items = [x.strip() for x in re.split(r"[\s,，;；]+", str(v or "")) if x.strip()]
    return [x[:120] for x in items[:limit] if not _CTRL.search(x)]


def normalize_code(v: object) -> str:
    require(isinstance(v, str) and v.strip(), "型材编码不能为空。")
    raw = v.strip()
    s = re.sub(r"\s+", "", re.sub(r"[－—]", "-", raw.upper()))
    if _CODE_MXC_SHORT.fullmatch(s):
        return "MXC-" + s
    if _CODE_MXC_FULL.fullmatch(s):
        return s
    up = re.sub(r"[－—]", "-", raw.upper())
    require(2 <= len(up) <= 80 and bool(_CODE_VENDOR.fullmatch(up)) and bool(re.search(r"[A-Z0-9]", up)),
            "编码须为 MXC-A/B/C+数字（如 MXC-A99001）或合法厂家编码：" + raw[:40])
    return up


def series_of(p: dict) -> str:
    s = p.get("series")
    if s in ("A", "B", "C"):
        return s
    m = re.search(r"MXC-([A-Z])", str(p.get("code", "")))
    return m.group(1) if m else ""


def mfr_of(p: dict) -> str:
    return p.get("manufacturer") or "麦格米特"


def is_vendor(p: dict) -> bool:
    return p.get("source_type") == "vendor" or (bool(p.get("manufacturer")) and p.get("manufacturer") != "麦格米特")


def is_dep(p: dict) -> bool:
    return "deprecated" in (p.get("flags") or [])


def normalize_profile(raw: object) -> dict:
    require(isinstance(raw, dict), "型材记录格式不正确。")
    p = dict(raw)
    code = normalize_code(p.get("code"))
    pid = str(p.get("id") or code).strip().upper()
    require(1 <= len(pid) <= 100 and bool(_ID_VALID.fullmatch(pid)), "记录 ID 包含非法字符：" + pid[:40])
    mfr = clean_text(str(p.get("manufacturer") or "麦格米特"), 60) or "麦格米特"
    source_type = p.get("source_type") if p.get("source_type") in ("internal", "vendor") else (
        "internal" if mfr == "麦格米特" else "vendor"
    )
    m_ser = re.match(r"^MXC-([ABC])", code)
    series = m_ser.group(1) if m_ser else (p.get("series") if p.get("series") in ("A", "B", "C") else "B")
    class_label = clean_text(str(p.get("class_label") or CLASS_LABEL.get(series, "B类常规")), 40)
    nums = {}
    for k in ("w", "h", "spec_w", "spec_h", "area_mm2", "meter_kg_m", "fill_ratio",
              "fin_thickness_mm", "base_thickness_mm"):
        val = _to_num(p.get(k))
        if val is not None and val < 0:
            val = None
        nums[k] = val
    if nums["area_mm2"] is not None and nums["meter_kg_m"] is None:
        nums["meter_kg_m"] = round(nums["area_mm2"] * 2.7 / 1000.0, 4)
    if nums["fill_ratio"] is None and nums["area_mm2"] is not None and nums["w"] and nums["h"]:
        nums["fill_ratio"] = round(nums["area_mm2"] / (nums["w"] * nums["h"]), 3)
    if nums["spec_w"] is None:
        nums["spec_w"] = nums["w"]
    if nums["spec_h"] is None:
        nums["spec_h"] = nums["h"]
    spec_raw = clean_text(str(p.get("spec_raw") or (
        f"{nums['w']}*{nums['h']}" if nums["w"] is not None and nums["h"] is not None else ""
    )), 120)
    notes_raw = p.get("notes")
    if isinstance(notes_raw, list):
        notes = [clean_text(str(x), 400) for x in notes_raw[:30] if str(x).strip()]
    else:
        notes = [clean_text(x, 400) for x in re.split(r"[；\n]+", str(notes_raw or ""))[:30] if x.strip()]
    flags = [clean_text(str(x), 40) for x in (p.get("flags") or [])[:20] if isinstance(x, str) and x.strip()]
    dim_labels = [v for v in (_to_num(x) for x in (p.get("dim_labels") or [])[:40]) if v is not None]
    wave_fin = p.get("wave_fin") if p.get("wave_fin") in ("yes", "no", "unknown") else "unknown"
    wave_src = clean_text(str(p.get("wave_fin_source") or ("insufficient" if wave_fin == "unknown" else "manual")), 60)
    wave_conf = p.get("wave_fin_conf") if p.get("wave_fin_conf") in ("high", "medium", "low") else (
        "high" if wave_src == "note" else "medium"
    )
    thick_conf = clean_text(str(p.get("thickness_conf") or (
        "manual" if (nums["fin_thickness_mm"] is not None or nums["base_thickness_mm"] is not None) else "none"
    )), 40)
    cad_xy = None
    if isinstance(p.get("cad_xy"), list) and len(p["cad_xy"]) >= 2:
        cx, cy = _to_num(p["cad_xy"][0]), _to_num(p["cad_xy"][1])
        if cx is not None and cy is not None:
            cad_xy = [cx, cy]
    cell = None
    if isinstance(p.get("cell"), list) and len(p["cell"]) >= 4:
        cvals = [_to_num(x) for x in p["cell"][:4]]
        if all(x is not None for x in cvals):
            cell = cvals
    out = {
        "id": pid,
        "code": code,
        "series": series,
        "class_label": class_label,
        "letter": clean_text(str(p.get("letter") or ""), 20) or None,
        **nums,
        "spec_raw": spec_raw,
        "dim_source": clean_text(str(p.get("dim_source") or "manual"), 40),
        "area_conf": clean_text(str(p.get("area_conf") or ""), 40) or None,
        "form_group": clean_text(str(p.get("form_group") or "手工新增/未分组"), 60),
        "models": _arr_val(p.get("models")),
        "suppliers": _arr_val(p.get("suppliers")),
        "recommend_codes": _arr_val(p.get("recommend_codes")),
        "ref_codes": _arr_val(p.get("ref_codes")),
        "notes": notes,
        "flags": flags,
        "dim_labels": dim_labels,
        "thickness_conf": thick_conf,
        "wave_fin": wave_fin,
        "wave_fin_source": wave_src,
        "wave_fin_conf": wave_conf,
        "has_fins": p.get("has_fins") if isinstance(p.get("has_fins"), bool) else (
            True if nums["fin_thickness_mm"] is not None else None
        ),
        "fin_orientation": clean_text(str(p.get("fin_orientation") or ""), 40) or None,
        "manufacturer": mfr,
        "source_type": source_type,
        "vendor_series": clean_text(str(p.get("vendor_series") or ""), 80),
        "source_file": clean_text(str(p.get("source_file") or ""), 160),
        "vendor_material": clean_text(str(p.get("vendor_material") or ""), 60) or None,
        "vendor_finish": clean_text(str(p.get("vendor_finish") or ""), 60) or None,
        "vendor_seq": p.get("vendor_seq") if isinstance(p.get("vendor_seq"), (int, str)) else None,
        "svg": safe_asset_name(p.get("svg")),
        "preview": safe_asset_name(p.get("preview")),
        "cad_xy": cad_xy,
        "cell": cell,
        "dup_code": bool(p.get("dup_code", False)),
    }
    return out


def rebuild_meta_and_summary(meta: dict, profiles: list[dict]) -> tuple[dict, dict]:
    counts: dict[str, int] = {}
    for p in profiles:
        counts[p["code"]] = counts.get(p["code"], 0) + 1
    for p in profiles:
        p["dup_code"] = counts[p["code"]] > 1

    by_series: dict[str, int] = {}
    by_form: dict[str, dict[str, int]] = {}
    w_bands = {"0–20": 0, "20–40": 0, "40–60": 0, "60–100": 0, "100–150": 0, "≥150": 0}
    by_vendor_series: dict[str, int] = {}
    by_mfr: dict[str, int] = {}
    for p in profiles:
        mf = mfr_of(p)
        by_mfr[mf] = by_mfr.get(mf, 0) + 1
        if is_vendor(p):
            key = mf + " / " + (p.get("vendor_series") or "未分系列")
            by_vendor_series[key] = by_vendor_series.get(key, 0) + 1
        else:
            ser = series_of(p)
            by_series[ser] = by_series.get(ser, 0) + 1
            grp = p.get("form_group") or "未分组"
            by_form.setdefault(grp, {"A": 0, "B": 0, "C": 0})
            by_form[grp][ser] = by_form[grp].get(ser, 0) + 1
        w = p.get("w")
        if w is not None:
            band = ("0–20" if w < 20 else "20–40" if w < 40 else "40–60" if w < 60
                    else "60–100" if w < 100 else "100–150" if w < 150 else "≥150")
            w_bands[band] += 1

    next_meta = dict(meta or {})
    next_meta.pop("source_path", None)
    next_meta.update({
        "name": next_meta.get("name") or "麦格米特散热器型材库",
        "unique_codes": len(counts),
        "record_count": len(profiles),
        "meter_weight_count": sum(1 for p in profiles if p.get("meter_kg_m") is not None),
        "area_high_count": sum(1 for p in profiles if p.get("area_conf") == "high"),
        "area_medium_count": sum(1 for p in profiles if p.get("area_conf") == "medium"),
        "no_section_count": sum(1 for p in profiles if "no_section" in (p.get("flags") or [])),
        "fin_thickness_count": sum(1 for p in profiles if p.get("fin_thickness_mm") is not None),
        "base_thickness_count": sum(1 for p in profiles if p.get("base_thickness_mm") is not None),
        "wave_yes_count": sum(1 for p in profiles if p.get("wave_fin") == "yes"),
        "wave_no_count": sum(1 for p in profiles if p.get("wave_fin") == "no"),
        "wave_unknown_count": sum(1 for p in profiles if p.get("wave_fin") not in ("yes", "no")),
    })
    summary = {
        "by_series": by_series,
        "by_form": by_form,
        "w_bands": w_bands,
        "by_manufacturer": by_mfr,
        "by_vendor_series": by_vendor_series,
        "area_high": next_meta["area_high_count"],
        "area_medium": next_meta["area_medium_count"],
        "deprecated_count": sum(1 for p in profiles if is_dep(p)),
    }
    return next_meta, summary


def _asset_id_for(p: dict, assets_map: dict) -> tuple[str | None, str | None]:
    svg_name = p.get("svg")
    if svg_name and svg_name in assets_map:
        return assets_map[svg_name]["id"], "svg"
    prev_name = p.get("preview")
    if prev_name and prev_name in assets_map:
        return assets_map[prev_name]["id"], "image"
    return None, None


class Snapshot:
    """Read-only cached view of library.json + assets.json."""

    def __init__(self, doc: dict, assets_doc: dict):
        self.revision: int = doc["revision"]
        self.meta: dict = doc["meta"]
        self.profiles: list[dict] = doc["profiles"]
        self.rivets: dict = doc["rivets"]
        self.summary: dict = doc["summary"]
        # assets.json is an append-only index. Do not expose an unattached
        # object, including one staged by a writer interrupted before commit.
        linked = {p.get(field) for p in self.profiles for field in ("svg", "preview")}
        linked.update(x for x in (self.rivets.get("sheet_images") or []) if isinstance(x, str))
        self.assets_by_name = {k: v for k, v in assets_doc["files"].items() if k in linked}
        self.assets_by_id: dict[str, dict] = {}
        for name, entry in self.assets_by_name.items():
            self.assets_by_id[entry["id"]] = {**entry, "name": name}
        self.by_id: dict[str, dict] = {p["id"]: p for p in self.profiles}
        if len(self.by_id) != len(self.profiles):
            raise ValueError("duplicate profile ID")

        # Precompute client payload (minus per-user 'me') for fast serving.
        client_profiles = []
        for p in self.profiles:
            aid, akind = _asset_id_for(p, self.assets_by_name)
            item = dict(p)
            if aid:
                item["asset_id"] = aid
                item["asset_kind"] = akind
            client_profiles.append(item)
        rivets_client = dict(self.rivets)
        sheet_assets = []
        for entry in rivets_client.get("sheet_images") or []:
            if isinstance(entry, str) and entry in self.assets_by_name:
                sheet_assets.append(self.assets_by_name[entry]["id"])
        rivets_client["sheet_asset_ids"] = sheet_assets
        rivets_client.pop("sheet_images", None)
        body_dict = {
            "revision": self.revision,
            "meta": self.meta,
            "profiles": client_profiles,
            "rivets": rivets_client,
            "summary": self.summary,
        }
        raw = json.dumps(body_dict, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        # Strip leading '{' so we can prepend '{"me":<me>,' with zero re-encoding.
        assert raw.startswith(b"{")
        self._tail: bytes = raw[1:]
        self._payload_cache: dict[tuple, bytes] = {}
        self._cache_lock = Lock()

    def render_library(self, me: dict, compressed: bool) -> bytes:
        prefix = b'{"me":' + json.dumps(me, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b","
        if not compressed:
            return prefix + self._tail
        key = (me["user"], me["admin"], me["edit"], me["role"])
        with self._cache_lock:
            cached = self._payload_cache.get(key)
        if cached is None:
            cached = gzip.compress(prefix + self._tail, compresslevel=5, mtime=0)
            with self._cache_lock:
                # Keep one shared plain body and at most 8 MiB of personalized gzip.
                if len(cached) <= 8 * library.MIB:
                    while self._payload_cache and (len(self._payload_cache) >= 32 or
                            sum(map(len, self._payload_cache.values())) + len(cached) > 8 * library.MIB):
                        self._payload_cache.pop(next(iter(self._payload_cache)))
                    self._payload_cache[key] = cached
        return cached


_snap_lock = Lock()
_snap: tuple | None = None


def snapshot() -> Snapshot:
    global _snap
    with _snap_lock:
        library.check_file(ROOT, 0o700)
        lib_info = library.check_file(ROOT / "library.json", 0o400)
        ast_info = library.check_file(ROOT / "assets.json", 0o400)
        stamp = (
            ROOT,
            lib_info.st_dev, lib_info.st_ino, lib_info.st_size, lib_info.st_mtime_ns, lib_info.st_ctime_ns,
            ast_info.st_dev, ast_info.st_ino, ast_info.st_size, ast_info.st_mtime_ns, ast_info.st_ctime_ns,
        )
        if _snap is None or _snap[0] != stamp:
            _snap = (stamp, Snapshot(_read_doc("library"), _read_doc("assets")))
        return _snap[1]


def open_asset(asset_id: str) -> tuple[dict, object]:
    if not isinstance(asset_id, str) or not ASSET_ID.fullmatch(asset_id):
        library.miss()
    snap = snapshot()
    entry = snap.assets_by_id.get(asset_id)
    if not entry:
        library.miss()
    library.check_file(ROOT / "objects", 0o700)
    path = ROOT / "objects" / asset_id
    return entry, library.open_verified(path, entry)


def _publish(doc: dict, assets: dict, uploads: list[tuple[bytes, str, list[dict]]]) -> None:
    """Append immutable aliases, then publish all bindings with one library rename.

    Readers (including v1 clients after rollback) can resolve the old library
    throughout a write. Interrupted uploads can be retried with the same hashes.
    No existing alias is replaced, even when uploaded filenames collide.
    """
    files = assets["files"]
    pending: dict[str, bytes] = {}
    before = len(files)
    for raw, mime, targets in uploads:
        digest = hashlib.sha256(raw).hexdigest()
        name = "by-content/" + digest + ALLOWED_IMAGE_MIMES[mime]
        info = {"id": digest[:32], "mime": mime, "size": len(raw), "sha256": digest}
        if name in files and files[name] != info:
            raise ValueError("inconsistent drawing index")
        files[name] = info
        pending[digest] = raw
        field = "svg" if mime == "image/svg+xml" else "preview"
        for target in targets:
            target[field] = name
    doc["revision"] += 1
    encoded = _encode_doc("library", doc)
    index = None
    if len(files) != before:
        assets["revision"] += 1
        index = _encode_doc("assets", assets)
    # Same free-space floor as the materials library. Account for both atomic
    # replacements, and only charge a content-addressed object once on retry.
    needed = len(encoded) + (len(index) if index is not None else 0)
    if pending:
        objects = ROOT / "objects"
        library.check_file(objects, 0o700)
        needed += sum(len(raw) for digest, raw in pending.items()
                      if not (objects / digest[:32]).exists())
    if shutil.disk_usage(ROOT).free < MIN_FREE + needed:
        library.reject(507, "共享盘剩余空间不足，型材库未更新，请联系管理员。")
    for raw in pending.values():
        _store_object(raw)
    if index is not None:
        _save_doc("assets", index)
    _save_doc("library", encoded)


def _existing(doc: dict, rows: list[dict]) -> dict[str, dict]:
    by_id = {p["id"]: p for p in doc["profiles"]}
    if len(by_id) != len(doc["profiles"]):
        raise ValueError("duplicate profile ID")
    # Without an explicit ID a code can only replace one unambiguous row.
    by_code: dict[str, set[str]] = {}
    for p in by_id.values():
        by_code.setdefault(p["code"], set()).add(p["id"])
    for raw in rows:
        require(isinstance(raw, dict), "型材记录格式不正确。")
        if not str(raw.get("id") or "").strip():
            code = normalize_code(raw.get("code"))
            require(by_code.get(code, set()) <= {code} and
                    (code not in by_id or by_id[code]["code"] == code),
                    "该编码对应多个条目或不同记录 ID，请明确填写记录 ID。")
    return by_id


def upsert_profile(me: dict, payload: dict) -> dict:
    allow(me["edit"], "仅管理员或获授权的维护人员可编辑型材。")
    require(isinstance(payload, dict), "提交数据格式无效。")
    raw_profile = payload.get("profile")
    require(isinstance(raw_profile, dict), "缺少型材参数。")
    doc = _read_doc("library")
    library.verify(doc, payload)
    assets_doc = _read_doc("assets")
    existing = _existing(doc, [raw_profile])
    profile = normalize_profile(raw_profile)
    old = existing.get(profile["id"])
    if old:
        # The manual form does not edit CAD, status, recommendations or suppliers.
        merged = {**old, **raw_profile, "id": old["id"]}
        for k in ("w", "h"):
            if k in raw_profile and profile[k] != old.get(k):
                merged["spec_" + k] = profile[k]
                merged.pop("spec_raw", None)
                merged.pop("fill_ratio", None)
        if "area_mm2" in raw_profile and old.get("area_mm2") != profile["area_mm2"]:
            merged.pop("fill_ratio", None)
        profile = normalize_profile(merged)
    existing[profile["id"]] = profile
    require(len(existing) <= MAX_PROFILES, "型材记录数已达上限。")
    doc["profiles"] = list(existing.values())
    uploads = []
    if payload.get("svg_text") is not None:
        uploads.append((sanitize_svg(payload["svg_text"]), "image/svg+xml", [profile]))
    meta = dict(doc.get("meta") or {})
    meta["generated_at"] = today_iso()
    meta["updated_at"] = now_iso()
    meta["updated_by"] = me["user"]
    doc["meta"], doc["summary"] = rebuild_meta_and_summary(meta, doc["profiles"])
    _publish(doc, assets_doc, uploads)
    return dict(ok=True, id=profile["id"], code=profile["code"],
                revision=doc["revision"], record_count=len(doc["profiles"]))


def _import_profile(raw: dict, existing: dict[str, dict]) -> dict:
    """Merge only supplied values. A blank CSV or JSON cell never clears data."""
    require(isinstance(raw, dict), "型材记录格式不正确。")
    patch = {k: v for k, v in raw.items() if v is not None and v != []
             and (not isinstance(v, str) or v.strip())}
    require("id" not in patch or isinstance(patch["id"], str), "记录 ID 应为文本。")
    pid = str(patch.get("id") or normalize_code(patch.get("code"))).strip().upper()
    for field in ("svg", "preview"):
        if field in patch:
            require(bool(safe_asset_name(patch[field])), "图纸文件名无效。")
    for field, length in (("cad_xy", 2), ("cell", 4)):
        if field in patch:
            coords = patch[field]
            require(isinstance(coords, list) and len(coords) == length and
                    all(_to_num(v) is not None for v in coords), "图纸坐标格式无效。")
    old = existing.get(pid)
    for key in ("w", "h", "spec_w", "spec_h", "area_mm2", "meter_kg_m", "fill_ratio",
                "fin_thickness_mm", "base_thickness_mm"):
        if key in patch:
            value = _to_num(patch[key])
            require(value is not None and value >= 0, "尺寸、面积和重量应填写非负数。")
            patch[key] = value
    if not old:
        return normalize_profile(patch)
    # Keep independent fields exactly as stored, including original CAD data.
    merged = {**old, **patch}
    refresh = set(patch)
    for axis in ("w", "h"):
        if merged.get(axis) != old.get(axis):
            refresh.update(("spec_" + axis, "spec_raw", "fill_ratio"))
    if merged.get("area_mm2") != old.get("area_mm2"):
        refresh.add("fill_ratio")
        if old.get("meter_kg_m") is None or (old.get("area_mm2") is not None and
                old["meter_kg_m"] == round(old["area_mm2"] * 2.7 / 1000, 4)):
            refresh.add("meter_kg_m")
    if merged.get("manufacturer") != old.get("manufacturer"):
        refresh.add("source_type")
    if merged.get("code") != old.get("code") and normalize_code(merged["code"]) != old["code"]:
        refresh.update(("series", "class_label"))
    for key in refresh - patch.keys():
        merged.pop(key, None)
    result = normalize_profile(merged)
    return {**old, **{key: result[key] for key in refresh if key in result}}


def import_batch(me: dict, payload: dict) -> dict:
    allow(me["edit"], "仅管理员或获授权的维护人员可导入更新型材。")
    require(isinstance(payload, dict), "导入格式无效。")
    mode = payload.get("mode", "merge")
    require(mode in ("merge", "replace"), "导入模式仅支持 merge 或 replace。")
    if mode == "replace":
        allow(me["admin"], "整库替换仅限管理员操作。")
    doc = _read_doc("library")
    assets_doc = _read_doc("assets")
    library.verify(doc, payload)
    raw_profiles = payload.get("profiles") or []
    raw_svgs = payload.get("svg_map") or {}
    raw_images = payload.get("image_map") or {}
    require(isinstance(raw_profiles, list) and len(raw_profiles) <= MAX_IMPORT_PROFILES,
            f"单次最多导入 {MAX_IMPORT_PROFILES} 条型材记录。")
    require(isinstance(raw_svgs, dict) and isinstance(raw_images, dict), "预览图集合格式无效。")
    require(len(raw_svgs) + len(raw_images) <= MAX_IMPORT_ASSETS,
            f"单次最多导入 {MAX_IMPORT_ASSETS} 张预览图。")
    require(bool(raw_profiles or raw_svgs or raw_images), "没有可导入的记录或预览图。")

    merged_map = {} if mode == "replace" else _existing(doc, raw_profiles)
    normalized = [_import_profile(r, merged_map) for r in raw_profiles]
    if mode == "replace":
        require(len(normalized) > 0, "整库替换至少需要包含 1 条型材记录。")
    require(len({p["id"] for p in normalized}) == len(normalized), "导入的记录 ID 重复，请逐条指定唯一 ID。")

    explicit: dict[tuple[str, str], list[dict]] = {}
    named_targets = set()
    for raw, p in zip(raw_profiles, normalized):
        for field in ("svg", "preview"):
            if safe_asset_name(raw.get(field)) and p.get(field):
                explicit.setdefault((field, p[field]), []).append(p)
                named_targets.add((field, p["id"]))
        merged_map[p["id"]] = p

    next_profiles = list(merged_map.values())
    require(len(next_profiles) <= MAX_PROFILES, f"总记录数超过上限（{MAX_PROFILES}）。")
    by_stem: dict[str, set[str]] = {}
    for p in next_profiles:
        for value in (p["id"], p["code"]):
            by_stem.setdefault(value.upper(), set()).add(p["id"])

    uploads = []
    bound, seen_names = set(), set()
    for field, collection in (("svg", raw_svgs), ("preview", raw_images)):
        for k, v in collection.items():
            name = safe_asset_name(k)
            require(bool(name) and name not in seen_names, "图纸文件名无效或重复。")
            seen_names.add(name)
            targets = explicit.get((field, name))
            if not targets:
                # Never infer a target from a prefix or pick the first duplicate.
                stem = name.rsplit("/", 1)[-1].rsplit(".", 1)[0].upper()
                ids = by_stem.get(stem, set())
                require(len(ids) == 1, "无法唯一匹配图纸，请在记录中指定记录 ID 和预览文件名。")
                targets = [merged_map[next(iter(ids))]]
                require((field, targets[0]["id"]) not in named_targets,
                        "图纸文件名与记录中指定的文件名不一致。")
            for p in targets:
                key = (field, p["id"])
                require(key not in bound, "同一记录包含多个同类图纸，请核对文件名。")
                bound.add(key)
            if field == "svg":
                require(name.lower().endswith(".svg"), "SVG 文件名无效。")
                raw_bytes, mime = sanitize_svg(v), "image/svg+xml"
            else:
                raw_bytes, mime = decode_data_url_image(v)
            uploads.append((raw_bytes, mime, targets))

    meta = dict(payload.get("meta") if (mode == "replace" and isinstance(payload.get("meta"), dict))
                else (doc.get("meta") or {}))
    meta["generated_at"] = today_iso()
    meta["updated_at"] = now_iso()
    meta["updated_by"] = me["user"]
    doc["profiles"] = next_profiles
    doc["meta"], doc["summary"] = rebuild_meta_and_summary(meta, next_profiles)
    _publish(doc, assets_doc, uploads)
    return dict(ok=True, revision=doc["revision"], imported_profiles=len(normalized),
                imported_assets=len(uploads), record_count=len(next_profiles),
                unique_codes=doc["meta"]["unique_codes"])


# ---------- Shared Match & Search Engine (exact parity with web frontend) ----------

def _token_score(p: dict, tok: str) -> float:
    u = re.sub(r"[－—\s]", "-", tok.upper())
    code = p["code"].upper()
    if p["id"].upper() == u:
        return 10.0
    if u.isdigit():
        if re.search(r"MXC-[A-Z]0*" + re.escape(u) + r"$", code):
            return 5.0
        target_num = float(u)
        for sv in (p.get("w"), p.get("h"), p.get("spec_w"), p.get("spec_h")):
            if sv is not None and abs(float(sv) - target_num) < 1e-6:
                return 1.5
        if is_vendor(p):
            if u in re.split(r"[-_]", code):
                return 8.0
            vs = p.get("vendor_series") or ""
            if vs and (vs == u or vs.split("型材")[0] == u):
                return 3.0
        return 0.0
    if u.startswith("MXC"):
        nu = re.sub(r"^MXC-?", "MXC-", u)
        if code == nu:
            return 10.0
        if code.startswith(nu):
            return 6.0
        if nu in code:
            return 4.0
        compact = u.replace("-", "")
        if compact and compact in code.replace("-", ""):
            return 3.0
        return 0.0
    if code == u:
        return 10.0
    if re.fullmatch(r"[ABC]?\d+", u):
        nu = ("MXC-" + u) if u[0].isalpha() else u
        if code == nu:
            return 9.0
        if code.startswith(nu):
            return 5.0
    if len(u) >= 4 and code.startswith(u):
        return 6.0
    m2 = re.fullmatch(r"(\d+(?:\.\d+)?)[*×X](\d+(?:\.\d+)?)", u)
    if m2:
        a, b = float(m2.group(1)), float(m2.group(2))
        w, h = p.get("w"), p.get("h")
        if w is not None and h is not None and (
            (abs(w - a) < 0.5 and abs(h - b) < 0.5) or (abs(w - b) < 0.5 and abs(h - a) < 0.5)
        ):
            return 7.0
        if u.replace("×", "*") in re.sub(r"\s+", "", (p.get("spec_raw") or "").upper()):
            return 4.0
        return 0.0
    blob = " ".join([
        code, p.get("spec_raw") or "", " ".join(p.get("models") or []),
        " ".join(p.get("suppliers") or []), " ".join(p.get("notes") or []),
        " ".join(p.get("ref_codes") or []), " ".join(p.get("recommend_codes") or []),
        p.get("form_group") or "", p.get("class_label") or "",
        mfr_of(p), p.get("vendor_series") or "", p.get("source_file") or "",
    ]).upper()
    return 2.0 if u in blob else 0.0


def match_profiles(profiles: list[dict], opts: dict) -> tuple[list[dict], float | None, float]:
    length = float(opts.get("L") or 100.0)
    if length <= 0:
        length = 100.0
    dtol = max(0.01, float(opts.get("dtol") or 0.15))
    wtol = max(0.01, float(opts.get("wtol") or 0.25))
    dw_weight = min(1.0, max(0.0, 0.5 if opts.get("dwWeight") is None else float(opts["dwWeight"])))
    weight = opts.get("weight")
    wunit = opts.get("wunit") or "piece_g"
    target_meter = (float(weight) / length if wunit == "piece_g" else float(weight)) if (weight and weight > 0) else None
    classes = set(opts.get("classes") or ("A", "B"))
    mfrs = set(opts["mfrs"]) if opts.get("mfrs") else None
    inc_dep = bool(opts.get("incDep", False))
    geo = opts.get("geo") or {}
    orient_mode = opts.get("orient") or "normal"
    target_w = opts.get("W")
    target_h = opts.get("H")

    results = []
    for p in profiles:
        ser = series_of(p)
        if classes and ser not in classes:
            continue
        if not inc_dep and is_dep(p):
            continue
        if mfrs and mfr_of(p) not in mfrs:
            continue
        w = p.get("w") if p.get("w") is not None else p.get("spec_w")
        h = p.get("h") if p.get("h") is not None else p.get("spec_h")
        if w is None or h is None or "no_section" in (p.get("flags") or []):
            continue
        if geo.get("fin") is not None:
            if p.get("fin_thickness_mm") is None:
                continue
            if abs(p["fin_thickness_mm"] - geo["fin"]) / geo["fin"] > geo.get("finTol", 0.30):
                continue
        if geo.get("base") is not None:
            if p.get("base_thickness_mm") is None:
                continue
            if abs(p["base_thickness_mm"] - geo["base"]) / geo["base"] > geo.get("baseTol", 0.30):
                continue
        if geo.get("area") is not None:
            if p.get("area_mm2") is None:
                continue
            if abs(p["area_mm2"] - geo["area"]) / geo["area"] > geo.get("areaTol", 0.25):
                continue
        if geo.get("wave"):
            wf = p.get("wave_fin") or "unknown"
            if geo["wave"] == "known":
                if wf not in ("yes", "no"):
                    continue
            elif wf != geo["wave"]:
                continue

        if orient_mode == "rot90":
            orients = [(h, w, "旋转90°")]
        elif orient_mode == "any":
            orients = [(w, h, "正向")]
            if abs(w - h) > 1e-6:
                orients.append((h, w, "旋转90°"))
        else:
            orients = [(w, h, "正向")]

        best = None
        for pw, ph, oname in orients:
            dw = abs(pw - target_w) / target_w if (target_w and pw is not None) else None
            dh = abs(ph - target_h) / target_h if (target_h and ph is not None) else None
            if dw is not None and dh is not None:
                dim_err = 0.5 * (dw + dh)
            elif dw is not None:
                dim_err = dw
            elif dh is not None:
                dim_err = dh
            else:
                dim_err = 0.0
            dim_score = 100.0 * math.exp(-2.5 * ((dim_err / dtol) ** 2))
            meter = p.get("meter_kg_m")
            wm_dev = None
            wm_score = None
            if target_meter is not None and meter is not None and target_meter > 0:
                wm_dev = abs(meter - target_meter) / target_meter
                wm_score = 100.0 * math.exp(-2.5 * ((wm_dev / wtol) ** 2))
            if target_meter is not None and wm_score is not None:
                base = dw_weight * dim_score + (1.0 - dw_weight) * wm_score
            elif target_meter is not None:
                base = dim_score * 0.78
            else:
                base = dim_score
            pref_adj = 3.0 if ser == "A" else (-10.0 if ser == "C" else 0.0)
            rot_pen = 1.5 if oname == "旋转90°" else 0.0
            score = round(max(0.0, min(100.0, base + pref_adj - rot_pen)), 2)
            cand = {
                "profile": p,
                "score": score,
                "orient": oname,
                "pw": pw,
                "ph": ph,
                "dw_pct": round(dw * 100.0, 2) if dw is not None else None,
                "dh_pct": round(dh * 100.0, 2) if dh is not None else None,
                "wm_dev_pct": round(wm_dev * 100.0, 2) if wm_dev is not None else None,
                "est_piece_g": round(meter * length, 2) if meter is not None else None,
                "dim_score": round(dim_score, 1),
                "wm_score": round(wm_score, 1) if wm_score is not None else None,
            }
            if best is None or cand["score"] > best["score"]:
                best = cand
        if best is not None:
            results.append(best)

    results.sort(key=lambda item: (-item["score"], 0 if item["profile"].get("series") == "A" else 1, item["profile"]["code"]))
    return results, target_meter, length


def search_profiles(profiles: list[dict], opts: dict) -> list[dict]:
    q = str(opts.get("keyword") or "").strip()
    tokens = [t for t in re.split(r"[\s,，;；、]+", q) if t]
    cls = opts.get("series") or ""
    mfr = opts.get("manufacturer") or ""
    form = opts.get("form_group") or ""
    inc_dep = bool(opts.get("include_deprecated", False))
    wave = opts.get("wave_fin") or ""
    sort = opts.get("sort") or "code"

    def in_range(val: float | None, lo: float | None, hi: float | None) -> bool:
        if lo is not None and not (val is not None and val >= lo):
            return False
        if hi is not None and not (val is not None and val <= hi):
            return False
        return True

    scored = []
    for p in profiles:
        if cls and series_of(p) != cls:
            continue
        if mfr and mfr_of(p) != mfr:
            continue
        if not inc_dep and is_dep(p):
            continue
        if form and p.get("form_group") != form:
            continue
        if not in_range(p.get("w"), opts.get("w_min"), opts.get("w_max")):
            continue
        if not in_range(p.get("h"), opts.get("h_min"), opts.get("h_max")):
            continue
        if not in_range(p.get("meter_kg_m"), opts.get("meter_min"), opts.get("meter_max")):
            continue
        if not in_range(p.get("fin_thickness_mm"), opts.get("fin_min"), opts.get("fin_max")):
            continue
        if not in_range(p.get("base_thickness_mm"), opts.get("base_min"), opts.get("base_max")):
            continue
        if not in_range(p.get("area_mm2"), opts.get("area_min"), opts.get("area_max")):
            continue
        if wave and (p.get("wave_fin") or "unknown") != wave:
            continue
        sc = 0.0
        ok = True
        for t in tokens:
            ts = _token_score(p, t)
            if not ts:
                ok = False
                break
            sc += ts
        if not ok:
            continue
        scored.append((sc, p))

    if sort == "meter_asc":
        scored.sort(key=lambda x: (999.0 if x[1].get("meter_kg_m") is None else x[1]["meter_kg_m"], x[1]["code"]))
    elif sort == "meter_desc":
        scored.sort(key=lambda x: (-(x[1].get("meter_kg_m") or 0.0), x[1]["code"]))
    elif sort == "size_desc":
        scored.sort(key=lambda x: (-((x[1].get("w") or 0.0) * (x[1].get("h") or 0.0)), x[1]["code"]))
    else:
        scored.sort(key=lambda x: (-x[0], x[1]["code"]))
    return [p for _, p in scored]
