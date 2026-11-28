# ReproProof 科研工作台

公开基准修复包含文献检索与停滞控制、项目历史补读、答案状态和重排对照。使用说明与复演命令见[基准驱动的改进记录](docs/benchmarks/BENCHMARK_REPAIRS.md)。第二轮增补了论文证据角色、数值核对及新论文对照，见[修复与验收记录](docs/benchmarks/ROUND2_REPAIRS.md)。

左侧「研究项目」打开项目主页，列出属于该项目的对话。点击「新建对话」后发送第一条消息，便会在该项目内建立独立会话。可以在对话旁的「⋯」重命名、移动或删除对话，在「回收站」恢复原对话、消息和项目归属。升级前的对话保留在最近列表，可按需要移入项目。

「项目文献」打开对应项目的文献库，可新建子分类、批量归档和选取本轮资料。同一篇论文可以归入多个项目；父分类的文献列表和导出按论文去重。

深度文献研究现在可以把带出处的比较、保留假设和实验协议交给父研究，并在后续版本读取实际检索实验回执。[工作流、复演命令与评测方案](docs/STRUCTURED_RESEARCH_PLAN.md)

在聊天中可以要求“比较这几篇论文实际采用的方法，并给出原文”。离线模式按篇列出可定位的方法原句。DeepSeek 可在同一维度上比较两篇论文，核读时需要从打乱顺序的原句中重新找到每条释义的出处。报告会保留摘要或全文标记、下一步需要核对的条件。已定位原句但未取得充分比较证据时，工作台显示部分结果。

工作台可查看当前研究的模型用量、条件版本、工具观察和工件引用。长会话对照及故障复演入口见[Harness 能力对账](HARNESS_MATURITY_AUDIT.md)和[复演手册](docs/HARNESS_REPLAY.md)。

在「当前研究与记忆」可管理本会话的条件、进度和实验版本。打开「项目记忆」可登记项目默认约定，让同项目的新对话继承；还可以检索其他对话里有原话的决定和有实验回执的历史结果。[会话操作](docs/conversation-memory/README.md) · [项目记忆与复演](docs/conversation-memory/PROJECT_MEMORY.md)

专业研究项目可从论文依据生成方法规格，委托 Pi 编辑数值源码，经冻结后的 Runtime 执行、独立评分和可选 Reviewer 复核，下载逐行结果和复演包。[专业任务操作说明](docs/research-orchestration/README.md)

深度研究的「证据与实验工具协作」模式可主动取得全文、定位原文，在用户登记的 CSV 上调用 Python 插件、生成数值预测程序或使用已授权的 MCP 服务。实验结果附逐样本数据、可下载图表及独立回执。工作台侧栏进入「深度研究 → 研究能力」即可导入本机工具和技能。[安装、使用与复演](docs/research-harness/README.md)

在工作台侧栏选择「深度研究」，可按子问题补查论文、定位正文、比较实验口径、批判候选方向，并在预算内运行检索策略对照实验。也可用 `python start.py research-deep --question "比较异常检测的评价协议并设计公平消融"`。查看[使用说明与复演命令](docs/research-analyst/README.md)。

面向多个学科的本地科研工作智能体：文献检索与 RAG、证据比较、假设与实验设计、注册工具执行及独立重放、论文写作和确定性科研绘图。数据不足时说明缺项，不把示例或模型生成值当作真实实验。

## 先审阅任务计划

独立命令 `plan-task` 可把当前研究目标拆成任务、依赖、预期产物和待确认问题。默认使用离线规则。

```bash
python start.py plan-task --question "调研相关论文，同时核验已有CSV，最后整理报告" --out runs/my-first-task-plan
```

请指定一个新目录。打开 `plan.md` 审阅任务顺序，或读取 `plan.json` 获取结构化计划。所有步骤都待执行。字段、模型选项和限制见 [任务 DAG 规划器 V1](docs/TASK_DAG_V1.md)。

## 项目结构与团队开发

