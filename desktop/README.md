# 麦米 Windows 客户端

当前构建目标为麦米 0.15.54 和 DSH 0.4.0-rc.2。Electron 窗口负责企业 IAM 登录。聊天、模型桥、技能发现、本地文件与 DSH 原生文档处理在员工电脑上运行。公司管理员可以通过员工授权分发和撤销额外技能。原生扩展按本机受信摘要验证。

完成公司登录后，窗口会清除验证码，依次显示「正在获取可用模型」和「正在启动工作区」。此时无需再次确认。等待期间的进度条表示当前仍在处理。首次启动或电脑繁忙时，工作区准备可能需要几分钟。

从桌面应用菜单打开「环境自检」，可查看公司网关、当前登录、模型目录、本机工作区写入权限等状态。点击「复制诊断摘要」可以把结果提供给管理员。

如果 Windows 无法解密旧登录记录，或记录内容损坏，客户端会保留原文件，并提示员工通过公司浏览器完成本次登录。此次登录不会写入设备凭据。网络异常、续登身份不一致和存储路径异常不会触发这个流程。

桌面端在侧栏显示绿色 MEGMEET 字标，登录页保留麦米机器人，会话首页使用星轨和飞船插图。登录、工作区和更新对话框支持浅色、深色和系统高对比度设置。关闭系统动画后，登录页仍会显示当前启动步骤。已知型号在公司模型列表中使用简写。实际请求继续使用原始型号 ID 和思考协议。安装向导同卷移动工作区和大型组件，未能移动的文件仍走复制流程。

Windows 构建会从锁定的随包插件中提取各语言的展示文字，写入启动模块并随运行清单核验。宿主仍用当前配置解析入口，同时核对语言文件和包清单的实际路径。只对两个路径都指向原随包目录的插件使用索引。个人插件、动态分发的插件及其他未命中项继续通过原逻辑读取。图标仍需经过原有的路径、类型和大小检查。

## 启动索引

Windows 0.15.54 在原始 DSH 依赖之外带有一个只读索引。慢盘启动时可以从已校验的索引提供随包脚本内容，包解析、插件目录和原有校验沿用 Node 与 DSH 机制。索引不含个人数据。热启动或未满足条件时，宿主仍能直接读取原文件。

生成原生运行清单后，使用随包 Node 执行 `node tests/fixtures/build-startup-index.mjs <应用目录>/dsh <空的暂存目录>`，将生成的 `host-assets.bin` 放到应用目录下的 `maimi/` 子目录。上游版本或脚本内容变动时，必须重新核对脚本清单、展开字节数及摘要。禁止把个人或动态安装的插件打入索引。

## 版本与素材

构建前将公司提供的 `wordmark.svg` 放到 `desktop/shell/renderer/megmeet-wordmark.svg`，并与[品牌素材清单](../server/worker/dsh/plugins/company-ui/client-assets.json)中的字节数和 SHA-256 核对。公开仓库只记录该字标的校验信息。

官方 Windows 安装器与 GitHub 标签的提交标识分别记录在 [Windows 构建输入](deps/current-windows.json)。构建同时核对企业基线 0.15.27，以保留安装向导素材和已修补组件。Electron 为 44.11.5，Node 为 24.22.3，pnpm 为 11.28.5。宿主协议为 5。官方 Windows 二进制自报构建提交为 `327753d5`，同版本 Git 标签指向 `29eacede`。两者独立锁定。源码中的 `runtime/package.json`、`host-package/package.json` 和原有锁文件保留供早期构建追溯。当前 Windows 版本从签名安装器读取运行时与宿主清单，并校验各自的 SHA-256。

本机界面使用上游 Desktop 的私有连接，企业 IAM 凭据只留在主进程。每次启动时，主进程通过私有进程通信传递本次所需的本机认证信息。企业更新仍由内部网关提供。升级会移除旧版预装且已被上游取消的目录选择组件和独立 Computer Use 组件，保留个人显式声明的依赖、技能、模型配置和本机会话。

