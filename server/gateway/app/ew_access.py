"""Bind granted skill IDs to exact EW operations and authenticated data sources.

Only the gateway can select a service identity. Employees' personal credentials
take precedence. Explicit service opt-in never applies to authoring.
"""
import asyncio
import os
import re

from . import ew_kb_actions, ew_readonly, ew_tokenkey
from .ew_readonly import KNOWLEDGE, MATERIAL, EwFailure

AUTHORING = "knowledge-authoring"
SOURCES = (MATERIAL, KNOWLEDGE)
MATERIAL_READS = ("categories", "search_materials", "component_detail",
                  "search_datasheets", "read_datasheet")
ALL_MATERIAL = MATERIAL_READS + ("search_replacements",)
PUBLIC_READS = ("list_repos", "search_kb")
SCOPES = {
    MATERIAL: {MATERIAL: ALL_MATERIAL},
    "material-alternatives": {MATERIAL: ALL_MATERIAL},
    "datasheet-assistant": {MATERIAL: ("search_datasheets", "read_datasheet")},
    "bom-draft": {MATERIAL: MATERIAL_READS},
    "bom-optimization": {MATERIAL: ALL_MATERIAL},
    "component-compare": {MATERIAL: MATERIAL_READS},
    KNOWLEDGE: {KNOWLEDGE: PUBLIC_READS},
    "ew-case-search": {KNOWLEDGE: PUBLIC_READS},
    "technical-research": {MATERIAL: ALL_MATERIAL, KNOWLEDGE: PUBLIC_READS},
    AUTHORING: {KNOWLEDGE: ("list_write_targets", "prepare_basic_document",
                            "prepare_blueprint", "prepare_insert_rows")},
}
CODE_SETTINGS = {"ew-case-search": "MAIMI_EW_CASE_CODES",
                 "technical-research": "MAIMI_EW_TECHNICAL_CODES"}


def sources_for(skill):
    return tuple(SCOPES.get(skill, {}))


def actions_for(skill, source):
    names = SCOPES.get(skill, {}).get(source, ())
    specs = ew_kb_actions.ACTIONS if skill == AUTHORING else ew_readonly.EW_ACTIONS.get(source, {})
    return {name: specs[name] for name in names}


def source_for(skill, action):
    return next((key for key, names in SCOPES.get(skill, {}).items() if action in names), None)


def managed(skill, source):
    if skill == AUTHORING or source not in sources_for(skill):
        return False
    enabled = {s.strip() for s in os.getenv("MAIMI_EW_SERVICE_READ_SKILLS", "").split(",")}
    return skill in enabled and enabled <= SCOPES.keys() - {AUTHORING}


def repo_codes(skill, source, *, bound):
    """Constrain specialist readers even if the employee also holds a broader grant."""
    if source != KNOWLEDGE or skill not in CODE_SETTINGS:
        return None
    codes = {s.strip() for s in os.getenv(CODE_SETTINGS[skill], "").split(",")}
    if len(codes) > 500 or not all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}", code) for code in codes):
        raise EwFailure("ew_public_scope_missing")
    public = ew_readonly._public_codes(optional=bound)
    if public is not None:
        codes &= public
    if not codes:
        raise EwFailure("ew_public_scope_missing")
    return frozenset(codes)


def setup_issue(skill, source, *, bound, _cache=None):
    if source not in sources_for(skill):
        return EwFailure("ew_access_denied").message
    try:
        repo_codes(skill, source, bound=bound)
        if not bound and ew_tokenkey.enabled(source):
            from .ew_tls import recent_login_issue
            reason = recent_login_issue(ew_tokenkey.origin())
            if reason:
                return EwFailure("ew_material_tls_" + reason).message
            return ""
    except EwFailure as exc:
        return exc.message
    personal = bound or not managed(skill, source)
    check_public = skill != AUTHORING
    index = (source, personal, bound, check_public)
    if _cache is None:
        _cache = {}
    if index not in _cache:
        issue = ew_readonly.setup_issue(source, personal=personal, bound=bound, check_public_scope=check_public)
        if not issue and skill == AUTHORING:
            from .ew_credentials import company_link
            if not company_link("/v1/connectors/ew/reviews", required=False):
                issue = EwFailure("ew_review_missing").message
        _cache[index] = issue
    return _cache[index]


_UNKNOWN = object()


async def binding_flags(store, owner, grants):
    """Read only presence for discovery. Never interpret a failed read as an unbound user."""
    sources = sorted({source for key in grants for source in sources_for(key)})

    async def present(source):
        try:
            async with asyncio.timeout(2.5):
                value = await store.ew_binding(owner, source)
            if value is None:
                return None
            return True if value else _UNKNOWN
        except Exception:
            return _UNKNOWN

    return dict(zip(sources, await asyncio.gather(*(present(source) for source in sources))))


def setup_issues(grants, bindings):
    # Request-local availability only. Do not cache credentials or grants across users.
    cache = {}
    return {(key, source): (EwFailure("ew_binding_unavailable").message if bindings.get(source, _UNKNOWN) is _UNKNOWN
                            else setup_issue(key, source, bound=bindings[source] is not None, _cache=cache))
            for key in grants for source in sources_for(key)}