要执行已审核的本地任务计划，可使用独立的科研工作流 Runtime。它将任务绑定到五个固定处理器，保存原始资料和证据的精确版本，并支持中断恢复。首次体验可运行 `python scripts/demo_research_workflow.py --out runs/my-runtime-demo`，打开生成的 `D1/report-view.md`。命令、绑定示例和故障处理见 [科研工作流 Runtime V1](docs/RESEARCH_WORKFLOW_RUNTIME_V1.md)。

本项目以 FastAPI 和 Uvicorn 提供本地工作台，按模块注册路由；Pydantic 校验请求，研究任务在独立线程池中执行。前端为原生 HTML/CSS/JavaScript，普通答复支持 NDJSON 实时输出，研究任务保留进度查询。LangGraph/SQLite 负责科研状态与检查点。启动方式和离线交互文档见 [FastAPI 后端说明](docs/FASTAPI_WORKBENCH.md)。

| 目录/文件 | 用途 |
|---|---|
| `start.py`、`reproproof/` | CLI、HTTP 后端、Agent、模型、RAG、实验核验 |
| `reproproof/static/` | 对话式前端，无独立 Node 服务 |
| `reproproof/paper_figures/` | 统计图、方法图、来源/数值检查、论文模板检查 |
| `examples/`、`verified_examples/` | 公开/合成输入、冻结实验及可复核回执 |
| `templates/`、`skills/` | 注册会刊/绘图模板和项目技能；原件哈希需保留 |
| `tests/`、`scripts/`、`docs/` | 回归、演示/工具、技术文档 |
| `release_evidence/` | 随版本保留的公开/合成验收证据 |
| `runs/`、`output/` | 本机任务、私有上传、数据库、生成结果；不提交 |
| `.env.example`、`.artifact-runtime.example.json` | 安全配置参考；不含密钥或本机路径 |

多人协作见 [CONTRIBUTING.md](CONTRIBUTING.md)，仓库创建、浏览器授权、保护规则与权限边界见 [GitHub 接入说明](docs/GITHUB_COLLABORATION.md)。计划使用私有仓库 `research-agent-platform`，稳定分支 `main`，功能分支 `feat/*`。仓库 URL 和首次 push 状态以实际验收为准。

`.env.example` 只是变量清单，程序不会自动加载 `.env`。新同学按下方步骤建立自己的虚拟环境；不要覆盖已存在的 `.venv` 或复制他人的密钥。运行时 JSON 可参考 `.artifact-runtime.example.json` 配置到被忽略的 `.artifact-runtime.json`，已有本机配置无需替换。

SQLite 数据库在第一次运行时自动创建，无需数据库密码或额外迁移命令：HTTP 服务使用 `runs/chat-history.sqlite`、`runs/library.sqlite`、`runs/ideas.sqlite` 和 `runs/private-uploads/uploads.sqlite`；RAG 索引位于 `runs/knowledge/`，各任务检查点在对应任务目录。不要提交这些运行数据库。备份、迁移或删除已有用户数据应单独处理。

历史本机交付说明、模型联调路径和 Office/字体可用性仅描述作者当时环境，部分记录按 `.gitignore` 保留在本地；新克隆请用随包样例实际复验。私有运行资料与外层大型参考资源包不属于源代码上传范围。

论文绘图新增“数据/方法来源 → 确定性绘制 → 独立数值/结构核验 → PDF 与可编辑源文件”流程，支持网页队列、取消恢复、真实模板测宽与编译。全程禁用图像生成模型。入口、规格与限制见 [论文绘图模块](docs/PAPER_FIGURES.md)；一键实跑 `python scripts/demo_paper_figures.py`。DF 示例是明确标注的接口测试数据，不代表真实 DF-Former 论文实验。

科研绘图已接入 Agent 与 MCP：可直接复用用户提供的53页PPT绘图模板，或生成神经网络/卫星场景的Python预览、原生PPT和Visio图稿。见 [科研绘图使用方法](docs/SCIENTIFIC_FIGURES.md) 与 [本机验收](SCIENTIFIC_FIGURES_ACCEPTANCE.md)。

