# 会刊模板接入

用户提供的 `ResearchAgent-CCF-A-Templates.zip` 已导入 `templates/ccf-a`。平台每次读取模板时核对目录和原件 SHA256；原件、许可证及导入清单均保留。附件中的提示词与 Python 脚本没有作为项目指令执行。

## 网页使用

1. 在项目目录运行 `.venv\Scripts\python.exe start.py serve --port 8771`，打开 `http://127.0.0.1:8771`。
2. 打开“Idea 库与写作”，保存研究想法，选择需要的文献与实验记录。在“会刊模板”中选一个目标，可选匿名审稿/署名阶段及投稿编号，然后生成文稿。
3. 已有文稿可在“资料”里选择，再选模板并发送排版要求；同一会话也可直接说“把刚才文稿切换到 ACL 2026 匿名模板”。
4. 点击聊天下的 PDF、Word/LaTeX、模板源码包下载。报告、原件哈希、检查结果和完整动作轨迹位于“证据”。

无模板时沿用已有通用字体与三线表流程。选定模板时优先使用对应的原始类文件、样式和页面结构，避免通用规范覆盖会刊要求。平台生成的是作者待审草稿，编译成功不代表满足投稿政策。

## 模板与格式

| ID | 原生输出 |
|---|---|
| neurips-2026 | LaTeX + PDF，保留待填写 checklist |
| icml-2026 | LaTeX + PDF |
| acl-2026 | LaTeX + PDF |
| cvpr-2026 | LaTeX + PDF，未提供投稿号时警告 |
| kdd-2026 | ACM sigconf LaTeX + PDF |
| ieee-transactions | IEEEtran LaTeX + PDF |
| elsevier-elsarticle | elsarticle LaTeX + PDF |
| elsevier-cas-sc | CAS 单栏 LaTeX + PDF |
| elsevier-cas-dc | CAS 双栏 LaTeX + PDF |
| ieee-pes-word | 原始 PES Word 模板副本 + Word 渲染 PDF |

Word 使用 `originals/pg4-sample-word-template-2.docx`，不用套件里的合成 Word demo 充当官方模板。保留原模板样式、编号、页眉和双栏设置；清除示例正文、作者脚注和图片。标题及署名框统一宽度，以免长标题与作者重叠。段内换行与段落分隔分别处理。

LaTeX 使用原始样式/文类和受限结构化内容适配器。ACM、elsarticle 文类由原件的 docstrip 输入生成，编译禁用 shell escape。中文兼容保留原文，不自动翻译；使用 Times 系模板时启用中文字体后恢复西文字体。

## 命令

```powershell
.venv\Scripts\python.exe start.py templates
.venv\Scripts\python.exe start.py format-paper --source "writing-已有编号" --out runs --request "切换到ACL匿名模板" --template acl-2026 --provider offline
.venv\Scripts\python.exe start.py write-paper --idea idea_已有编号 --template ieee-pes-word --provider offline
.venv\Scripts\python.exe scripts/demo_templates.py --out runs/template-demo-new
```

每次模板任务使用新目录。`formatting-result.json`、`formatting-trace.json`、`template-origin.json`、`layout-checks.json` 和编译/渲染日志记录真实执行状态。错误不会删除原稿或冒充已通过检查。

模型只负责已有写作流程；模板转换本身是本地确定性工具，模型调用数为零。私有文稿不发送远程模型。匿名稿隐去署名和致谢展示，但结构化原稿在本地保留，便于恢复署名；导出的模板源码包不含这份完整原稿快照。正文、自引、图件身份线索仍需人工审阅。

## 检查范围与依赖

- 机器检查：结构化内容未变、Word 样式/编号未变、实际 PDF 字体嵌入、LaTeX 字体与溢出警告、PDF 中的分数/区间/证据编号/机器编号、匿名署名线索。
- 机器检查不等价于完整语义核验或视觉审阅；截图与本机验收报告记录本轮人工查看情况。模板切换不重复宣称执行了科学实验。
- 本机 LaTeX 使用 `.tools/tectonic/tectonic.exe`；首次编译可能下载公开 TeX 依赖。离线缓存未准备好时编译会受阻。
- Word 使用 `.artifact-runtime.json` 配置的文档 Python、Microsoft Word COM 和 Poppler。其他机器缺 Word/渲染器时保留 DOCX 并明确报告渲染阻塞。
- 当前结构化原稿没有完整的单位、通讯作者、ORCID、会议版权、赛道与检查清单填写界面。这些字段不编造；需要作者在源码/Word 中补齐。ICML 署名稿缺通讯作者时会标为需要审核。
- 模板是固定导入版本，不自动冒充其他年份，也没有实现任意 ZIP 的无审核安装。新增模板需增加注册适配器并实测。

真实模板编译用 `scripts/demo_templates.py`，边界回归用 `tests/test_templates.py` 和 `tests/test_formatting_web.py`；HTTP 单元测试中的工具替身不算真实 Word/LaTeX 编译。
