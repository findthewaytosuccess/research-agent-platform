# 科研架构图与场景图

正式 Agent 新增 `figure_design` 路由：识别绘图请求 → 选择用户PPT模板或结构化图形计划 → 标准MCP调用 → Python/Office渲染 → 文件与回执。数值曲线继续使用已有绘图工具，不把结构示意图冒充实验数据。

## 在网页使用

启动 `python start.py serve`，打开终端打印的网址。“绘图与科研工具”有网络模板和卫星场景入口，也可直接在聊天中输入：

- `请直接使用PPT绘图模板第23页，生成残差网络结构图，把relu改为ReLU。保留可编辑PPT。`
- `请用绘图模板中的Transformer页面生成可编辑结构图。`
- `请画卫星通信场景示意图，输出PPT、Visio和Python预览。`
- `请自定义绘制英文网络结构图：Input、Conv、Pool、Classifier，输出PPT，不推定通道数。`

模板复制本身不调用模型；意图识别是否调用模型取决于研究设置。离线模式可运行登记示例及模板。自定义模式可调用 DeepSeek/本地模型生成受约束JSON，校验后才执行绘图。

## 用户提供的PPT直接复用

已登记 `深度学习模型绘图模板 .pptx` 的53页，保存在 `templates/diagrams/user-deep-learning`。每次核对原件SHA256。保留原生组、文字、连接线、原图及来源链接，复制选定页到新文件，不覆盖原模板。

原模板部分对象放在画布外。导出副本会整体等比适配画布，并对短注释框做文字适配；变换和替换记录写入回执。原件不变。原有参考图片仍是图片，不声称其中每个像素都变成了可编辑图形。

按页码可访问全部53页。常见模型名提供确定性页面选择；精确选页推荐直接给页码。当前标签替换匹配完整文字字段，不任意重写整套复杂网络拓扑。原模板中的示例通道数等参数属于模板示例，不是用户实验的测量值。

## 自定义示意图

同一份 `figure-spec.json` 描述节点及边；绘图器决定坐标、配色、换行和字号。

| 图类 | 当前范围 | 输出 |
|---|---|---|
| 神经网络 | 2–8个前向拓扑阶段；输入、卷积、注意力、归一化、激活、池化、全连接、输出、相加及跳跃连接 | PNG/SVG/PDF；原生PPTX；可选VSDX |
| 卫星场景 | 1–3颗卫星，1–4个地面实体；卫星、地面站、终端、地面网络及链路 | PNG/SVG/PDF；原生PPTX/VSDX |

这是二维科研示意图，不是3D建模、轨道动力学或链路性能仿真。更大的网络应拆图，循环网络需要专用布局或已有PPT模板。PPT/Visio里的图形与文字可编辑；新图中的多段连接线可手动编辑，不保证拖动复杂图标后全部线段自动重布线。

`figure-source.zip` 包含结构描述、SVG和可复演Python入口。在项目环境中可用：

```powershell
python -m reproproof.scientific_diagrams --spec "图稿目录/figure-spec.json" --out "新输出目录" --formats python
```

没有执行模型生成的任意Python代码。固定绘图器运行Python/Matplotlib，模型只提供经过检查的结构化数据；文件路径、脚本、外部资源字段不允许混入图形描述。

## MCP接入

服务器：`python -m reproproof.mcp_figure_server --out runs/figures`，使用标准stdio。可调用：

- `list_drawing_templates`：模板页目录与原生对象统计。
- `use_drawing_template`：复制指定页，可传入完整字段的old/new替换。
- `scientific_figure_example`：获取明确标注假设的示例结构。
- `render_scientific_figure`：结构化计划渲染及Office输出。
- `figure_runtime_probe`：非敏感运行时状态。

项目连接配置示例见根目录 `mcp.figures.example.json`。可合并其中服务器配置到已有MCP配置；不要直接覆盖自己的其他服务器。正式绘图路由使用任务专属连接配置，输出范围限制在任务目录，不向子服务传递模型密钥。

Windows MCP进程中预先在主线程加载数值库，并在工具内显式初始化COM，避免此次实跑发现的延迟DLL加载和嵌套渲染进程卡住。保留MCP客户端超时，不取消进程树约束。Office仅创建本任务文档；模板只读打开，不执行宏。

## 验收与限制

运行 `python scripts/demo_scientific_figures.py` 实跑模板页和卫星场景；`--provider deepseek` 可对场景计划做真实模型联调。`tests/test_scientific_diagrams.py` 覆盖数据边界、真实Python渲染、工具失败与HTTP下载。

保存 `figure-plan.json`、`figure-trace.json`、`mcp-results.json`、`figure-result.json` 和源结构；实际协议版本、模型调用和Office版本来自返回数据。Office缺失或导出失败会报告blocked/partial，并保留已有Python输出。

布局检查覆盖画布范围和过小文字，仍需视觉查看线条交叉、复杂标签及科学语义。本机验收报告见根目录 `SCIENTIFIC_FIGURES_ACCEPTANCE.md`。

原生接口依据：[Microsoft Visio DrawOval](https://learn.microsoft.com/en-us/office/vba/api/visio.page.drawoval)、[Visio 导出说明](https://support.microsoft.com/en-us/visio/export-visio-shapes-or-drawings-to-another-file-format)。本实现实际通过本机Office COM生成原生对象；未使用截图代替整张可编辑图。
