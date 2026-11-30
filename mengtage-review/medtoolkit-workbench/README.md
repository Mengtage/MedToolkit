# MedToolkit · 本地桌面整合版

本目录包含截至2026-11-28的累计源码，无需先应用历史增量ZIP。统一入口覆盖MedHunter、MedStat和PaperWriter；默认试用请关闭外部模型，统计限合成数据，手机暂缓。当前为本机单所有者研发版本。

## 启动

已验收Linux/Python 3.14；Windows使用WSL。原生Windows不在支持范围（文件锁依赖fcntl）。Python依赖需要联网安装，本包不含虚拟环境。

```bash
cd mengtage-review/medtoolkit-workbench  # 从仓库根目录进入；ZIP用户进入解压目录
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/start_local.py --disable-llm
```

默认打开原版MedStat统计页面 `http://127.0.0.1:8765/`，将终端显示的本次访问令牌输入登录页。文献、筛选和写作工作台在 `http://127.0.0.1:8766/`，也可从统计页右上角进入。使用 `--ui workbench` 可按旧方式仅启动工作台。令牌不写入文件；统计页使用HttpOnly会话Cookie，工作台仍需单独输入访问令牌。退出服务后重新启动会产生新令牌，项目数据保留。也可预先设置至少32字符的 `WORKBENCH_ACCESS_TOKEN`，使用已有令牌。上述 `--disable-llm` 启动方式清空Gemini密钥、型号和OpenAI兼容接口密钥。省略该参数时会沿用已有环境配置；模型实测与离线试用分开进行。

数据默认保存于本包的 `runtime/`，原版统计数据和结果位于 `runtime/medstat/`。两入口使用不同的数据组织，统计页结果通过其原生导出获取；尚未自动转为工作台任务或Writer证据。可使用 `--data /绝对路径/项目数据 --port 8765` 指定位置和端口。按Ctrl+C停止服务。只监听127.0.0.1，不直接用于公网部署；工作台令牌代表该数据目录的本机所有者。

精确验收环境版本见 `requirements-tested.txt`，是Linux/Python 3.14环境快照；一般安装使用 `requirements.txt`。离线设备需另行准备适配自身系统的依赖轮子。

## 原版统计页面与文件上传

CSV、Excel（.xlsx/.xls）和SPSS（.sav/.zsav）可直接上传。Excel先选择工作表；预览后在“变量类型”修改并保存，再生成TableOne或运行分析。
SAV保留数值编码，变量/取值标签单独保存；按文件定义将用户缺失值转换为空值用于分析，同时保留原始上传文件和导入元数据。CSV/Excel继续沿用原版缺失值约定，详见导入说明。
原版样式、图标和Plotly已随包提供，页面不依赖CDN加载。TableOne上传至导出已验收，其余旧版分析页面仍需逐项扩展浏览器验收。

## 入口与流程（研究工作台端口）

| 入口 | 已接入能力 |
|---|---|
| `/` 工作台 | 创建项目、有限PubMed检索、去重与冲突复核、统计任务、产物查看、RIS导出 |
| `/sources` 来源集合 | 数据库/注册库来源登记、集合版本、跨来源去重；不是所有数据库的在线连接器 |
| `/screening` 筛选 | 筛选前checkpoint、独立人类/模型提交、揭盲、人工裁决、全文、研究映射和所选来源链PRISMA |
| `/writer` 写作 | 公开/合成原文、Hunter/Stat证据绑定、章节编辑与版本、作者审核、Markdown/Word/审计JSON |

筛选入口需从工作台准备批次后使用带批次ID的链接。人类与模型侧使用独立评审令牌；模型侧可导入判断；另有 `scripts/provisional_llm_screen.py` 批量模型初筛入口，生成独立的暂定结果，不替代人类评审。Writer捕获Hunter全文需该批次人类裁决者令牌；工作台令牌不能冒充它。

MedStat包含相关性、列联表、组间检验、TableOne、OLS/Logistic、Poisson/Gamma、插补和预测评估（含HL/DCA/NRI/IDI）。输入示例见 `examples/`；保留原统计默认口径。真实病例数据尚未接入。

Writer从已保存版本导出，修改正文或证据需重新审核。Hunter裁决/映射更新或原文替换使旧绑定停止新审核/导出；已导出文件不覆盖。旧统计任务若缺少完成时哈希不能自动追认为原生证据。逐字匹配与引用ID校验不等于论断正确，支持性由作者核对。

## 附加依赖

- PDF原文解析：系统安装Poppler的 `pdfinfo`、`pdftotext`；扫描PDF需先OCR，本包不自动OCR。
- Word生成：python-docx随Python依赖安装；无需安装Office。
- 实际PDF排版预览：安装LibreOffice Writer及中文字体，运行 `scripts/office_render.py 输入.docx 输出目录`。不影响只导出Word。
- 桌面自动化验收：另装Node、Playwright和Chromium，见 [浏览器说明](scripts/browser/README.md)。正常使用应用不需要这些测试依赖。

## 验证与交接

完整ZIP发行包包含MANIFEST.json，可运行 `python3 scripts/verify_package.py` 核对文件哈希；Git检出以提交记录为准，不附带ZIP清单。执行测试后reports会更新。

```bash
.venv/bin/python scripts/validate.py
```

2026-11-26完整unittest检查301项通过；最新主工作台39项、此前同日Writer7项及Hunter接入3项桌面检查通过，另有5项异步响应回归。不同轮次和覆盖范围见 [当前验收摘要](reports/ACCEPTANCE_SUMMARY.md)。Word已用LibreOffice实际渲染；Microsoft Word/WPS桌面未实测。

- [当前进展](PROGRESS.md) / [后续计划](NEXT_STEPS.md)
- [总交接](docs/handoffs/medtoolkit-handoff-20261120.md)
- [Writer交接](docs/handoffs/medpaperwriter-handoff-20261120.md)
- [Stat交接](docs/handoffs/medstat-handoff-20261121.md)
- `reports/`：分阶段报告与合成验收证据；`docs/history/`：整理前历史说明。
- `modules/`：保留的旧模块及适配来源。不要直接把旧模块的README当作统一工作台能力；其独立应用及模型客户端未因此完成验收。

完整包不含真实项目数据库、凭据、.git历史、虚拟环境或本机浏览器/Office运行时。保留AUTHORS、NOTICE、AI_DISCLOSURE及原模块文档；继承的source-version.json记录历史来源，Git版本以当前提交为准；完整ZIP发行包另附RELEASE.json与MANIFEST.json。
