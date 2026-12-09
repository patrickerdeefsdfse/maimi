---
name: sales-orders
description: 识别图片、PDF、Excel 或聊天文字中的销售订单，复核后提交 Oracle。
---

使用当前聊天已接收的附件，每轮最多 20 份。按内容区分订单和明细，同一订单保留各项来源。

1. 通过 `mcp__maimi__load_tools` 按需加载 `enterprise_tool_catalog` 和 `enterprise_skill_select`，查看当前账号可用操作，选择 `sales-orders`。
2. 有附件时再加载 `enterprise_project_attachments` 获取本会话的附件 ID。加载 `enterprise_project_call`，按目录所列参数调用订单识别。不要猜测附件路径或编号。
3. 第一轮只展示可编辑复核表，保留缺失、候选和待核项。必须由提交人在表中确认当前版本才能建单。失败时保留表格和失败原因，结果未明时不得重复提交。按企业审批流程审核通过后归档。