已接入会刊模板选择、原件副本填稿、实际编译/Word 渲染，以及同会话模板切换。使用方法与限制见 [会刊模板接入](docs/TEMPLATES.md)，本次实跑记录见 [模板接入验收](TEMPLATE_ACCEPTANCE_REPORT.md)。

写作与排版现使用有预算、可恢复的校验闭环：先预检，再分节生成与修复，失败停止，恢复时重新校验已有结果。规则、命令和边界见 [写作恢复流程](docs/AUTHORING_RECOVERY.md)，本机实跑见 [改进验收](AUTHORING_RECOVERY_ACCEPTANCE.md)。

从研究问题和指定资料出发，检索原文，冻结实验协议，独立重算结果，再把带证据编号的判定带入聊天、报告和文稿。网页支持会话内上传 PDF、CSV、Markdown 和文本。文本层 PDF 需要 pypdf，扫描件需先 OCR。

## 文献、网页线索与全文获取

日常调研使用 `start.py ask` 或 `reproproof.agent.run_agent`：默认从 Europe PMC、arXiv、Crossref 和 OpenAlex 四个学术来源检索。配置 `BRAVE_SEARCH_API_KEY` 后，同一调研还会取得独立的网页线索；未配置时明确记录网页搜索未执行，学术 API 检索继续。网页摘要不进入论文正文 RAG，也不计入论文数。

在网页的「文献库」输入关键词、DOI 或 arXiv 编号，点击「联网检索并入库」。工作台按专题保存题录，并尝试取得开放全文。一般调研的检索结果也可从「证据」加入文库。支持 PMC XML、arXiv HTML/PDF、ACL Anthology 和 PMLR 正式论文 PDF，以及候选位置中可识别的 Zenodo 公开 PDF 文件。下载后的原文须通过身份和内容检查。

文库可筛选「待补全文」。使用条目中的开放版本、出版社或西安交大图书馆入口核对访问条件。取得 PDF 后，在原条目点「补入已取得的 PDF」，系统核对身份、保留笔记和专题归属，将全文存为本机私有资料。「下载 PDF 原文」返回保存的 PDF，其他可读格式提供全文文本。已取得 arXiv 网页全文的条目还可直接打开同版本的官方 PDF。

配置、常规命令、获取状态、测试与官方依据见 [资源检索使用说明](docs/RESOURCE_SEARCH.md)；论文来源与证据字段见 [文献来源](docs/LITERATURE_SOURCES.md)。

手机号用户管理已接入主线 FastAPI 工作台，统一运行 `python start.py serve`，配置与接入说明见 [用户模块整合](docs/FASTAPI_AUTH_MIGRATION.md)，请求格式见 [账号接口](docs/PHONE_AUTH_API.md)。 设置 `REPROPROOF_CHAT_BACKEND=mysql` 可将聊天和上下文保存到账号所在 MySQL，历史数据导入见 [MySQL 迁移说明](docs/MYSQL_CONVERSATION_ASSESSMENT.md)。

## 从零开始

Windows 客户端、手机号/Qwen 与 DeepSeek Key 双登录、用户数据隔离及部署步骤见 [客户端与权限说明](docs/WINDOWS_CLIENT_AND_AUTH.md)。

在包含 `start.py` 的项目根目录运行。Python 3.10+ 即可用标准库完成下面的离线演示。演示把两份合成方法笔记和原始 CSV 分两轮交给普通研究入口，生成可复查的 Markdown 报告并打印路径。

```bash
python scripts/demo_research_project.py
python scripts/benchmark_transfer.py
python start.py serve
```

