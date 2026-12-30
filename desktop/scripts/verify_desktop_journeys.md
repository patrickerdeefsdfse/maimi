# Windows 桌面版使用流程复核

在运行安装器、登录、模型回复和附件演练后，用 Python 3.11 或更高版本对照这些回执。所有输入都是本次候选的本地文件。此工具不启动客户端、不联网、不切换更新源。

```powershell
python -IB -X utf8 scripts/verify_desktop_journeys.py $QaDirectory $CandidateDirectory $Installer
```

- `$QaDirectory` 下的 `installer/progress-validated.json` 核对安装进度、占用后恢复及重试。`flow/fixed.json` 核对正常回复、拒绝图片、限流、中断等 13 种结果，每种只可提交一次。
- `attachment/journey.json` 应来自与本轮安装包摘要相同的演练。向编辑器同时添加带空格的中文文档和无本机路径的附件，查看首条回复，完全退出并重开。核对历史回复和两个附件、缓存字节、追问的两份引用和单次提交。登录与模型均使用合成环境。不得将员工文档用于演练。
- `$CandidateDirectory` 下的 `windows/accept-local.json`、`windows/manifest.json`、`source.tap`、`staged.tap` 和 `login<补丁号>.json` 对应候选版本。核对安装清单、差分、两套相同测试及首次登录、续登、系统代理、离线恢复和自检。运行前单独校验工作目录和测试产物来源，不混用不同发布批次的回执。
- `$Installer` 为此次构建的完整安装文件。传入文件名、字节数或摘要不符时停止。出错时先查看失败的检查项，修复后重跑相关演练。脚本不会改动已有回执。

保留输出作为离线复核记录。登录前的故障可能无法到达后台。员工环境的安装、证书、浏览器回跳、文档正文处理与启动速度需要分别判断。只有合成测试时，请在发布记录中明确这些限制。
