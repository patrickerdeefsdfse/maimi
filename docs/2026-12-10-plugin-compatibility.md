# 桌面插件兼容性与图表验收

2026 年 12 月 10 日核验。桌面基线为 Windows 0.15.14，桌面和云端聊天使用 DSH 0.2.3-alpha.4。

## 两端已验证的图表

麦米加载的是公司适配的 `@changfenhuang/dsh-genui` 0.15.0。验收使用独立测试资料，让模拟模型生成含柱状图和明细表的 `dsh-ui` 回复。Windows 从实际安装目录启动原生聊天。云端从已批准的聊天镜像启动临时工作区，保存合成会话后从侧栏重新打开。两端均用 Chrome 点选「条数」列，顺序能在 4、7、12 与 12、7、4 之间切换。明暗两种主题均能显示图表，图表区域无横向溢出，未出现 React 渲染错误。测试覆盖聊天渲染，员工 IAM 和真实模型响应时间另行验收。[GenUI 上游项目](https://github.com/omdsh-dev/dsh-genui)

两端浏览器中实际工作的 React DOM 渲染器版本均为 19.3.1，两端加载的公司版 GenUI 客户端文件 SHA-256 相同。

## 桌面插件的选择

插件页「已安装」和「发现」均可打开。新用户资料的原生市场索引为空，「发现」页会提供「添加索引源」入口。使用本地模拟的不可达索引时，页面明确显示「无法读取此索引」和「重试」，原有插件列表仍能读取。0.15.14 未预装独立的社区商店 `dshmarket`。测试资料还显示可选账号通知模块等待激活的提示，插件列表和发现页仍可使用。

| 桌面需求 | 核验版本 | 使用建议 |
| --- | --- | --- |
| 查看 Git 变更 | [Git 侧栏 0.0.1](https://www.npmjs.com/package/@dsh-plugin/dsh-git-sidebar) | 包声明的 DSH 版本范围涵盖当前宿主，检查到的直接导入可解析。可选作桌面试用，读写仓库的实际行为仍待单独验收。 |
| 高级侧栏 | [better-sidebar 0.33.0](https://www.npmjs.com/package/dsh-better-sidebar) | 桌面已带公司适配的 0.28.2。上游 0.33.0 仍导入宿主未导出的 `@deepseek-ai/dsh-session/surface`，暂缓替换。公司配置关闭了「模型自动在侧栏打开文件、目录或网页」。客户端会有限次重试该推送连接；同一会话仍可正常聊天和查看图表。 |
| 扩展 Agent 插件市场 | [agent-plugins-market 0.16.1](https://www.npmjs.com/package/dsh-agent-plugins-market) | 发行代码中有四个依赖未能在现有安装目录解析，包括客户端存储和 LSP。保留原生插件页，独立市场待适配。 |
| 辅助工具 | [dsh-auxiliary 0.6.4](https://www.npmjs.com/package/@dsh-plugin/dsh-auxiliary) | 包声明注入 `@deepseek-ai/dsh-client-runtime`，在安装目录中未解析为独立包。需要验证运行时服务注册后再决定接入。 |
| 本机浏览器自动化 | [BrowserSkill 0.6.0](https://github.com/Tencent/BrowserSkill/tree/main/packages/dsh-plugin-browserskill) | 现有桌面出厂已带公司适配入口。升级还要单独验证本机程序、Chrome 扩展配对和页面授权，本次未操作员工的浏览器。 |

上述候选的核验基于 npm 发行清单、包内直接导入和安装目录的模块解析，未执行候选包。云端聊天镜像内确认未安装这些桌面候选及已淘汰的 `dsh-context`、`dsh-files`。0.15.14 的已安装模块目录也未见这两个已淘汰的包。