麦米沿用既有自动电脑操作（Computer Use）默认设置。员工已明确关闭时继续保持关闭，也可随时在设置中调整。应用访问授权、系统输入保护、投屏预览与虚拟指针均沿用上游实现。

新版本首次进入工作区时将旧会话、工作区登记、附件及排程复制到独立的 `history-v3` 目录。个人技能及分发记录仍保存在原账户目录。旧目录保留，回退后可继续访问升级前的记录。两个版本各自保存此后新增的会话和排程状态。切换前请核对有外部写入的定时任务，避免两个版本重复执行同一任务。

## 构建

1. 运行 `python scripts/configure-site.py <新的源码路径> --gateway <网关 HTTPS 源站> --web <网页 HTTPS 源站>`。后续命令在配置后的源码目录执行。使用独立的 Windows x64 构建目录，保持实际网关及企业分发配置位于站点环境。
2. 用 `scripts/package.json` 中锁定的版本准备打包工具。设置 `MAIMI_BUILD_TOOLS_PACKAGE` 为该目录的 package.json，`MAIMI_WORK` 为新的构建目录。
3. 运行 `python scripts/materialize_windows.py --work <构建目录> --official-setup <上游安装器> --company-setup <0.15.27企业安装器> --mime-archive <mime-4.1.1.tgz>`。源安装器先核对摘要，再展开原生运行时、安装所需资源和保留的企业插件。
4. 运行 `python scripts/windows-components.py <构建目录>/windows/win-unpacked <构建目录>/inputs/previous/unpacked`。该步骤保留已验证的 Pillow、MCP、浏览器依赖与增强侧栏适配。运行 `pwsh -File scripts/windows-brand-assets.ps1` 编译麦米耳机机器人图标与 MEGMEET 字标的 Windows 安装资源，再运行 `node scripts/brand.cjs` 和 `node scripts/rc2_shell.mjs` 生成企业外壳、预加载程序与原生运行清单。
5. 核对上一步生成的安装向导图片 `assets/installer/rail.bmp`、`header.bmp`，在 `MAIMI_WORK/installer-ui` 放置编译自 `installer/window-frame.cpp` 的 x86 DLL。将锁定的 7-Zip 输入放入 `MAIMI_WORK/source-assets`，或设置 `MAIMI_SEVEN_EXTRA` 和 `MAIMI_SEVEN_SOURCE`。
6. 运行 `node scripts/build_installer.mjs`。安装包与 blockmap 写入 `MAIMI_WORK/windows/release`。将 `MAIMI_TEST_DSH_ROOT` 指向待验收的 `resources/app/dsh`，运行 `node --test tests/*.test.mjs` 检查公司更新源、模型目录和用户配置保留。发布前应对最终安装包实际校验，使用新 Windows 用户目录检查安装路径、首次登录及插件授权。

安装器允许用户选择安装目录。员工已有插件和账户配置保存在独立用户目录。桌面更新受企业网关的 `/maimi/updates/windows/` 约束，手动下载地址以公司门户当前入口为准。安装包构建、企业代码签名、更新源切换和钉盘发布各有独立回执。

可用随包的 Node 运行 `scripts/verify-native-profile.mjs <resources 目录>`。脚本在当前 Windows 用户的临时目录启动独立配置，检查个人模型与公司模型是否同时可见、会话是否写入 SQLite，以及原生全文检索能否命中刚写入的消息。追加 `--history-v3` 可验证隔离后的会话、索引及附件存储位置，并检查旧版排程样本是否保留。

升级时请沿用原安装位置。若旧版退出后未能启动安装器，请保留原目录并联系管理员。安装时如遇文件占用，请保存工作并正常退出客户端，再点击重试。 应用和托盘菜单提供“关闭窗口时退出麦米”选项。环境自检可查看工作区启动摘要。
