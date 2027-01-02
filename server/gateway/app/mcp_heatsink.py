"""Read-only MCP tools for the heatsink profile library.

Enforces the exact same IAM identity and per-user allowlist as the web board.
"""
from __future__ import annotations

import math
import os
from urllib.parse import quote

from fastapi import HTTPException

from . import heatsink_store as store, iam_oauth, materials_identity as identity


_UNAVAILABLE = "散热器型材库暂时不可用，请稍后重试。"
_NUM = {"type": "number", "minimum": 0, "maximum": 1_000_000}
_TOL = {"type": "number", "minimum": 1, "maximum": 200}
_WAVE = {"type": "string", "enum": ["yes", "no", "unknown", "known"]}


def _tool(name: str, description: str, properties: dict, required: tuple[str, ...] = ()) -> dict:
    return dict(
        name=name,
        description=description,
        inputSchema=dict(
            type="object",
            properties=properties,
            required=list(required),
            additionalProperties=False,
        ),
        annotations=dict(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        ),
    )


TOOLS = [
    _tool(
        "heatsink_summary",
        "查询麦格米特散热器型材库统计概览（唯一编码数、总记录数、原厂 A/B/C 分布、各厂家与系列统计、形态分组、宽度区间、口径说明及网页看板入口）。",
        {},
    ),
    _tool(
        "heatsink_match",
        "按散热器裁切长度 L(mm)、截面宽 W(mm)、截面高 H(mm)、参考重量（单件 g 或米重 kg/m）及可选几何条件匹配最相似的散热器型材，"
        "返回 Top N 匹配得分、尺寸/米重偏差、估算单件重量及网页详情链接。原厂 MXC 米重为几何估算值，厂家型材米重取自标题栏，汇报时请注明来源差异。",
        {
            "length_mm": {"type": "number", "minimum": 1, "maximum": 20000, "default": 100, "description": "散热器长度 L(mm)，默认 100"},
            "width_mm": {**_NUM, "description": "目标截面宽 W(mm)"},
            "height_mm": {**_NUM, "description": "目标截面高 H(mm)"},
            "weight": {**_NUM, "description": "目标参考重量数值"},
            "weight_unit": {"type": "string", "enum": ["piece_g", "meter_kg"], "default": "piece_g", "description": "piece_g=按长度L的单件重量(g)，meter_kg=米重(kg/m)"},
            "dim_tolerance_pct": {**_TOL, "default": 15, "description": "尺寸容差(%)，默认 15"},
            "weight_tolerance_pct": {**_TOL, "default": 25, "description": "重量容差(%)，默认 25"},
            "orient": {"type": "string", "enum": ["normal", "any", "rot90"], "default": "normal", "description": "方向：normal正向、any允许旋转90°、rot90仅旋转90°"},
            "dim_weight_pct": {"type": "number", "minimum": 0, "maximum": 100, "default": 50, "description": "尺寸得分权重(%)，默认 50"},
            "classes": {"type": "array", "items": {"type": "string", "enum": ["A", "B", "C"]}, "maxItems": 3, "description": "参与优选等级，默认 ['A','B']"},
            "manufacturers": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 40}, "maxItems": 20, "description": "筛选厂家名称列表，省略表示全部厂家"},
            "fin_thickness_mm": {**_NUM, "description": "齿片厚度参考值(mm)，填写后作硬过滤"},
            "fin_tolerance_pct": {**_TOL, "default": 30},
            "base_thickness_mm": {**_NUM, "description": "基板厚度参考值(mm)，填写后作硬过滤"},
            "base_tolerance_pct": {**_TOL, "default": 30},
            "area_mm2": {**_NUM, "description": "截面面积参考值(mm²)，填写后作硬过滤"},
            "area_tolerance_pct": {**_TOL, "default": 25},
            "wave_fin": {**_WAVE, "description": "波浪齿过滤：yes/no/unknown/known"},
            "include_deprecated": {"type": "boolean", "default": False, "description": "是否包含报废/废弃/不建议型材"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10, "description": "返回前 N 条，默认 10"},
        },
    ),
    _tool(
        "heatsink_search",
        "按关键词（编码、尺寸如 30*40、机种号、供应商号、备注）、厂家、优选等级(A/B/C)、形态分组及几何范围分页检索散热器型材。",
        {
            "keyword": {"type": "string", "minLength": 1, "maxLength": 120, "description": "搜索关键词，支持空格多条件"},
            "series": {"type": "string", "enum": ["A", "B", "C"], "description": "优选等级"},
            "manufacturer": {"type": "string", "minLength": 1, "maxLength": 40, "description": "厂家名称，如 麦格米特/示例厂家甲/示例厂家乙/示例厂家丙/示例厂家丁"},
            "form_group": {"type": "string", "minLength": 1, "maxLength": 60, "description": "截面形态分组"},
            "w_min": _NUM, "w_max": _NUM, "h_min": _NUM, "h_max": _NUM,
            "meter_min": _NUM, "meter_max": _NUM,
            "fin_min": _NUM, "fin_max": _NUM,
            "base_min": _NUM, "base_max": _NUM,
            "area_min": _NUM, "area_max": _NUM,
            "wave_fin": {"type": "string", "enum": ["yes", "no", "unknown"]},
            "include_deprecated": {"type": "boolean", "default": False},
            "sort": {"type": "string", "enum": ["code", "meter_asc", "meter_desc", "size_desc"], "default": "code"},
            "offset": {"type": "integer", "minimum": 0, "maximum": 100000, "default": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 10},
        },
    ),
    _tool(
        "heatsink_detail",
        "按记录 ID 或型材编码查询完整截面参数、关联机种、推荐替代编码、图纸备注、原 DWG 定位坐标及网页详情直达链接。"
        "同码多条时请核对厂家、尺寸和记录 ID，再使用 id:记录ID 精确查询。",
        {
            "code_or_id": {"type": "string", "minLength": 1, "maxLength": 103, "description": "型材编码（如 MXC-A99001、A99001、DEMO-001）或记录 ID。加 id: 前缀仅按 ID 匹配。"},
        },
        ("code_or_id",),
    ),
    _tool(
        "heatsink_rivets",
        "查询通用铆脚参考数据（圆柱状散热器铆角结构化参数表与原图共性铆接要求）。",
        {
            "keyword": {"type": "string", "minLength": 1, "maxLength": 80, "description": "可选关键词筛选物料编码或名称，如 Ø1.5 或 DEMO-R0001"},
        },
    ),
]
_SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}