配置账号数据库后，Windows 上可运行 `.\scripts\start_authenticated.ps1 -NoLocalModels`。用 DeepSeek API Key 登录即可通过该账号的凭据调用 DeepSeek。手机号账号在此模式使用离线工作台。文献检索使用 BM25，数值实验使用 CPU。命令行研究可读取 `DEEPSEEK_API_KEY` 或 `DEEPSEEK_APIKEY`。详细步骤见[客户端与权限说明](docs/WINDOWS_CLIENT_AND_AUTH.md)。

打开 <http://127.0.0.1:8765>。点击输入框的附件按钮，上传资料。在“配对比较的参数与判定条件”里选择填写本轮 CSV 比较条件，提供列名、方法名、指标方向、重复次数与阈值。平均口径和最佳口径都显示在结果中。离线精读显示可定位摘录，本地模型可以进一步提炼文献观点。私有文件采用本地处理；公有来源的扩展检索通过资料范围选项控制。

## 完整依赖与复跑

使用专用环境安装完整依赖。Python 3.11 或 3.12 适合从当前平台解析依赖。历史 Windows 锁文件绑定了特定平台和版本，其他平台可从 requirements.in 解析。CLI 支持模型标识及网络条件的设置见下方“联网发现和模型切换”。

```bash
python -m venv .venv
```

