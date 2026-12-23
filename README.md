# 麦米办公助手

麦米提供浏览器云工作区和 Windows 本地客户端。员工通过企业 IAM 登录，在原生技能菜单或用 `/` 命令选择已授权的能力。管理员可以按工号批量分发或收回权限，并分别核对设备同步与实际使用回执。

2026 年 12 月 23 日，云工作区和 Windows 0.15.37 采用 [DSH 0.3.0-rc.4](https://github.com/deepseek-ai/deepseek-harness/releases/tag/dsh-v0.3.0-rc.4)。正式更新源与门户下载页均已发布 0.15.37。安装包尚未企业签名，受管终端需遵循公司软件授权流程。Windows 客户端默认开启电脑操作，保留员工已关闭的设置，访问目标应用仍需授权。网页版使用 Linux 云工作区，无法控制员工本机。云端部署和桌面交付独立发布，见[历史服务快照](server/release.json)与[Windows 构建说明](desktop/README.md)。

新会话优先使用本人获授权的 `deepseek-v4.1-flash-1214`，保留员工已选的可用模型。新增授权后，请退出麦米再通过 IAM 登录。普通刷新只重读当前会话的授权，短时间内多次登录最多复用 60 秒的目录。公司网关可以在原有名称下更新后端版本。[官方 API 更新说明](https://api-docs.deepseek.com/zh-cn/updates/)中的 `deepseek-flash` 也是滚动更新的名称。需要核实具体版本时，以服务商实际返回的版本信息为准。

员工可从聊天侧栏打开统一后台。管理员可以按工号批量分发技能，在日志页按服务来源查询错误。可用的工具、授权检查和个人密钥要求见[企业技能说明](docs/enterprise-skills.md)。

| 目录 | 内容 |
| --- | --- |
| [server](server/) | 登录网关、管理与监控、云工作区、文件处理、办公服务和企业工具 |
| [desktop](desktop/) | Windows 桌面壳、安装与内部更新、原生插件、运行时定制和测试 |
| [integrations/sales-order-mcp](integrations/sales-order-mcp/) | 文件识别、可编辑订单复核、Oracle 建单与审核、鸿翼归档接入 |
| [deploy](deploy/) | 网页入口、集群、数据库高可用和共享存储的部署模板 |
| [docs](docs/) | 架构、运行维护和更新说明 |

员工可从下载页进入环境自检，并按任务查阅操作示例。值班人员可按巡检手册复测服务和业务样例。[员工上手指南](docs/employee-quick-start.zh-CN.md) · [运维巡检手册](docs/operations-baseline.zh-CN.md)

**部署准备。** 从[服务端说明](server/README.md)和[五机部署说明](deploy/README.md)准备基础镜像、站点地址、存储和企业接口。员工授权名单、企业凭据、客户主数据和实际员工照片由部署环境提供。Windows 构建和内部更新源的设置见[桌面构建说明](desktop/README.md)。公司安装包通过站点配置的下载入口分发。