def _check(user: str) -> dict:
    if (os.getenv("MAIMI_DEPLOYMENT_MODE") != "production-ha"
            or os.getenv("AUTH_MODE", "iam_direct").lower() != "iam_direct"
            or os.getenv("IAM_IDENTITY_MODE") != "sso_tokenkey"
            or not isinstance(user, str) or not identity._EMPLOYEE.fullmatch(user)):
        raise HTTPException(403, "请使用公司账号。")
    try:
        me, _, _ = store.permissions(user)
    except Exception:
        raise HTTPException(503, _UNAVAILABLE) from None
    if not me["read"]:
        raise HTTPException(403, "仅散热器型材库已授权成员可以访问。")
    return me


def check_access(user: str) -> None:
    _check(user)


def _validate(name: str, args: dict) -> None:
    if not isinstance(name, str) or name not in _SCHEMAS or not isinstance(args, dict):
        store.require(False, "工具名或参数格式错误。")
    schema = _SCHEMAS[name]
    props = schema["properties"]
    if not set(schema["required"]) <= args.keys() <= props.keys():
        store.require(False, "参数字段不完整或包含不支持的字段。")
    for k, v in args.items():
        spec = props[k]
        t = spec["type"]
        if t == "integer":
            store.require(type(v) is int and spec["minimum"] <= v <= spec["maximum"], f"参数 {k} 超出范围。")
        elif t == "number":
            store.require(type(v) in (int, float) and math.isfinite(v) and spec["minimum"] <= float(v) <= spec["maximum"],
                          f"参数 {k} 超出范围。")
        elif t == "boolean":
            store.require(type(v) is bool, f"参数 {k} 必须为布尔值。")
        elif t == "string":
            store.require(isinstance(v, str), f"参数 {k} 必须为字符串。")
            if "enum" in spec:
                store.require(v in spec["enum"], f"参数 {k} 取值不在允许范围内。")
            else:
                cleaned = store.clean_text(v, spec.get("maxLength", 200))
                if spec.get("minLength", 0) > 0:
                    store.require(len(cleaned) >= spec["minLength"], f"参数 {k} 不能为空。")
        elif t == "array":
            store.require(isinstance(v, list) and len(v) <= spec.get("maxItems", 20), f"参数 {k} 列表长度超出限制。")
            item_spec = spec["items"]
            for elem in v:
                store.require(isinstance(elem, str), f"参数 {k} 元素必须为字符串。")
                if "enum" in item_spec:
                    store.require(elem in item_spec["enum"], f"参数 {k} 包含无效枚举值。")
                else:
                    cleaned = store.clean_text(elem, item_spec.get("maxLength", 60))
                    store.require(len(cleaned) >= item_spec.get("minLength", 1), f"参数 {k} 包含空项。")


