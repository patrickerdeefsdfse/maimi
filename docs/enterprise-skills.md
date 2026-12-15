# Enterprise skill discovery on DSH 0.3.0-rc.2

The chat start screen uses the native DSH layout. The company UI does not contribute business shortcut cards to an empty conversation. Adding a skill does not require editing the chat page.

| User command | Availability | Action |
| --- | --- | --- |
| `/sales-orders` | Authorized cloud workspace | Recognize the attachments, show the editable review table and wait for the employee to confirm before submitting. |
| `/sales-order-approval` | Authorized cloud workspace | Show assigned orders and the human approval controls. |
| `/meeting-documents` | Authorized cloud workspace | Generate meeting documents from the supported workbook. The connector key is `meeting`. |
| `/infrastructure-monitor` | Authorized infrastructure staff | Query the approved infrastructure inventory. |
| `/material-selection` | Granted employees with a personal EW key | Look up materials and reference information using the employee's own access. |
| `/enterprise-knowledge` | Granted employees with a personal EW key | Search permitted collections. Writes require a review and confirmation by the employee. |
| `/company-ppt-template` | Authorized cloud workspace | Load the checked company PowerPoint template on demand. |
| `/wps-read` | Windows desktop with WPS | Read a user-selected document through the employee’s local WPS session. |

The six business instructions are packaged as standard `SKILL.md` files and discovered by the upstream filesystem provider. The gateway checks the workspace grant on discovery and rechecks it when DSH loads the skill. PowerPoint uses a bundled provider with lazy template verification. WPS uses a Windows-only provider.

The enterprise MCP adapter initially registers the native `mcp__maimi__load_tools` loader. Selected tools belong to the invoking agent and are disposed with that agent. The backend still checks employee identity, current grant, task scope and required human confirmation when executing an operation.

The worker image build runs `alpha4/enterprise-discovery-check.mjs` against the assembled runtime. It checks the command catalog, revocation on the next read, the company template, invalid tool selections, isolation between two agents and cleanup on disposal.
