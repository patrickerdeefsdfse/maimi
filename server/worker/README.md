# 云工作区运行时

新建聊天和执行工作区均使用 DSH 0.4.0-rc.2。Linux 的依赖锁在 [dsh/package-lock.json](dsh/package-lock.json)，两类镜像的源文件组装和验证共用 [Dockerfile](Dockerfile)。兼容现有构建工具，脚本目录沿用历史名称 [alpha4](alpha4)。

RC.3 调整了电脑操作的默认值。上游包中的 `@deepseek-ai/dsh-web-app/cua.patch.yml` 对 Linux 平台禁用该功能。升级检查需核对运行时中这项限制和四种聊天预设实际提供的工具。

两个工作区使用相同的[模型目录](personal-cloud/catalog.mjs)。网关指定的新版 Flash 必须出现在当前员工的授权清单内，调用时保留公司返回的原始模型 ID。已有会话的选择不会因默认模型变化而重写。搜索继续使用独立的内部接口。

聊天保留标准、精简、Cordis 和新版 Chat 四种原生预设。Chat 预设不提供文件和命令行操作。云端执行服务仍不提供 PTC 进程，历史 PTC 会话按标准模式恢复，原创建记录与选择事件保持不变。企业技能按会话发现并由网关验证授权。原生 Office 由执行服务提供，旧版独立办公工具已退役。

网页插件策略见 [r73/policy.mjs](dsh/plugins/managed/r73/policy.mjs)。构建流程保留历史备用插件的兼容版本声明。browser、sidebar 仅由桌面端管理，appearance 未纳入网页配置，context 和 files 的旧版派生目录在镜像组装时移除。不能仅依据源码中留存的清单推断线上已安装或启用某项插件。

## 验收和回退

- 在 Linux 运行时安装依赖后，运行 `node --test alpha4/bash-description.test.mjs` 检查省略说明、正常说明、空白说明及空命令。默认从同级的 `dsh` 目录解析依赖，镜像中可设置 `MAIMI_TEST_DSH_ROOT=/opt/dsh`。
- 运行 `node --test alpha4/catalog-default.test.mjs` 检查模型别名、原始编号和权限边界。聊天测试设置 `TEST_FLASH_REVISION=1` 时使用同时包含新旧两种 Flash 的模拟目录，校验请求实际使用新版标识。

- 对两个管理器分别校验新增版本和上一个版本，拒绝未登记的版本及错误摘要。修改新建工作区的默认镜像时，保留已有实例绑定的镜像与代次。
- 以 UID 1000、只读根目录、独立临时卷和合成服务运行 [聊天测试](alpha4/host-fixture.mjs)。设置 MAIMI_TEST_LIFECYCLE、TEST_WEB_PRESETS 和 TEST_FIXED 为 1 后会覆盖四个预设、附件、旧会话恢复、分叉和归档。企业工具的按需加载、授权撤销和会话隔离由 [技能测试](alpha4/enterprise-discovery-check.mjs) 检查。
- [执行测试](alpha4/execution-fixture.mjs) 覆盖鉴权、文件读取、文档转换、暂停和恢复。执行镜像单独保留历史文档读取依赖。
- 先部署可同时识别新旧浏览器程序的网关。执行与聊天分别将管理器镜像和对应的不可变准入配置作为一次滚动变更。回退时恢复同一角色之前的管理器与准入配置。双版网关保留到旧工作区正常退出。
