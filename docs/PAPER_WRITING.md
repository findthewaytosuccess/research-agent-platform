# Idea 库与论文写作

本模块把研究者保存的 idea、文献库条目和已核验实验组织为论文文稿，导出 LaTeX、BibTeX、Word，并生成数据图与流程图。它提供写作和排版能力，不替代作者对主张、署名、引用、创新性及目标期刊格式的判断。

## 从网页开始

启动项目后打开 http://127.0.0.1:8765 ，进入 Idea 库。每个 idea 可保存研究问题、动机、假设、方法、预期贡献、局限、标签、作者、语言，以及关联文献与实验包。保存与修改都产生带内容哈希的版本，写作使用其中一个冻结版本。

1. 新建或编辑 idea，明确哪些内容是拟议工作。
2. 关联文献库 ID；有实验结果时，填写本项目实验包目录，不能用手写结果表冒充实验回执。
3. 选择离线、DeepSeek 或本地模型，以及 Word/LaTeX 输出格式。
4. 按需要选择 SVG 或原生 Visio 流程图。
5. 查看写作产物、图稿和证据检查记录，检查排版后再用于投稿或对外分享。

Idea 的 `status`（idea/planned/tested/writing）是用户工作标签。即使标为 tested，也不会自动成为科学已验证状态。

## 私有 idea 与模型选择

`allow_remote` 默认为 false。自动模式在该值为 false 时使用离线写作，不会因为机器已经配置 DeepSeek 密钥就发送 idea。主流程同时使用离线意图识别、关闭公开检索并禁用自动MCP分支，防止内容通过分类、搜索或工具旁路发送。显式选择 DeepSeek 但没有授权时会报错。使用本地兼容模型可选择 `--provider local`，模型服务仍需用户部署。

将 `allow_remote` 明确改为 true，表示允许把该 idea、本轮所选文献片段及核验摘要交给远程生成模型。应用密钥只用于服务端鉴权，不写进 idea、文稿或图稿。`.env.example` 仅列变量名，程序不会自动读取 `.env`。

当前文献提示最多包含每篇的前6000字符；没有展示的内容不能被当作已完成全文审阅。已归档全文快照若不可用，写作会降为实际可读的摘要或题录级别，不继续标作取得全文。自动检查可以发现未知引用和一些明显不支持的表述，但无法保证所有语义推论正确。

## 创建和使用 idea

先准备一个 UTF-8 JSON 文件，例如 `my-idea.json`：

```json
{
  "title": "周期梯度中的长期记忆作用",
  "research_question": "去掉二阶矩的历史最大值后，有限步数轨迹会如何变化？",
  "motivation": "通过受控对照理解优化方法中的记忆机制。",
  "hypothesis": "历史最大值约束可能改变该实例中的更新方向。",
  "proposed_method": "固定输入、初始化和预算，对比基线、目标方法及去最大值消融。",
  "expected_contribution": "给出限定条件下可追溯的机制对照。",
  "limitations": "有限确定性实例不能代替一般收敛证明或多数据集评估。",
  "tags": ["优化", "待验证"],
  "status": "idea",
  "citation_ids": [],
  "evidence_paths": [],
  "authors": [],
  "language": "zh",
  "allow_remote": false
}
```

署名为空时不自动编造作者。`citation_ids` 使用文献库返回的 `lib_...` ID；`evidence_paths` 使用实验包目录，其下须有本项目可重放的 `manifest.json`。先完成文献整理或实验，再把真实标识填入。

```powershell
cd D:\ResearchAgent\ReproProof-Local-Codex
.venv\Scripts\python.exe start.py idea-create --file my-idea.json
.venv\Scripts\python.exe start.py idea-list
.venv\Scripts\python.exe start.py write-paper --idea "实际idea_id" --provider offline --formats latex docx
```

只导出 LaTeX 源码，不启动编译：

```powershell
.venv\Scripts\python.exe start.py write-paper --idea "实际idea_id" --provider offline --formats latex --no-compile
```

已明确开启远程授权的 idea 可以使用：