Windows PowerShell 使用以下命令。

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.in -r requirements-authoring.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe scripts/validate_clean.py
```

Linux、WSL 或 macOS 使用以下命令。

```bash
.venv/bin/python -m pip install -r requirements.in -r requirements-authoring.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/validate_clean.py
```

新运行默认在安装了 LangGraph 与 SQLite checkpoint 包时使用原生 LangGraph。精简环境可使用随包的顺序调度器，结果标注为 `SQLite-sequential`。两个后端分别持久化；已有检查点通过原后端恢复。可通过环境变量 `REPROPROOF_GRAPH_BACKEND=langgraph` 或 `sqlite` 指定新运行的后端。可选的向量检索需要 fastembed 和本地嵌入权重，演示使用离线词项检索。

## 新版入口与证据

- `scripts/demo_research_project.py` 用两个回合检查指定来源、缺表状态、两种比较口径和重放。
- `start.py compare-paired --help` 列出单独核算 CSV 的参数。`ask` 支持 `--project-id`、`--source-scope` 和 `--paired-spec`。示例、列名和分母定义见 [配对实验比较](docs/PAIRED_COMPARISON.md)。
- `scripts/benchmark_transfer.py --help` 包含旧版工作流和直接模型对照选项。在 `claim-review.csv` 中逐条核对陈述与原文，拆分复合陈述后填写 supported、unsupported、contradicted 或 not_applicable。运行 `python scripts/benchmark_transfer.py --grade-claims <已标注CSV>` 汇总人工判读结果，空白项另列。
- 本版本的实测结果、样例报告及原始回执见 [验收记录](release_evidence/README.md)。本地接手提示词在 [CODEX_PROMPT.md](CODEX_PROMPT.md)。
- 项目支持有范围的数值、单位与方向核对，存疑释义进入复核。单篇通用语义推断、创新性判断、论文中的全部实验及模型泛化能力均需逐项验证。

## 对话界面与 MCP 工具

前端已改为对话式工作台：历史会话、底部输入框、模型选择、来源与证据抽屉。聊天记录持久化，支持基于历史的追问。完整日志留在证据中，聊天正文显示任务答案。

支持标准MCP stdio、Streamable HTTP与旧SSE，工具/资源/提示模板发现和调用。网页“工具与连接”可配置服务器并选择本轮自动工具。先试内置示范：

```powershell
.venv\Scripts\python.exe start.py mcp-setup-demo
.venv\Scripts\python.exe start.py mcp-inspect --server research-demo
.venv\Scripts\python.exe start.py ask --provider deepseek --mcp-server research-demo --question "用MCP mean工具计算1、2、3的均值"
```

配置格式、凭据引用、权限、版本兼容与实际边界见 [MCP与聊天说明](docs/MCP_CHAT.md)。

## Idea 库与论文撰写

网页新增 Idea 库，可保存研究问题、假设、方法、局限、作者，以及关联文献和实验包；每次修改保留版本。写作流程区分研究方案、文献观点和实际观察，数值结果只从独立重放成功的实验包插入。

```powershell
.venv\Scripts\python.exe start.py idea-create --file my-idea.json
.venv\Scripts\python.exe start.py idea-list
.venv\Scripts\python.exe start.py write-paper --idea "实际idea_id" --provider offline --formats latex docx
.venv\Scripts\python.exe start.py tools
```

Idea 默认 `allow_remote=false`：自动模式使用离线写作；明确授权后才可用 DeepSeek。`--provider local` 需要本地兼容模型服务。`--diagram visio` 实际调用本机 Visio 创建可编辑 VSDX；`--diagram svg` 使用矢量流程图。Matplotlib 结果图保留图源，工具目录分别显示安装与接入状态。

LaTeX 源码、BibTeX、Word和PDF编译状态分别记录；本机已用Tectonic真实编译LaTeX，并通过bundled文档运行时、Word转换和Poppler完成Word逐页渲染。Word公式若使用图片会明确标注，尚无通用原生OMML公式转换；当前通用版式不自动等于期刊投稿规范，也不自动证明创新或投稿。

完整JSON示例、运行时配置与实跑文稿见 [论文写作说明](docs/PAPER_WRITING.md)。

## 文献整理与论文复现

网页新增文献库：按专题归档、标签、阅读状态、笔记，导出BibTeX/CSV/证据矩阵；可从文库点击“复现这篇”。

论文复现按“来源 → 条件提取 → 排版方案 → 环境预检 → 基线/目标方法/消融 → 独立核验 → 报告”固定流程执行。支持先看方案再继续；冻结文件变化时拒绝按旧方案执行。示范配方只复核指定论文的有限凸反例，不能宣称任意论文全部实验自动复现。

```powershell
.venv\Scripts\python.exe start.py ask --provider deepseek --paper arxiv:1904.09237 --plan-only --question "请制定这篇论文一维凸优化反例的局部复现方案"
.venv\Scripts\python.exe start.py reproduce --paper arxiv:1904.09237 --provider offline --question "复现论文的一维周期凸优化反例"
.venv\Scripts\python.exe start.py reproduce-continue "实际reproduction目录"
```

完整用法与范围见 [论文复现](docs/PAPER_REPRODUCTION.md) 和 [文献库](docs/LITERATURE_LIBRARY.md)。当前无Docker；外部仓库只进入方案与缺口，不在宿主机自动执行。自有 PDF 可通过网页附件上传或在 CLI 指定，选择 local/offline。网页也支持公开标识和已入库资料。

## 可选 Jev 意图识别

已接入 TypeSafe Jev 的 Choice 接口。网页“意图识别”可选 Jev，CLI 使用 `--intent-provider jev`。需单独配置 `TYPESAFE_API_KEY`（也支持 `JEV_API_KEY`）；DeepSeek 密钥不能替代它。当前机器尚无 TypeSafe 密钥，Jev 协议测试通过，真实速度/准确率尚未实测。默认分类器保持原模型。

```powershell
.venv\Scripts\python.exe start.py intent --intent-provider jev --question "帮我调研聚合物导热率文献"
.venv\Scripts\python.exe start.py ask --provider deepseek --intent-provider jev --question "帮我调研聚合物导热率文献"
.venv\Scripts\python.exe start.py benchmark-intent --provider deepseek --intent-provider model --intent-provider jev
```

Jev只选类别；需要生成英文检索词时使用独立节点，分别统计耗时。配置、阈值和测速边界见 [Jev接入说明](docs/JEV.md)。

## 兼容入口与验收

```powershell
.venv\Scripts\python.exe start.py serve
```

打开 http://127.0.0.1:8765 。页面提供自由输入问题、选择资料/候选协议、执行进度、计划和证据查看。Web 入口支持 DeepSeek/本地/离线模型、公开文献检索和随包资料；自有资料可在网页中上传或用 CLI 本地模式处理。

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
python start.py demo
python start.py demo-branches
python start.py evaluate
python -m reproproof list
```

