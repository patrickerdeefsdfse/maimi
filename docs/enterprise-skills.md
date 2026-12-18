# Enterprise skill discovery on DSH 0.3.0-rc.3

The chat start screen uses the native DSH layout. The company UI does not contribute business shortcut cards to an empty conversation. Adding a skill does not require editing the chat page.

| User command | Availability | Action |
| --- | --- | --- |
| `/sales-orders` | Authorized cloud workspace | Recognize the attachments, show the editable review table and wait for the employee to confirm before submitting. |
| `/sales-order-approval` | Authorized cloud workspace | Show assigned orders and the human approval controls. |
| `/meeting-documents` | Authorized cloud workspace | Generate meeting documents from the supported workbook. The connector key is `meeting`. |
| `/infrastructure-monitor` | Authorized infrastructure staff | Query the approved infrastructure inventory. |
| `/company-ppt-template` | Authorized cloud workspace | Load the checked company PowerPoint template on demand. |
| `/wps-read` | Windows desktop with WPS | Read a user-selected document through the employee’s local WPS session. |

## EW on the web and Windows

Administrators grant or withdraw each command separately by employee ID. A grant does not confer access to every EW data source. Commands need a network-enabled task and an authorized source. Each command selects a connector with the same name.

| User command | What the employee can do |
| --- | --- |
| `/material-selection` | Find parts, check specifications and inspect available replacement records. |
| `/material-alternatives` | Compare replacement candidates and distinguish verified replacement records from similarity matches. |
| `/datasheet-assistant` | Find and read datasheets, citing the model, document and relevant passage. |
| `/bom-draft` | Match source rows to parts and prepare a reviewable BOM draft. |
| `/bom-optimization` | Review an existing BOM, flag risks and propose changes for review. Neither BOM command writes to EW. |
| `/component-compare` | Compare component details and datasheets under the same operating conditions. |
| `/enterprise-knowledge` | Search permitted knowledge collections with read-only access. |
| `/ew-case-search` | Search the configured case collections. Private “My cases” records are outside this scope. |
| `/technical-research` | Combine parts data with approved technical collections. If only one source is available, report the coverage gap. |
| `/knowledge-authoring` | List permitted targets and prepare a document, new rows or an empty draft library’s table definition for personal review. |

The gateway prefers the employee’s own EW credential. Where no personal binding exists, an administrator can enable a company-managed read-only identity for specific commands and approved sources. A rejected personal credential cannot trigger a retry as the company. If the catalog requests a personal binding, use its settings link and keep credentials out of chat. See [EW access configuration](ew-managed-access.zh-CN.md).

Knowledge writes require the separate `/knowledge-authoring` grant, the employee’s own EW access and explicit confirmation by that employee on the Maimi review page. A prepared draft has no effect on EW until confirmation. The company identity cannot authorize writes.

## Discovery and execution

The cloud filesystem provider discovers 14 standard `SKILL.md` files, including the ten EW commands. The gateway checks the workspace grant on discovery and rechecks it when DSH loads the skill. On Windows the EW provider loads matching instructions from the local package according to the employee’s current catalog. PowerPoint uses a bundled provider with lazy template verification. WPS uses a Windows-only provider.

The enterprise MCP adapter initially registers the native `mcp__maimi__load_tools` loader. Selected tools belong to the invoking agent and are disposed with that agent. The backend still checks employee identity, current grant, task scope and required human confirmation when executing an operation.

The worker image build runs `alpha4/enterprise-discovery-check.mjs` against the assembled runtime. It checks the command catalog, revocation on the next read, the company template, invalid tool selections, isolation between two agents and cleanup on disposal.