```powershell
.venv\Scripts\python.exe start.py write-paper --idea "实际idea_id" --provider deepseek --formats latex docx --diagram visio
```

新结果写入唯一的 `runs/writing-<id>` 目录，旧文稿不会被覆盖。若使用自定义 `--out`，idea 与文献库默认从该目录的 `ideas.sqlite`、`library.sqlite` 读取。

## 写作与证据的分工

写作段落分为 proposal、literature、observation：

- proposal 表达假设和拟进行工作，不能写成已经完成的实证结果。
- literature 必须引用实际选取的文献 ID；纯题录不能独立支持方法或性能主张。
- observation 必须关联本轮独立重放成功的实验记录。模型不在这类段落中生成数值，结果表由程序读取核验产物后插入。

支持的实验输入包括原有科学适配器证据包和论文复现配方证据包。写作入口重新核验其原始产物，只有 `verification_recomputed=true` 且状态为 supported 或 mismatch 的记录可进入结果部分。mismatch 仍是可报告的负结果；损坏的证据不能进入论文。

没有实验包时，文稿保持研究方案与待检假设，不补造提升比例、显著性、样本量或结果图。引用编号由导出器生成，未声明的引用会被拒绝。模型结构或证据检查失败时最多进行一次修正，原回复和校验记录保留。

这些门禁不证明论文具有创新性，也不自动建立“首次”“最先进”或统计显著性。作者仍需审阅推论、负结果、引用与实际研究贡献。

## Word 排版与验收

Word 使用 `python-docx`，标题为真正的 Title 样式，默认 Letter 纵向、1英寸页边距、11pt正文。图表按实际章节顺序编号，表头可跨页重复，图与图题保持在一起。单图可通过 `max_height_inches` 控制高度；默认3.15英寸，范围1至4.8英寸。

当前按用户指定的 `simsun-three-line` 方案排版：标题纯黑，中文标题、正文和图表文字为宋体，西文为 Times New Roman。宋体没有独立粗体字形时采用常规字形和字号层级，不替换成其他中文字体。表格全部白底，所有单元格（含表头与首列）水平、垂直居中；仅保留顶线、表头下横线、底线，线宽分别为1.0pt、0.5pt、1.0pt，无其他横线和竖线。此用户规范优先于通用文档技能的底纹或网格表建议。

本机文档运行时由 `.artifact-runtime.json` 指向 Codex 提供的 bundled Python，其中包含 python-docx；`REPROPROOF_DOCX_PYTHON` 可覆盖文档解释器路径。系统或项目 Python 用于主应用，实际 DOCX 导出通过配置的文档运行时执行。

当前 bundled 环境没有 LibreOffice，因此 `scripts/render_manuscript.py` 保留原 `render_docx.py` 的逐页栅格化流程，只将 DOCX→PDF 转换改为独立隐藏 Word COM 实例；随后用 bundled Poppler 输出每页 PNG。转换只操作新生成的文档，不接管用户已打开的 Word 文档。

生成、渲染和人工视觉检查是三个独立状态。`docx_layout_status=rendered_pending_visual_review` 表示已有页面图，不表示自动检查已经发现所有版式问题。最终交付仍应逐页检查字形、表格、图片和分页。

**公式边界：**导出器支持受限数学 LaTeX；Word 中的公式若提供预渲染 `image_path`，以图片插入，不能称作原生可编辑 Word 公式。缺少公式图时会明确拒绝将裸 LaTeX 写成 Word 数学排版。当前没有通用的 LaTeX→OMML 转换器。

## LaTeX 源码与 PDF 编译

输出包括 `manuscript.tex`、`references.bib` 和冻结图件。正文、标题、表格与引用字段经过转义，不能变成任意 TeX 文件读取或 shell 命令。中文模板使用 ctex/fontspec，英文使用 article；默认中文为宋体、西文为 Times New Roman，标题纯黑。LaTeX 表格用 `booktabs` 对应三条黑线，配合 `array` 的居中 `m{...}` 列实现水平、垂直居中，背景为白色。字体预检与迁移详见 [字体规范](TYPOGRAPHY.md)。迁移到其他机器或 Overleaf 时，先确认目标环境有用户指定字体；缺失应明确报告或经用户指定改用其他方案，程序不会上传系统字体。

