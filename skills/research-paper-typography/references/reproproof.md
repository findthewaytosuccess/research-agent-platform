# ReproProof 项目入口

在包含 `start.py`、`README.md`、`reproproof/manuscript_export.py` 的项目根目录运行。当前工作区示例为 `D:\ResearchAgent\ReproProof-Local-Codex`，迁移机器时按实际位置调整。

## 平台运行时入口

平台的 `reproproof.skill_runtime` 只读取已固定注册的项目 skill。当前注册的是 `research-paper-typography`：`runtime.json` 描述支持的字体配置、工具与检查，运行时实际读取 `SKILL.md` 和本参考文件，将其内容及哈希保存为技能快照。模型可以选择支持的配置，不能添加 shell、任意 Python 或未登记工具；离线规则路径同样保留明确的规划记录。

已有文稿可在网页资料栏中选择，随后在聊天框输入排版要求；也可使用：

```powershell
.venv\Scripts\python.exe start.py skills
.venv\Scripts\python.exe start.py format-paper --source "writing-实际记录ID" --out runs --provider offline --request "标题纯黑，中文宋体，英文Times New Roman，表格白底双向居中三线表，检查并修复排版。"
```

`--source` 是 `--out` 内已有文稿目录的相对标识或绝对路径，目录需有平台可编辑的结构化文稿；不要把任意 DOCX/PDF 路径当作这个参数。`format_manuscript(request, source_run, out, provider=...)` 是对应 Python 入口。新一轮保留原稿，写入独立 `formatting-<id>` 目录。

执行器根据检查结果选择复用已符合规范的产物，或从结构化原稿重新生成；检查不通过时只执行受支持的重新导出、缩减插图等有限修复。`completed` 表示登记的机器检查通过，并不等于所有视觉缺陷已被识别；结果仍保留 `human_review_required=true`、`automatic_visual_review=false`。详见项目 `docs/AUTONOMOUS_FORMATTING.md`，以实际代码支持的入口和状态为准。

## 字体配置

`reproproof/typography.py` 是字体方案的实现入口，先用 `--help` 与实际代码核对接口；不要把这份 skill 中的示例视为运行成功证据。

```powershell
.venv\Scripts\python.exe -m reproproof.typography --profile simsun-three-line
```

用户已明确指定的默认方案为 `simsun-three-line`：

| 角色 | 字体 |
|---|---|
| 中文正文、标题、表格和图件文字 | 宋体（SimSun） |
| 西文正文 | Times New Roman |
| 西文标题、表格和图件文字 | Times New Roman |

标题颜色为纯黑 `#000000`，并清除主题色覆盖。本机宋体没有独立的粗体字形，因此默认使用宋体常规，通过字号和间距区分标题层级；不换成微软雅黑或 Noto，也不把模拟加粗称为真实粗体。用户明确要求另一字重时，再针对其指定字体确认可用字形。

表格规范：所有单元格（含表头、首列）文字水平和垂直居中、白色背景，无交替底纹；仅有黑色顶线、表头下横线、底线。Word 顶线/底线为 `1.0pt`，表头下线为 `0.5pt`，其他表级与单元格级边线显式关闭。LaTeX 使用 `booktabs` 的对应三线与 `array` 的居中 `m{...}` 列，顶底线 `1.0pt`、表头下线 `0.5pt`。跨页长表可以重复表头，不能新增数据行分隔线或竖线。

这些是当前用户对本项目的明确要求，优先于通用文档技能的灰色网格表建议；如果后续提供期刊模板，以当轮明确要求为准。`academic-noto` 和 `windows-classic` 保留为显式选项，不作为缺字时的无声替换。应从预检和实现读取各方案实际角色表。

默认方案依赖本机宋体和 Times New Roman，不需运行 Noto 安装脚本。选用 `academic-noto` 时才按需使用 `scripts/setup_paper_fonts.py`；运行前核对其 `--help`、固定上游版本与许可处理。宋体、Times New Roman、Arial 等本机商业字体不随源码打包。

