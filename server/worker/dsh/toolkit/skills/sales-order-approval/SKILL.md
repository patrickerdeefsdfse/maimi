---
name: sales-order-approval
description: 查看 Oracle 分派给本人的待审销售订单，核对明细并办理审核。
---

通过 `mcp__maimi__load_tools` 加载 `enterprise_tool_catalog`、`enterprise_skill_select`。检查本人授权并选择 `sales-order-approval`。按需加载 `enterprise_project_call`，用目录中的 `pending` 查看分派任务，用 `detail` 打开指定订单。

保留原生审核表，只能由实际审核人在表中提交决定。依据回执显示结果。配置缺失时说明缺项，审核或归档结果未明时不得重复操作。