导出器支持 XeLaTeX，以及由 `REPROPROOF_TECTONIC` 指定或 PATH 中找到的 Tectonic。项目当前在 `.tools/tectonic/tectonic.exe` 保存了已校验官方发布包；`write-paper` 优先使用显式设置的 `REPROPROOF_TECTONIC`，否则使用该项目路径，并向导出器转发明确配置的 `FONTCONFIG_FILE`。Tectonic 首次编译可能下载并缓存所需 TeX 资源。

- XeLaTeX 使用 `-no-shell-escape`；有参考文献时还需 BibTeX。
- Tectonic 使用 `--untrusted --keep-logs`，不启用 shell escape，超时120秒。
- `compile_status=compiled` 只在真正生成 LaTeX PDF 后记录，并保存其哈希。
- 缺编译器、缺依赖、超时或编译失败都会单独报告；不拿 Word 渲染出的 PDF 冒充 LaTeX 编译结果。
- 先编译 LaTeX，再同目录补导出 Word，不会抹掉已有编译回执。

Word 的打印式布局和当前 LaTeX article 模板是通用论文版式，并不自动符合某个期刊、会议或学校的投稿规范。尚未接入 IEEE/ACM 等模板包的完整格式验收，也不会自动投稿。

## 图表与 Visio

```powershell
.venv\Scripts\python.exe start.py tools
.venv\Scripts\python.exe start.py plot --spec plot-spec.json --out runs/figures
.venv\Scripts\python.exe start.py diagram --spec diagram-spec.json --engine visio --out runs/figures
```

Matplotlib 接受声明式折线、散点、柱状图和已有误差数据，导出 PNG/SVG/PDF；不执行模型生成的任意绘图脚本。写作中的结果图由已经重放的实验指标生成，绘图工具自身不会证明用户任意输入数据的真实性。

原生 Visio 通过独立 InvisibleApp COM 实例创建可编辑形状和连接线，输出 `.vsdx`、SVG、PNG。缺安装、许可或导出失败会明确记录，不以普通SVG冒充Visio成功。输入 spec、图源、环境版本及文件哈希随产物保存。详细 schema 和限制见 [科研绘图工具](SCIENTIFIC_TOOLS.md)。

工具目录区分安装、接入和实际验证。当前使用的开源库包括 NumPy、Matplotlib、LangGraph、FastEmbed、pypdf、官方 MCP SDK 与文档运行时的 python-docx，另接入 Tectonic；Visio 是本机商业应用。SciPy、pandas 当前尚未作为专用科研工具接入。本项目没有因列出 GitHub 地址就自动信任或执行第三方仓库。

## 本轮实跑

公开合成示范 idea 为 `idea_761aebf1b9f04a099ec395b119f92633`，研究内容来自此前有限优化反例的真实核验记录，用于验证写作链路，不代表用户原创发现。

最终产物在 `runs/writing-b29140464c044b79914fbbe8c67a64f1/final/`：

- Word文稿（历史运行路径 `runs/writing-b29140464c044b79914fbbe8c67a64f1/final/manuscript.docx`）：已实际生成，3页布局经渲染与逐页检查。
- LaTeX源码（历史运行路径 `runs/writing-b29140464c044b79914fbbe8c67a64f1/final/manuscript.tex`） 与 BibTeX（历史运行路径 `runs/writing-b29140464c044b79914fbbe8c67a64f1/final/references.bib`）。
- LaTeX编译PDF（历史运行路径 `runs/writing-b29140464c044b79914fbbe8c67a64f1/final/manuscript.pdf`）：Tectonic真实编译成功，独立于Word渲染PDF。
- 导出与编译记录（历史运行路径 `runs/writing-b29140464c044b79914fbbe8c67a64f1/final/export-manifest.json`）。

每次常规写作还保存 idea快照、来源/实验依据、模型回复与校验、图稿记录、文稿结构、导出日志和写作审计。最终作者审核不应省略；其中的自动状态和测试结果不是出版质量或科学新颖性的证明。
