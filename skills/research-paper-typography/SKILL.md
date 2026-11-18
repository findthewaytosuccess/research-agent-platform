---
name: research-paper-typography
description: Inspect and repair Chinese/English research-paper typography in Word and LaTeX PDFs, including font substitution, heading/body consistency, scientific tables, figure lettering and embedded fonts. Use when creating or correcting manuscript formatting; preserve scientific content and any supplied journal template.
---

# 科研论文字体与排版

把字体问题落实为可重现的导出配置，交付经过渲染检查的文稿。用户或期刊模板指定的字体、字号和页面规则优先；没有指定时，按正文、标题、图表、数学公式的角色选字，不把某一字体当成所有论文的通用标准。

在 ReproProof 项目中，用户已明确要求默认使用 `simsun-three-line`：标题纯黑，中文宋体、西文 Times New Roman，表内文字水平和垂直居中、背景全白、使用科研三线表。该要求优先于通用文档技能的灰色底纹或网格表建议；它是本项目约定，不是所有期刊的通用规则。具体线宽、字体预检和命令见[项目参考](references/reproproof.md)。

## 先定位问题

- 确认用户指出的是哪一版 Word、哪一种 PDF。LaTeX 编译 PDF 与 Word 转换 PDF 分开核对，不能互相冒充。
- 检查源码声明、实际可用字体及渲染结果三者：DOCX 的样式/直接格式/主题，LaTeX 的 fontspec/ctex 设置，PDF 的字体清单与嵌入状态。中文标点、英文缩写、数字和图中文字都要看。
- 区分未安装导致的替换、真实字重缺失、主题覆盖、图件文字过小，以及仅仅是风格偏好。保留原稿和已有结果，不改科研论点、数值、引用、署名或符号含义。

## 选择可验证的字体方案

- 给正文中文、标题中文、正文西文、标题西文分别指定字体族；粗体和斜体核实对应字形。中西文的家族可以不同，但两种导出格式应使用同一角色表。
- 预检使用实际字体文件或字体注册信息，不仅检查一个猜测的家族名称。记录字体族、样式、来源/文件及缺失项；下载字体时记录版本、许可和校验信息，不把本机商业字体复制进可分发源码包。
- 缺字体时可保存明确标记缺失的源码；渲染或编译前先解决缺失项或明确选用另一方案，不能静默替换后宣称排版通过。字体已安装不等于当前 Word/编译进程已加载，应以新实例的实际输出验证。
- 中文正文通常使用有衬线字形，标题可用无衬线字形；西文正文可搭配 Times New Roman。需要中文粗体时使用真实粗体面，避免靠倾斜/描边模拟字重。数学表达式沿用适用的数学字体，不用普通正文字体替代数学符号。

## 修复导出路径

**Word：**在正文、Title、标题、图题、表格及参考文献样式中明确 `w:rFonts` 的 `eastAsia`、`ascii`、`hAnsi`、`cs`；删除这些角色上冲突的 `eastAsiaTheme`、`asciiTheme`、`hAnsiTheme`、`cstheme`。检查 `docDefaults` 和已有 run 的直接格式是否覆盖样式。单独设置 `font.name` 不足以锁定中文字体。保留用户有意设置的代码、公式及特殊符号字体。

**LaTeX：**显式设置 CJK 正文/无衬线字体与西文正文/无衬线字体，粗体/斜体映射到已有字形；避免 ctex 的自动字体集覆盖项目配置。检查编译日志的 missing character、font not found 和 font substitution。字体名与内容仍按导出器规则验证，不执行模型生成的任意 TeX 命令。

**图件：**Word/LaTeX 的正文字体不会改变 PNG 中已栅格化的文字。需要一致风格时，从声明式图稿或数值数据重新导出；不通过修图改变数据。按论文中的最终显示尺寸检查坐标、单位、图例和 Visio 标签，不能只看原图大尺寸。

**表格：**按用户或目标期刊指定的表式设置，不能让模板的底纹、边线和默认对齐覆盖它。ReproProof 当前要求三线表，须同时检查 Word 的表级/单元格级边线与底纹，以及 LaTeX 的列格式、线型和颜色；首列和表头也必须水平、垂直居中。单元格段前段后留白应对称，避免形式上垂直居中但视觉上偏移。

## 验收与交付

1. 导出到新目录；保存字体预检与配置，保留上个版本以供比较。
2. Word 渲染成逐页图；LaTeX PDF 独立编译再渲染。使用当前可用的文档/PDF技能与 bundled 工具；若需要 LibreOffice，只用依赖发现返回的 bundled 绝对路径，不使用用户桌面安装。ReproProof 的 Windows 替代链路见下方项目参考。
3. 逐页检查中文缺字、标点、真假粗体、中英字号关系、上下标、图例、表格和分页。检查标题颜色、表格白底、三条边线与所有单元格的双向居中是否符合所选规范。字体修复改变了字宽，旧的版式验收不能沿用。
4. 用 `pdffonts` 等检查最终 PDF 的实际字体和嵌入；子集嵌入正常，Type 3 或位图字形需结合用途检查。嵌入只说明可携带字形，不能替代视觉检查。
5. 分别记录“配置已声明”“实际渲染成功”“逐页视觉检查通过”。Word 仅写入字体名称不等于 DOCX 已嵌入字体，迁移机器时说明所需字体。

交付最终 Word/PDF、可编辑源码与有用的字体配置说明；不要默认附上所有 QA 页面图。简要解释修复的实际原因和仍需外部字体/服务的项目，不承诺期刊验收或科学内容已获验证。

## ReproProof 项目

在 `ReproProof-Local-Codex` 中使用时，读取 [项目入口与字体方案](references/reproproof.md)，复用现有导出器和渲染脚本。

此 skill 可由 Codex 通过 `$research-paper-typography` 单独调用。ReproProof 平台还通过固定注册的 `runtime.json` 在任务运行时读取本文件与项目参考，保存文件哈希和技能快照；规划器从受支持的字体方案中选择，执行器只调用项目登记的排版工具。Markdown 中的命令不作为可执行代码，未知 skill 或任意第三方 skill 不会自动接入。

平台根据确定性字体、表格、PDF与页面几何检查决定复用、重新导出或有限修复。机器检查通过不代表所有视觉缺陷已被识别；整体美观、复杂字形、期刊要求和科研内容仍待作者审核。不要把这条运行时链路描述成已具备任意技能执行或完整自主视觉审稿能力。