`demo` 保留原五个适配器正反例；`demo-branches` 运行十条独立研究分支并输出 `demo-index.md/json`；`evaluate` 运行五个任务×两策略，输出 `evaluation.md/json`。每次生成独立目录，不覆盖既有证据。

## 同一材料问题的两条决策路径

```powershell
python start.py research --question "材料 A 的均值是否为 2.2？能否据此比较材料性质？" --source examples/open_question/field_note.md --source examples/open_question/review_note.md
python start.py research --question "材料 A 的均值是否为 2.2？能否据此比较材料性质？" --source examples/open_question/field_note.md --source examples/open_question/review_note.md --case examples/table/mean.json
```

第一条补读来源并交付假设、控制实验与缺口；第二条预检 `table_summary` 的数据、参数、方法及主张后执行，再独立重放并引用核验指标。`--case` 现在提供候选协议，不保证执行。多个候选可重复传入；核心不按学科关键词选择 Python 模块。新增 `ask` 入口还可从明确参数与逐字段来源生成注册协议；缺条件时停止。`--max-actions 16 --max-experiments 2` 限定动作与实验次数；预算耗尽的报告保留已完成动作和具体停止原因。

完全没有资料时也可只传 `--question`，输出待补证设计；离线自由问题能力是确定性基线，不能宣称已完成语义文献综述。领域适配器的 schema/方法/核验要求见 `reproproof/capabilities.py`。未知领域可增加声明性研究方案，仍不能执行未经注册的代码。

```powershell
python start.py research --question "线性滤波的估计误差如何检验？" --source examples/open_question/kalman_bibliography.md --source examples/open_question/kalman_design.md
python start.py research --question "欧拉法误差如何随步数改变？" --source examples/ode/source.md --case examples/ode/pass.json --case examples/ode/coarse.json
```

Kalman 题录只证明出版元数据。随包设计是合成教学方案，列出 F/H/Q/R/P0、独立噪声轨迹、RMSE、参考实现等缺口，并没有运行滤波实验。CSV 数据也是合成记录，没有发生物理材料测量。

## 联网发现和模型切换

以下 `research --discover` 和 `search` 是兼容的 Crossref 题录入口；前者每研究最多检索一次。四源论文检索、可选网页搜索与全文获取请使用上文 `ask` 入口；需要完全关闭外部检索时显式传入 `--no-network`：

```powershell
python start.py research --question "线性滤波误差需要什么证据？" --discover --query "A New Approach to Linear Filtering and Prediction Problems R E Kalman"
python start.py search --query "A New Approach to Linear Filtering and Prediction Problems" --limit 5 --out runs/filter-papers.md
```

Crossref 返回出版元数据，不是全文。CLI 支持 UTF-8 md/txt/csv；文本 PDF 需要另装 pypdf，保留物理页与原始行号。没有扫描件 OCR 或任意网页爬虫。`ask` 入口支持 arXiv、Europe PMC、Crossref、OpenAlex 四源检索，以及已审 PMC XML、arXiv HTML/官方 PDF 获取；普通网页线索需另配 Brave key。

历史联调记录（2026-11-11）：当时 Windows 系统/进程变量名为 `DEEPSEEK_APIKEY`，已完成一次真实 DeepSeek 七步研究闭环；这不代表新增搜索来源已经完成实网验收。后端兼容 `DEEPSEEK_API_KEY` 和 `DEEPSEEK_APIKEY`；两者均非空时前者优先，不需重命名系统变量。旧进程可能未继承后来设置的变量，需要重新启动终端/服务。网页和以下 CLI 均可显式选择模型：

```powershell
python start.py research --provider deepseek --question "导热率比较还缺什么证据？" --source examples/open_question/field_note.md --source examples/open_question/review_note.md --case examples/table/mean.json
python start.py evaluate --provider deepseek
```

