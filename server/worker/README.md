# 云工作区运行时

聊天和执行均使用 DSH 0.3.0-rc.1。Linux 的依赖锁在 [dsh/package-lock.json](dsh/package-lock.json)，两类镜像的源文件组装和验证共用 [Dockerfile](Dockerfile)。兼容现有构建工具，脚本目录沿用历史名称 [alpha4](alpha4)。

聊天保留标准、精简、Cordis 和新版 Chat 四种原生预设。Chat 预设不提供文件和命令行操作。云端执行服务仍不提供 PTC 进程，历史 PTC 会话按标准模式恢复，原创建记录与选择事件保持不变。企业技能按会话发现并由网关验证授权。原生 Office 由执行服务提供，旧版独立办公工具已退役。

网页插件策略见 [r73/policy.mjs](dsh/plugins/managed/r73/policy.mjs)。构建流程保留历史备用插件的兼容版本声明。browser、sidebar 仅由桌面端管理，appearance 未纳入网页配置，context 和 files 的旧版派生目录在镜像组装时移除。不能仅依据源码中留存的清单推断线上已安装或启用某项插件。

## 验收和回退

- 对两个管理器分别校验新增版本和上一个版本，拒绝未登记的版本及错误摘要。修改新建工作区的默认镜像时，保留已有实例绑定的镜像与代次。
- 以 UID 1000、只读根目录、独立临时卷和合成服务运行 [聊天测试](alpha4/host-fixture.mjs)。设置 MAIMI_TEST_LIFECYCLE、TEST_WEB_PRESETS 和 TEST_FIXED 为 1 后会覆盖四个预设、附件、旧会话恢复、分叉和归档。企业工具的按需加载、授权撤销和会话隔离由 [技能测试](alpha4/enterprise-discovery-check.mjs) 检查。
- [执行测试](alpha4/execution-fixture.mjs) 覆盖鉴权、文件读取、文档转换、暂停和恢复。执行镜像单独保留历史文档读取依赖。
- 先部署可同时识别新旧浏览器程序的网关。执行与聊天分别将管理器镜像和对应的不可变准入配置作为一次滚动变更。回退时恢复同一角色之前的管理器与准入配置。双版网关保留到旧工作区正常退出。
