# 科研工具与绘图接入

本项目使用经审核的有限工具接口。安装一个包、列出一个GitHub链接，与把整套科研软件接成智能体可调用能力是不同的状态；工具目录会分别记录安装情况和接入情况。

## 当前工具

| 工具 | 接入用途 | 当前边界 |
|---|---|---|
| Matplotlib | 折线图、散点图、柱状图、误差棒；PNG/SVG/PDF导出；论文复现实验曲线 | 只接受声明式数值数据，不运行模型生成的绘图脚本 |
| NumPy | 数值数组及嵌入/绘图库依赖 | 不把任意Python表达式暴露为工具 |
| LangGraph | 研究、复现与检查点工作流 | 编排不能替代科学核验 |
| FastEmbed | 本地神经向量 | 检索分数不是证据正确率 |
| pypdf | PDF论文文本及页映射 | 扫描件仍需OCR，提取不保证公式无误 |
| 官方MCP SDK | 标准协议连接、工具发现与受控调用 | 自有服务器需配置地址、认证与允许列表 |
| Visio | 真正的原生COM调用，创建可编辑VSDX及PNG/SVG | Windows安装与许可需要可用；独立隐藏实例，不操纵用户已打开文档 |
| SciPy、pandas | 当前未作为科研工具接入 | 不因其他运行环境中存在包就宣称本产品支持 |

`reproproof.figures.tool_inventory()` 返回当前解释器中安装的版本、上游链接和已接入操作。依赖包来自正常Python包分发；本轮没有批量克隆或执行GitHub上的第三方科研仓库。

## 科学数据图

```python
from pathlib import Path
from reproproof.figures import create_plot

result = create_plot({
    "kind": "bar",
    "title": "Average regret in a finite counterexample",
    "x_label": "Method",
    "y_label": "Average regret",
    "x_tick_labels": ["SGD", "Adam", "AMSGrad", "No-max ablation"],
    "series": [{"label": "Verified finite run",
                "x": [1, 2, 3, 4],
                "y": [0.032234614131047126, 0.6748197239321185,
                      0.027354936092875128, 0.6748197239321185]}],
    "source_note": "Values supplied from the local reproduction verification"
}, Path("runs/figures"))
```

也可指定 `csv_path`、`x_column`、`y_column`，读取用户明确选择的CSV。不能同时传CSV和series。输入必须有限、完整且不是布尔值；最多12个系列、合计10000个数据点。误差棒仅使用输入中的 `y_error`，不会自动伪造误差、置信区间或重复实验。

返回 `artifacts.png/svg/pdf/spec/manifest`。`figure.json` 保存实际数据、来源说明、原CSV哈希（若有）、引擎版本与字段；`figure-manifest.json` 记录文件哈希。绘图本身不独立验证原始数据，科学状态明确为 `not_independently_verified`，上层应先完成证据核验。

## SVG与Visio流程图

```python
from reproproof.figures import create_diagram

spec = {
    "title": "Research workflow",
    "nodes": [{"id": "idea", "label": "Idea library"},
              {"id": "evidence", "label": "Evidence review"},
              {"id": "draft", "label": "Manuscript draft"}],
    "edges": [{"source": "idea", "target": "evidence"},
              {"source": "evidence", "target": "draft"}]
}
editable = create_diagram(spec, Path("runs/figures"), engine="visio")
portable = create_diagram(spec, Path("runs/figures"), engine="svg")
```

最多16个节点、40条边，图中文字经过验证/转义，边只能连接已声明节点。固定蛇形布局适合常见研究流程，长标签增高节点且不截掉文字；复杂任意图的交叉边不承诺自动最优布局。SVG是代码原生矢量图，Visio路径则实际调用应用生成可编辑形状与粘连连接线。

Visio worker只打开自己创建的新空白文档，不打开第三方带宏文件，不运行宏或插件。正常结束关闭自己的文档和应用。超时最多60秒；只有确认是本次新建、PID与创建时间/映像均一致的Visio进程时才清理，不会按进程名杀掉用户现有Visio。Microsoft说明 `Application.ProcessID` 是Visio内部实例标识，**并非Windows PID**，程序不会把它用于进程终止。

Visio缺失、许可/导出失败或超时会返回 `blocked`，不会以SVG替代后冒充原生Visio成功。每次输出到唯一新目录，保留输入spec、原生结果、标准输出/错误和哈希记录。

## 本轮实跑

7项绘图单测使用真实Matplotlib与SVG及明确的原生失败替身，覆盖数值检查、明确CSV列、导出文件、长文字、注入转义和不覆盖旧产物；没有用模拟图冒充Visio。额外执行了原生Visio v16.0烟测，创建8节点7边中英文流程图并导出VSDX/SVG/PNG，图像已视觉检查，无缺字或箭头错误。

实跑入口：`runs/visio-smoke-84d04fa744424fb5b4c966171ff12333/summary.json`（中文流程图和实际数值图）；较早的英文流程图在 `runs/visio-smoke-69f87e5c2d124c93836299b8335f638c/summary.json`。它们是接入演示，并不声明图中的研究流程已经完成新科学发现。

官方参考：[Matplotlib](https://matplotlib.org/stable/gallery/)、[Visio InvisibleApp](https://learn.microsoft.com/en-us/office/vba/api/visio.invisibleapp)、[Visio导出](https://learn.microsoft.com/en-us/office/vba/api/visio.page.export)、[Visio实例标识](https://learn.microsoft.com/en-us/office/vba/api/visio.application.processid)。

最终稳定代码的原生Visio实跑：`runs/visio-final-smoke-860c40a199a14d2ab040e720949f5a74/summary.json`。已检查VSDX包含可编辑page1.xml且没有VBA项目，最终PNG也已视觉检查。

为Word正文插图优化：节点16pt、中文约8字和英文约18字符换行（超宽词额外分行），行距0.30英寸；6节点使用3列布局，缩到6.5英寸宽时估算节点字号约12.6pt。连接文字11pt，SVG节点字体约22.2px。新版真实Visio与结构/视觉检查：`runs/visio-print-smoke-bc4bb5ed1dbe45f5bb7c63dc52aec7a7/summary.json`。图形专项测试现为8项。旧图稿未修改。