`DEEPSEEK_MODEL` 可指定账号可用的实际模型 ID；返回的模型名称、每次调用耗时和 usage（若服务提供）写入 plan.json。密钥不进入报告。当前远程模式仅允许随包 examples 路径；私有资料使用 offline/local。`.env.example` 仅说明变量，程序不自动读取 .env。连接失败不自动退回离线冒充模型结果。

本地 Qwen 需先部署兼容 `/v1/chat/completions` 且支持 JSON 输出的服务，再设置它实际暴露的模型 ID：

```powershell
$env:LOCAL_BASE_URL = "http://127.0.0.1:8000/v1"
$env:LOCAL_MODEL_NAME = "你的服务实际模型ID"
python start.py research --provider local --question "欧拉法误差如何验证？" --source examples/ode/source.md --case examples/ode/pass.json
python start.py evaluate --provider local
```

三台 GPU 机器分别部署/转发，不假定它们组成一个集群。本轮不下载权重、不训练；本地模式只连接回环端点且不带 DeepSeek 密钥。

## 证据与运行边界

每次研究包含 research.md、plan.json、trace.json、sources.json、corpus.txt、checks.json。`trace.json` 记录每步不可变的前后状态、选择动作、参数、工具返回和耗时。研究 schema 升为 2，旧 planner API 及实验 bundle format 1 保持可读。

成功完成核验的实验包包含 protocol、observation、verification、receipt、trace、snapshot、manifest 和 report。执行受阻保留失败 manifest/trace，不伪造成功回执。报告数字只读取独立重放返回值；总问题始终保留 pending_verification，子主张独立列出。

```powershell
python -m reproproof run examples/ode/pass.json
python -m reproproof replay "终端返回的实际run_dir"
```

CSV/ODE 是新执行；FT06 是审计已有排程；replay 是从冻结产物重新核验，不是重新运行求解器。mismatch 是科学否定结果，不能按退出码判断科学正确。旧 adapters 源码保持不变，以保留旧 receipt 的版本绑定。

固定顺序与自适应共享同一工具允许列表、门禁和预算。小样本记录路径、工具数、引用可定位性、正确/错误接受与拒绝、未决、耗时及人工介入。当前固定/自适应对照是离线策略实跑；模型协议单测使用明确标记的替身，不能当作真实模型能力评测。另已完成一次真实 DeepSeek 材料研究闭环，记录见 `runs/deepseek-live/study-b66da4b0d3dc41d4bf703b904d48cebe/`；这一次联调不等于跨领域模型能力评测。

科学核验器只运行审核注册工具：基础三适配器仍同进程执行，论文复现配方使用单独子进程，两者都不是容器隔离。外部仓库、任意脚本、动态加载用户模块均不受支持。扩展方法见 docs/EXTENDING.md。初版提示词保存在 docs/CODEX_PROMPT_ORIGINAL.md，references/ 和 verified_examples/ 保留历史回执。

## 论文字体与排版

Word 与 LaTeX 使用共享字体方案，清除主题覆盖、核查真实字重与 PDF 嵌入。默认中文宋体、西文 Times New Roman，标题纯黑，白底双向居中三线表；其他字体方案可显式选择。详见 [字体安装、检查与 skill](docs/TYPOGRAPHY.md)。

平台现在会在任务运行时读取已注册的排版 skill，并根据检查结果复用、重导出或有限修复已有文稿。网页选择待排版文稿后可直接提出要求；CLI 使用 `start.py format-paper --source "writing-实际记录ID" --provider offline --request "中文宋体、英文Times New Roman，黑色标题，白底居中三线表"`。完整接口、技能快照、检查范围及状态说明见 [平台自主排版](docs/AUTONOMOUS_FORMATTING.md)。机器检查通过仍保留作者视觉复核状态。


本机Windows复验、实际修复、原生LangGraph/Office结果与网页复演步骤见 [本机验收与合并报告](LOCAL_ACCEPTANCE_REPORT.md)。该记录与包内历史验收分开保存。
