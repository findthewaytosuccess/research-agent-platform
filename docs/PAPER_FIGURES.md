# 论文绘图模块：真实入口、统计和验收

本模块在现有项目中增量实现，使用 Matplotlib、SVG、draw.io；不调用图像生成或图像增强模型。原来的 PPT/Visio 示意图入口保留。文本模型仅用于可选方法提取；视觉模型仅用于读图审查。没有数据时返回缺项，不生成示例数值替代论文结果。

## 仓库映射与已复现问题

| 实际模块 | 本轮作用 |
|---|---|
| `reproproof/figures.py:create_plot` | 保留 line/bar/scatter 旧规格；带 `panels` 或 kind=statistical/method 的规格进入核验流程 |
| `reproproof/paper_figures/data.py` | CSV/JSON 概览、输入哈希、过滤分组聚合、逐点表、DF 均值/最好值两套结果 |
| `reproproof/adapters/paired_comparison.py` | 原有精确 Fraction 聚合与独立配对核验继续复用，不复制另一套指标定义 |
| `render.py` / `review.py` | 同一 Figure 导出、绘图库实参数组、Artist 读取、语义匹配、样式配置、严格审图错误和局部修复 |
| `methods.py` | 完整章节分块和引用，稳定节点/端口/连接 ID，局部画布及父层箭头，SVG/draw.io |
| `paper.py` / 现有 template_export | 原始模板真实编译获取 columnwidth/textwidth，图注、正文引用、嵌入字体及页面预览 |
| `runner.py` / 现有 formatting_agent 环境函数 | 有界独立工作进程、任务锁、取消、恢复、哈希缓存、验收后发布、完整复现包 |
| 现有 `web.py` / `static` | 沿用 ThreadingHTTPServer + ThreadPoolExecutor、聊天、上传、进度轮询和下载；本仓库没有 FastAPI/SSE，未新增一套不兼容服务 |
| 现有 `agent.py` / `mcp_figure_server.py` | Agent 图节点接入，MCP `render_paper_figure`，避免论文数据图误走示意图默认样例 |

旧入口真实失败：`kind=heatmap` 被 `normalize_plot` 拒绝，仅支持 line/scatter/bar。旧版本保存在 `runs/paper-plot-baseline-20261118`，对照脚本从这个源码副本执行旧实现。新流程调试时还实际暴露并修复了 NumPy 整数日志序列化、Windows 默认 GBK 读取 UTF-8 审计文件、不可见刻度误报裁切、LaTeX 字符串边界、长图例压缩绘图区等问题。完整实验和故障注入的边界分别记录，不把缺少检测器说成旧图一定画错了。

## 运行

在项目目录使用现有虚拟环境，不改动用户凭据或数据：

```powershell
.\.venv\Scripts\python.exe start.py serve --out runs --port 8776
.\.venv\Scripts\python.exe start.py paper-figure --request examples/paper_figures/statistics-request.json --out runs/figures
.\.venv\Scripts\python.exe start.py paper-figure --request examples/paper_figures/method-request.json --out runs/figures
.\.venv\Scripts\python.exe start.py ask --question "根据规格生成论文统计图" --plot-spec examples/paper_figures/statistics-request.json --provider offline --no-network --embedding lexical --intent-provider offline
.\.venv\Scripts\python.exe scripts/demo_paper_figures.py
.\.venv\Scripts\python.exe scripts/benchmark_paper_figures.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_paper_figure*.py" -v
```

`examples/paper_figures/statistics-test-fixture.csv`、`df-test-fixture.csv` 是接口测试数据，图和图注显著标记 TEST FIXTURE。demo_paper_figures.py` 另外实际执行已审核的一维 Adam 配方，独立重放后才绘制轨迹；它不是 MNIST/CIFAR 实验，也不是 DF-Former 实验。真正 DF 数据验收仍需用户长表和预定实例清单。

网页：新建会话 → 打开“绘图与科研工具” → “论文统计图与方法图” → 选择 CSV/JSON 或方法 Markdown → 明确横轴、指标、算法、单位和聚合 → 生成并核验 → 聊天气泡下载 PDF/SVG/预览，证据栏查看数据表、输入哈希、数值及图注检查。多面板/DF/模板可粘贴样例 JSON（删除 data_path，使用本会话上传文件）。参考 PNG/JPEG 可一起上传。附件默认仅在本地处理。恢复时填报告中的任务目录；局部修改示例 `{"panel_id":"line","legend":"below"}`。重新生成数据定义须新建请求，不能伪装成样式修改。

API：`POST /api/figures/jobs {spec,chat_id,upload_ids}` 返回 202；沿用 `GET /api/jobs/{id}`。取消 `POST /api/figures/cancel {job_id}`；恢复 `POST /api/figures/jobs {chat_id,resume,patch}`。旧 `/api/figures/plot` 遇新规格也进入队列，旧规格仍按旧响应返回。/api/jobs` 支持 `plot_request`。标准 MCP 服务器新增 `render_paper_figure(request)`，输入范围限本服务器输出和公开样例。

## 请求与定义

最小统计规格如下。路径由 CLI 相对请求 JSON 所在目录解析；网页必须选已上传附件、当前输出或公开样例。

