# 论文字体与排版

当前默认配置是 `simsun-three-line`，由 `reproproof/typography.py` 同时提供给 Word、LaTeX 和绘图工具。按用户明确要求，中文正文、标题及图表文字使用宋体（SimSun），西文使用 Times New Roman，标题为纯黑 `#000000`。宋体没有独立粗体字形时使用常规字形，以字号和间距区分层级，不替换成其他中文字体。

表格采用白底科研三线表：所有单元格文字（包括表头和首列）水平、垂直居中；仅保留黑色顶线、表头下横线和底线，无竖线、数据行分隔线、灰色表头或交替底纹。顶线/底线 `1.0pt`，表头下线 `0.5pt`；LaTeX 用 `booktabs` 配合居中的 `m{...}` 列，Word 显式设置对应边线与对齐。单元格段前段后留白保持对称。

这是本项目当前用户指定的规范，优先于通用文档技能中的灰色底纹和网格表建议，并不代表所有期刊都要求相同格式。后续明确给出的期刊模板优先。此前查明的 Word 主题覆盖与 LaTeX 字体回退仍需检查；不能因切回宋体而恢复隐式替换。Word 的正文行距为 16pt，标题/图题单独设置；图片段落使用自动行高，避免固定行距裁切插图。

## 安装与预检

```powershell
.venv\Scripts\python.exe -m reproproof.typography --profile simsun-three-line
```

默认方案依赖本机宋体与 Times New Roman，无需下载 Noto 字体。字体检查区分项目缓存和已注册的字体；缺字体时源码仍可导出，但 PDF 编译和 Word 预览不会静默使用替代字体。

`academic-noto` 和 `windows-classic` 保留为显式选项。选用 Noto 方案时，可按需运行 `scripts/setup_paper_fonts.py`；它从 [Noto CJK 官方仓库](https://github.com/notofonts/noto-cjk) 的固定 Serif2.003 / Sans2.004 标签下载四个静态 OTF 和许可证，保存 URL/SHA256，再注册当前用户字体。旧缓存与安装记录保存在 `.tools/fonts/`。

DOCX 没有嵌入字体；换电脑编辑时需要安装所选方案使用的字体。字体文件不随论文源码打包。最终 PDF 必须另行核对实际字体嵌入，不能用本机安装成功替代该检查。

## 生成与核查

正常网页写作默认采用 `simsun-three-line`；CLI 可用环境变量明确选择：

```powershell
$env:REPROPROOF_FONT_PROFILE="simsun-three-line"
.venv\Scripts\python.exe start.py write-paper --idea "实际idea_id" --provider offline
```

若选择旧 `windows-classic`，仍使用其宋体正文、微软雅黑标题和中文粗体；它不等于当前要求的全宋体方案。不要在同一导出目录混合字体配置；新版本写入新目录。

直接导出器接受 `--font-profile simsun-three-line`、`--font-profile academic-noto` 或 `--font-profile windows-classic`。文档解释器通过 `.artifact-runtime.json` 或 `REPROPROOF_DOCX_PYTHON` 选择。

```powershell
.venv\Scripts\python.exe scripts\audit_paper_fonts.py --docx "文稿.docx" --pdf "LaTeX编译文稿.pdf" --latex-log "manuscript.log" --out "font-audit.json"
```

自动检查覆盖 OOXML 主题覆盖、PDF 字体嵌入、可提取中文数量和 TeX 字体告警，不能替代逐页视觉检查，也不代替单元格颜色、边线和居中检查。Word COM 渲染 PDF 是内部页面预览，部分字体字形可能转为图形/图像；不能把它当作已验证可检索的 LaTeX PDF。交付使用真实 LaTeX 编译文件。

## 可复用 skill

项目源码位于 [research-paper-typography](../skills/research-paper-typography/SKILL.md)，可发现副本位于用户 `.codex/skills/research-paper-typography`。在 Codex 中可使用：

```text
$research-paper-typography 按宋体与 Times New Roman、黑色标题、白底双向居中三线表规范排版，保留研究内容，重新渲染检查。
```

Skill 约束工作流程；后端实际行为来自共享配置、导出器和测试，不依赖网页 Agent 自动读取 SKILL.md。它包含本项目已确认的字体和三线表规范、字体预检、图件重绘、PDF嵌入核查、逐页检查以及期刊模板优先规则。

## 当前宋体三线表样稿

本次实跑产物：Word（历史运行路径 `runs/writing-three-line-f1b48e8526204efaa22befca21988468/polished/manuscript.docx`）、LaTeX PDF（历史运行路径 `runs/writing-three-line-f1b48e8526204efaa22befca21988468/polished/manuscript.pdf`）。两种格式各 3 页，全部 6 页已逐页检查，标题为黑色，中文宋体与西文 Times New Roman 一致；表格为白底、双向居中的三线表。

本次字体审计（历史运行路径 `runs/writing-three-line-f1b48e8526204efaa22befca21988468/font-audit.json`）通过：PDF 实际字体均已嵌入，无字体替换告警。PDF 内容流中的三线宽度为约 0.996264 / 0.498132 / 0.996264 bp，对应 TeX 的 1.0 / 0.5 / 1.0 pt。导出专项 19 项、写作专项 7 项、绘图专项 8 项全部通过。实际生成与检查记录属于本次产物，未沿用上一版版式验收。

## 上一版 Noto 样稿的验证记录

旧样稿：Word（历史运行路径 `runs/writing-fonts-fc14c307b9324d828c53c95c9a7d874c/final/manuscript.docx`）、LaTeX PDF（历史运行路径 `runs/writing-fonts-fc14c307b9324d828c53c95c9a7d874c/final/manuscript.pdf`）。这些文件属于此前 Noto 方案，不是新的宋体三线表产物。旧版两种格式各 3 页，所有页面已检查；旧版字体审计（历史运行路径 `runs/writing-fonts-fc14c307b9324d828c53c95c9a7d874c/font-audit.json`）确认当时主题覆盖为空、PDF 字体嵌入、TeX 字体警告为空。新方案须使用自己的生成、渲染和检查记录。

全套回归运行 226 项，220 通过、6 项因项目解释器未装 python-docx 跳过。随后最终排版调整的文档专项 18/18 通过；缺字体停止预览的写作专项 7/7、Web专项 5/5 通过。Word 文档专项使用实际 bundled 文档运行时，字体安装、Word 渲染、Visio 重绘和 Tectonic 编译均为真实执行。
