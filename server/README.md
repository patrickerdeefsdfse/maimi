# 麦米服务端

正式部署的组件版本、工作区准入镜像和构建基础镜像见 [release.json](release.json)。[source-map.json](source-map.json) 保存文件级核对结果，核对日期见清单内的 `snapshot_date`。

| 路径 | 职责 |
| --- | --- |
| gateway/app | 公司登录、模型转发、上传、文件清理、云工作区、桌面更新分发和管理员入口 |
| gateway/app/observability | 节点、服务、用户活动、队列、历史统计和图表 |
| gateway/maimi_projects | 工卡、会议、图纸与成本、监控和企业工具路由 |
| gateway/migrations | 业务库迁移；独立监控表见 deploy/postgres/history-schema.sql |
| manager/personal-cloud | 工作区状态、Kubernetes 调度、空闲回收、共享文件边界 |
| worker/personal-cloud | 就绪检查、公司 PG 历史适配、模型凭据隔离、工具和文件代理 |
| worker/dsh | Linux DSH 锁文件、公司插件适配、工具、企业技能、PPT 和 Office 适配 |
| office | 已维护仓库中的独立共享 Office 服务和引擎参考实现；当前工作区通过 worker 内的适配器接入 |
| tests | 在发布执行镜像内验证会话历史恢复的合成测试 |

## 构建和维护

网关以 server/gateway 为 Docker 构建上下文。门户自带默认背景与图标。部署方可在 MAIMI_PORTAL_ASSETS 挂载 wallpaper.jpg、logo.png、background.png、background-alt.png 来应用站点素材。管理员和项目服务的员工名单由 MAIMI_AUTHORIZED_STAFF_GROUP_1 和 MAIMI_AUTHORIZED_STAFF_GROUP_2 配置，搜索设置名可定位对应授权点，留空时不授予相应权限。员工照片接口由 MAIMI_PROJECT_PHOTO_URL 配置。IAM、PG、Redis、模型及业务服务凭据通过私有配置提供。

管理程序与工作区分别以 server/manager 和 server/worker 为构建上下文。两个构建均提供 chat（默认）和 execution 目标。执行池的覆盖源码单独保存在对应的 execution-overrides 目录。它们从信任的发布镜像按摘要加载底层引擎和二进制资源，然后复制受维护的服务代码。维护时应保留原基础镜像的来源与摘要。若从通用 Node 基座全新组装，需要准备 Linux amd64 Node 24、按 worker/dsh/package-lock.json 安装依赖，复原公司工具链、Office 运行时和已准入的插件资源。

公司 UI 的 JavaScript 在 `worker/dsh/plugins/company-ui/client.template.js`。镜像构建会生成公司客户端模块，网页资源摘要从上游构建产物生成。原生聊天渲染器经过 `worker/patch-native-chat.py` 处理，隐藏历史销售订单控制标记并保留人工确认卡片。升级时需要核对该渲染器的摘要并在浏览器验证复核表、技能选择器和重连行为。

工卡、会议、成本和企业技能的处理器在 gateway/maimi_projects 与 worker/dsh 中。公司 PPT 模板、会议签名文件、OCR 模型、字体及文档二进制依赖通过企业制品库提供。office 中的旧独立服务源码用于开发和迁移参考，未将其描述为当前集群已运行的单独服务。

历史恢复可用实际执行镜像以 Node 为入口运行 server/tests/history_contract.mjs，禁网、根文件系统只读并以只读卷挂载测试文件。测试使用合成事件，不需要真实员工账号、聊天或附件。


## 站点配置

企业凭据由 Secret 或只读挂载文件提供。安装方按当前 IAM 工号设置以下受控值。

| 配置项 | 用途 |
| --- | --- |
| `MAIMI_PLUGIN_OWNER` | 可管理其他管理员的唯一工号 |
| `MAIMI_INITIAL_PLUGIN_MANAGERS` | 首次部署的插件分发管理员，多个工号用逗号分隔 |
| `MAIMI_AUTHORIZED_STAFF_GROUP_1` 和 `MAIMI_AUTHORIZED_STAFF_GROUP_2` | 开发监控和项目运维各自的授权名单 |
| `MAIMI_MONITOR_SERVICE_CIDR` | 用于核对 Kubernetes API 地址的站点 Service 网段 |
| `MAIMI_MONITOR_CA_SHA256` | 验证集群 CA 的 SHA-256 |
| `MAIMI_MONITOR_A1_UID` 和 `MAIMI_MONITOR_A2_UID` | 验证两路监控 ConfigMap 的实际 UID |
| `MAIMI_WINDOWS_INSTALLER_SHARE_URL` | 站点维护的 Windows 手动下载分享链接 |

员工号格式为字母 M 加八位数字。授权名单留空时默认没有成员。部署模板中的示例域名及站点网络值应换为本环境实际配置。多个副本使用相同的授权配置和监控身份固定值。

## 源码校验范围

网关、订单服务、两种工作区管理器以及办公下载服务已按部署副本核对。各组件的代数与固定镜像见 [release.json](release.json)。

源码清单的 SHA-256 对应 Git 中存储的字节。与正式副本逐项比对过的文件带有 `compared_with` 和 `matches_reference_bytes`。两份摘要可能因为站点配置提取、素材替换或换行标准化而不同。Windows 的独立锁定清单见 [desktop](../desktop/README.md)。