```json
{
  "kind": "statistical", "data_path": "observations.csv",
  "units": {"step": "step", "error": "dimensionless"},
  "panels": [{"id":"error", "kind":"line", "x":"step", "y":"error", "series":"algorithm", "aggregate":"mean",
    "number_type":"float", "tolerance":{"atol":1e-9,"rtol":1e-9},
    "error":{"type":"sem","ddof":1,"repeat_key":"seed","basis":"seeds"}}],
  "style":{"font_family":"Times New Roman","font_size":8,"legend":"below"},
  "template":{"id":"ieee-transactions","width":"column","required":true}
}
```

六种面板为 line、grouped_bar、scatter、box、heatmap、band；多面板由 panels 数组构成。柱、箱、热力图不填补缺算法/类别。误差 std/sem/ci95 明确 ddof=1 和重复单位，ci95 **只是正态近似 mean ± 1.96 SEM，不是 t 区间**。单次不生成种子误差。箱线保留全部样本，独立检查四分位数、中位数、须和离群值。整数精确比较；浮点必须声明容差。未知图元、空采集、裁掉数据、单位/尺度错误不会通过。热力图保留向量 mesh 并检查色标尺度。

DF 默认列：`instance_id,assembly_regime,size_group,algorithm,seed,makespan`，可通过 statistics 的列映射调整。四个基线固定为 HCCE、HHMA-fixed、EDMBO、PBIGA-fixed，各 10 次；DF-Former 1 次。顺序固定为“逐实例逐算法取均值 → 四个均值取最小 → 与 DF 单次比较 → 按轻重装配和规模汇总”。最好值另存 `df-best.csv`，不能与均值图注混用。每组记录计划数、观测数、完整可比数和缺失重复；分母只计完整实例。statistics.planned_instances` 必须明确预定实例及分组，不能从已完成数据猜测预定总数。原始 makespan 是整数时用 Fraction 精确聚合；实际胜平负不依赖像素或归一化相似度。

方法图离线输入可用声明：`[encoder] Encoder | group=Model | ports=in,out`，以及 `encoder.out -> decoder.in : features`。每个节点/边带原文块和精确引用。无这种结构时可提供同样带引用的 graph；或显式选择 provider=local/deepseek 做分块提取。远程需要 `allow_remote:true` 且网页私有附件仍强制本地。未证实的方向返回 needs_structure_review。完整文本最多 100000 字符，过长返回 needs_split，不截取前缀后假称完整。局部方法修改通过 method_patch 的 node_id/display_label，边仍须有原文依据。

特殊编排支持受限 Python `custom_program: "emit('panel','algorithm')"`；只允许引用已登记数据的 emit 调用，不能运行任意宿主 Python。当前不提供不受限的自定义图元；不支持的图型会明确报错。

## 样式、审查与复现

样式集中在 style：实测栏宽、字号、线宽、稳定算法颜色/标记、图例、wspace/hspace。Times New Roman 必须真实存在；中文使用可用的 SimSun，并检查缺字。参考图只提取配色、长宽比和粗略列布局，显式样式优先；不读像素反推实验值。复杂布局需要人工或 VLM 审阅，不能把启发式布局估计当成精确论文模仿。

`review:{"mode":"vision","max_repairs":1}` 复用本地视觉接口，配置 `LOCAL_VISION_BASE_URL`、`LOCAL_VISION_MODEL_NAME`（服务实际提供的 ID），可选 `LOCAL_VISION_API_KEY`。仅允许 loopback。超时、缺字段、JSON 失败和 critical 残留保留为失败/待审；不会变成空问题列表通过。文本/视觉凭据不改变禁生图策略。默认几何检查不假称已经过视觉大模型审查。

每个候选目录保存 frozen input、请求、overview、plot_data、规格、原始调用/Artist 日志、图注、核验、render.py、同一绘图对象的 PDF/PNG/SVG；方法图另有 draw.io。成功后写 published.json 并提供 `figure-source.zip`。失败候选保留诊断，但不作为最终下载版本；旧 enhanced 图不会被扫描提升。重跑脚本从自身目录定位输入，核验 SHA 后重画；实验包仍在时独立重验其字节身份。

模板实际编译使用项目现有 Tectonic/字体/Poppler 配置；可选 `REPROPROOF_TECTONIC`。实际模板不可用仍交付独立图；required=true 则为 layout_pending。论文 PDF 字体沿用模板，图中文字遵循绘图字体配置。页面检查涵盖真实编译宽度、字体嵌入、引用与日志，并提供实际页面 PNG；它不是完整期刊投稿审查。

执行器是清除凭据的受限工作子进程，**不是 OS 安全沙箱**；任意生成程序不能进入执行器。每任务/候选目录独立；只取消本任务持有的子进程。缓存绑定输入、规格、绘图/指标代码、字体和模板版本；所有已发布文件重新验哈希。模型审图和模板编译各有有界超时，取消不承诺抢占正在进行的网络响应。

上游版本、许可和对应防护见 `PAPER_FIGURES_UPSTREAM.json`。上游仓库保留在资源包，未整库导入运行，也未修改其文件。DEEPCHART 未执行；如需执行先在资源包目录运行 `python restore_duplicate_data.py`。DDS 未用作正确性门禁，也没有沿用无输入指纹的评分缓存。
