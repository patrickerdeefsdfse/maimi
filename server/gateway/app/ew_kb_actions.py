"""MCP can list possible targets and prepare drafts. Only the browser can confirm one."""
from typing import Any, Literal

from pydantic import Field

from .ew_readonly import Identifier, Input, ResultWindow


class DocumentDraft(Input):
    code: Identifier
    doc_title: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1, max_length=1_000_000)
    file_type: str | None = Field(default=None, pattern=r'^[a-zA-Z0-9]{1,20}$')
    remark: str | None = Field(default=None, min_length=1, max_length=1000)


class TableField(Input):
    name: str = Field(pattern=r'^[a-z][a-z0-9_]{0,62}$')
    label: str = Field(min_length=1, max_length=120)
    type: Literal['keyword','text','integer','number','date','boolean']


class BlueprintDraft(Input):
    code: Identifier
    datasource_id: int = Field(ge=1, le=2**53-1)
    table: str = Field(pattern=r'^kb_[a-z0-9][a-z0-9_]{0,59}$')
    fields: list[TableField] = Field(min_length=2, max_length=64)
    key_column: str
    title_column: str


class RowsDraft(Input):
    code: Identifier
    table: str = Field(pattern=r'^kb_[a-z0-9][a-z0-9_]{0,59}$')
    rows: list[dict[str,Any]] = Field(min_length=1, max_length=500)


ACTIONS = {
    'list_write_targets': (ResultWindow, '列出本人可写的知识库、库代码和操作。有 continuation 时按原条件续查', False),
    'prepare_basic_document': (DocumentDraft, '准备基础库的文档草稿，返回本人复核链接', False),
    'prepare_blueprint': (BlueprintDraft, '为所选空草稿库准备单表蓝图，返回本人复核链接', False),
    'prepare_insert_rows': (RowsDraft, '为已发布的深度库准备新增行，返回本人复核链接', False),
}


async def call(actor, svc, action, args, request_id):
    from . import ew_kb_drafts, ew_kb_write
    if action == 'list_write_targets':
        return await ew_kb_write.list_write_targets(actor, svc, **args)
    return await ew_kb_drafts.prepare_draft(actor, svc, action.removeprefix('prepare_'),
                                            args, request_id=str(request_id))
