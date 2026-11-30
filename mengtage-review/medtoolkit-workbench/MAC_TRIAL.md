# MedStat Apple Silicon 试用包

适用：MacBook Air M3，macOS Sonoma 14.6.1，8 GB。此包包含源码和安装/启动脚本，不包含 Python/R 二进制运行时，不是签名 .app。

1. 解压到新目录，避免覆盖旧版本和旧 runtime 数据。
2. 安装官方 Python 3.12 或 3.13 universal2（https://www.python.org/downloads/macos/）及 Apple Silicon R（https://cran.r-project.org/bin/macosx/）。若已有对应版本，无需重复安装。
3. 双击「安装环境.command」。联网安装 Python wheels 与缺少的 R 二进制包（mice、survival、jsonlite），完成 R 小样本冒烟测试并记录实际版本。没有二进制包时会失败，不自动源码编译。
4. 双击「启动MedStat.command」，保持终端开启。打开终端显示的本机地址，输入本次令牌；关闭终端结束服务。不要发送包含令牌的终端截图。
5. 导入合成测试集，试用 TableOne、分组、两两比较、R MICE、回归合并、生存分析与导出。生存分析需明确事件/删失编码与有效随访时间，不将任意字段解释为结局。

启动前检查 R 包与原生架构；日常启动不安装、不升级包。计算库默认单线程（不是限制所有并发 HTTP 请求）。R 包库按 R 主次版本隔离于 .r-library；Python 位于 .venv。安装器使用当前官方可用包，不等同于 Linux 验证环境的版本锁定；实际版本记录在 installed-*-versions.txt。第二次运行安装器可能更新满足最低要求的 Python 依赖，日常只运行启动入口。

若系统阻止打开，从 Finder 右键打开并按系统提示处理，不要关闭系统安全保护。若 python3 指向 Apple 系统 Python，可在终端设置 MEDSTAT_PYTHON 为官方 Python 路径再运行安装脚本。

验证边界：服务器已做脚本语法与打包完整性检查、Linux 数据流程测试；本包尚未在 macOS 实机安装验证。R 的 Mac 版本/二进制依赖与 Linux 不同，安装成功后的结果仍需复核。安装日志、实际版本和具体失败步骤是下一轮定位依据；不需要发送患者数据。