def _board_url() -> str:
    return iam_oauth._url(os.environ["IAM_PUBLIC_ORIGIN"], dev=False, origin_only=True) + "/maimi/ai/heatsink/"


def _brief(p: dict, url: str) -> dict:
    return {
        "id": p["id"],
        "code": p["code"],
        "manufacturer": store.mfr_of(p),
        "vendor_series": p.get("vendor_series") or "",
        "series": store.series_of(p),
        "class_label": p.get("class_label") or "",
        "form_group": p.get("form_group") or "",
        "w_mm": p.get("w"),
        "h_mm": p.get("h"),
        "spec_raw": p.get("spec_raw") or "",
        "area_mm2": p.get("area_mm2"),
        "area_conf": p.get("area_conf"),
        "meter_kg_m": p.get("meter_kg_m"),
        "fin_thickness_mm": p.get("fin_thickness_mm"),
        "base_thickness_mm": p.get("base_thickness_mm"),
        "wave_fin": p.get("wave_fin"),
        "wave_fin_source": p.get("wave_fin_source"),
        "flags": p.get("flags") or [],
        "models_count": len(p.get("models") or []),
        "notes": (p.get("notes") or [])[:4],
        "web_url": url + "#id=" + quote(p["id"], safe=""),
    }


def call(user: str, name: str, args: dict) -> dict:
    _check(user)
    _validate(name, args)
    try:
        snap = store.snapshot()
        url = _board_url()
        if name == "heatsink_summary":
            return {
                "url": url,
                "revision": snap.revision,
                "meta": {k: snap.meta.get(k) for k in (
                    "name", "source_file", "generated_at", "unique_codes", "record_count",
                    "meter_weight_count", "fin_thickness_count", "base_thickness_count",
                    "wave_yes_count", "wave_no_count", "wave_unknown_count",
                    "weight_disclaimer", "vendor_weight_note",
                )},
                "summary": snap.summary,
            }

        if name == "heatsink_match":
            w, h, weight = args.get("width_mm"), args.get("height_mm"), args.get("weight")
            geo = {}
            if args.get("fin_thickness_mm") and args["fin_thickness_mm"] > 0:
                geo["fin"] = float(args["fin_thickness_mm"])
                geo["finTol"] = float(args.get("fin_tolerance_pct", 30)) / 100.0
            if args.get("base_thickness_mm") and args["base_thickness_mm"] > 0:
                geo["base"] = float(args["base_thickness_mm"])
                geo["baseTol"] = float(args.get("base_tolerance_pct", 30)) / 100.0
            if args.get("area_mm2") and args["area_mm2"] > 0:
                geo["area"] = float(args["area_mm2"])
                geo["areaTol"] = float(args.get("area_tolerance_pct", 25)) / 100.0
            if args.get("wave_fin"):
                geo["wave"] = args["wave_fin"]
            store.require(bool(w or h or weight or geo.get("fin") or geo.get("base") or geo.get("area") or geo.get("wave")),
                          "请至少提供 width_mm、height_mm、weight 或任一几何参数。")
            opts = {
                "L": args.get("length_mm", 100),
                "W": w, "H": h, "weight": weight,
                "wunit": args.get("weight_unit", "piece_g"),
                "dtol": float(args.get("dim_tolerance_pct", 15)) / 100.0,
                "wtol": float(args.get("weight_tolerance_pct", 25)) / 100.0,
                "orient": args.get("orient", "normal"),
                "dwWeight": float(args.get("dim_weight_pct", 50)) / 100.0,
                "classes": set(args.get("classes") or ("A", "B")),
                "mfrs": set(args["manufacturers"]) if args.get("manufacturers") else None,
                "incDep": bool(args.get("include_deprecated", False)),
                "geo": geo,
            }
            ranked, target_meter, length = store.match_profiles(snap.profiles, opts)
            limit = args.get("limit", 10)
            items = []
            for rank, row in enumerate(ranked[:limit], 1):
                entry = _brief(row["profile"], url)
                entry.update({
                    "rank": rank,
                    "score": row["score"],
                    "orient": row["orient"],
                    "dw_pct": row["dw_pct"],
                    "dh_pct": row["dh_pct"],
                    "wm_dev_pct": row["wm_dev_pct"],
                    "est_piece_g": row["est_piece_g"],
                })
                items.append(entry)
            match_hash = (f"#match={length},{w or 0},{h or 0},{weight or 0}"
                          if (w is not None and h is not None and weight is not None and opts["wunit"] == "piece_g") else "")
            return {
                "url": url + match_hash,
                "length_mm": length,
                "target_meter_kg_m": round(target_meter, 4) if target_meter is not None else None,
                "total_candidates": len(ranked),
                "items": items,
                "note": "原厂 MXC 米重为几何面积估算，厂家型材（示例厂家甲/示例厂家乙/示例厂家丙）取自图面标题栏；核价与开模前须以原图和供应商实测为准。",
            }

        if name == "heatsink_search":
            matched = store.search_profiles(snap.profiles, args)
            offset = args.get("offset", 0)
            limit = args.get("limit", 10)
            slice_items = [_brief(p, url) for p in matched[offset:offset + limit]]
            return {
                "url": url + ("#search=" + quote(args["keyword"], safe="") if args.get("keyword") else ""),
                "total": len(matched),
                "items": slice_items,
                "next_offset": offset + limit if offset + limit < len(matched) else None,
            }

        if name == "heatsink_detail":
            raw = args["code_or_id"].strip().upper().replace("－", "-").replace("—", "-")
            if raw.startswith("ID:"):
                pid = raw[3:].strip()
                candidates = [snap.by_id[pid]] if pid in snap.by_id else []
            else:
                norm = ("MXC-" + raw) if (len(raw) >= 2 and raw[0] in "ABC" and raw[1:].isdigit()) else raw
                exact = [p for p in snap.profiles if p["code"].upper() in (raw, norm) or p["id"].upper() in (raw, norm)]
                candidates = exact or [p for p in snap.profiles if norm in p["code"].upper()]
            if not candidates:
                raise HTTPException(404, "未找到匹配的型材编码或记录 ID。")
            details = []
            for p in candidates[:5]:
                row = dict(_brief(p, url))
                row.update({
                    "dim_source": p.get("dim_source"),
                    "thickness_conf": p.get("thickness_conf"),
                    "wave_fin_conf": p.get("wave_fin_conf"),
                    "models": (p.get("models") or [])[:50],
                    "suppliers": p.get("suppliers") or [],
                    "recommend_codes": p.get("recommend_codes") or [],
                    "ref_codes": p.get("ref_codes") or [],
                    "source_file": p.get("source_file") or "",
                    "vendor_material": p.get("vendor_material"),
                    "vendor_finish": p.get("vendor_finish"),
                    "dup_code": bool(p.get("dup_code")),
                    "notes": p.get("notes") or [],
                    "cad_xy": p.get("cad_xy"),
                    "cad_zoom_command": (f"Z C {p['cad_xy'][0]},{p['cad_xy'][1]} 160"
                                         if p.get("cad_xy") else None),
                })
                details.append(row)
            multiple = len(candidates) > 1
            link = details[0]["web_url"]
            if multiple:
                same_code = all(p["code"] == candidates[0]["code"] for p in candidates)
                link = url + ("#code=" + quote(candidates[0]["code"], safe="") if same_code
                              else "#search=" + quote(raw, safe=""))
            return {
                "url": link,
                "matches": details, "total": len(candidates), "requires_selection": multiple,
                "truncated": len(candidates) > len(details),
            }

        if name == "heatsink_rivets":
            rivets = snap.rivets or {}
            kw = (args.get("keyword") or "").strip().upper()
            rows = rivets.get("cylinder") or []
            if kw:
                rows = [r for r in rows if kw in " ".join(str(r.get(k, "")) for k in ("code", "name", "A", "B", "C", "D", "L")).upper()]
            return {
                "url": url + "#tab=rivet",
                "common_notes": rivets.get("common_notes") or [],
                "source_region_hint": rivets.get("source_region_hint") or "",
                "total": len(rows),
                "cylinder": rows,
                "sheet_reference_count": len(rivets.get("sheet_images") or []),
            }

        raise HTTPException(400, "未知工具。")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, _UNAVAILABLE) from None