字体方案通过 `--font-profile` 传给导出器；常规写作可用 `REPROPROOF_FONT_PROFILE`。只修字体时复用已保存的 `manuscript.json`，无需重调远程模型或重跑科学实验。

```powershell
$env:REPROPROOF_FONT_PROFILE="simsun-three-line"
# 文档解释器由当前 .artifact-runtime.json 或环境配置定位，不硬编码旧 runtime 版本。
$runtime = Get-Content .artifact-runtime.json | ConvertFrom-Json
& $runtime.docx_python -m reproproof.manuscript_export --input "已有研究目录\manuscript.json" --out "新的导出目录" --formats latex docx --font-profile simsun-three-line --compile-latex
```

编译器可由 `REPROPROOF_TECTONIC` 显式指定。存在项目便携版本时可将其设为 `.tools\tectonic\tectonic.exe` 的实际绝对路径，`FONTCONFIG_FILE` 使用项目确认可用的字体配置。不要在导出进程中转发模型密钥。

## 渲染与检查

通过可用的 `load_workspace_dependencies` 查找当前 bundled Python、Poppler 和文档技能路径，核对 `.artifact-runtime.json` 是否指向仍存在的版本；应用升级后不要假定旧 WindowsApps 路径一直有效。

本项目 `scripts/render_manuscript.py` 复用 bundled `render_docx.py` 的栅格化流程。Windows bundled 包缺少 LibreOffice 时，由 `reproproof/office_render_worker.py` 创建独立隐藏 Word COM 实例，将新生成的 Word 转成 PDF，再由 Poppler 渲染。只关闭本次创建的文档/应用，不接管用户正在编辑的文档。

```powershell
& $runtime.docx_python scripts\render_manuscript.py "新的导出目录\manuscript.docx" --out "新的Word检查目录" --renderer $runtime.render_docx --office-python $runtime.office_python --poppler $runtime.poppler
$pdffonts = Join-Path $runtime.poppler "pdffonts.exe"
if (Test-Path -LiteralPath $pdffonts) { & $pdffonts "新的导出目录\manuscript.pdf" }
& (Join-Path $runtime.poppler "pdftoppm.exe") -r 144 -png "新的导出目录\manuscript.pdf" "已创建的PDF检查目录\page"
```

这两个 PDF 来源不同：导出目录的 `manuscript.pdf` 应来自 LaTeX 编译，Word 检查目录的 PDF 只作为 Word 渲染中间产物。分别检查所有页面和字体清单。确认输入数字/引用未变，再记录新版本版式检查；不要覆盖旧版本的审计结果。

项目提供可复用的结构检查命令，同时检查 DOCX 主题字体覆盖、两个 PDF 的实际字体嵌入，以及 LaTeX 字体警告；bundled Poppler 没有 `pdffonts.exe` 时可使用此命令：

```powershell
.venv\Scripts\python.exe scripts\audit_paper_fonts.py --docx "新的导出目录\manuscript.docx" --pdf "新的导出目录\manuscript.pdf" "新的Word检查目录\manuscript.pdf" --latex-log "新的导出目录\manuscript.log" --out "新的检查目录\font-audit.json"
```

检查报告保留所检文件哈希；`passed=false` 时查看具体覆盖、未嵌入字体或警告并修复。`passed=true` 只表示这些结构检查通过，不证明所有字形与视觉排版正确，也不能替代上述逐页检查。

表格还需检查 OOXML 的居中、白底和边线结构，并在最终页面确认没有竖线、内部横线或灰色表头。字体审计脚本不代替这些三线表检查。

只修改了字体映射、角色尺寸或表式时，运行受影响的 typography/exporter 专项测试；实际 Word 与 PDF 的渲染检查仍必需。完整回归按改动范围执行，不为每次微调重复调用模型。
