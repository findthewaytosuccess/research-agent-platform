# 从论文到可核验实验

## 工作流

自然语言入口识别 `literature_organize` 和 `paper_reproduction`。论文复现使用独立的 LangGraph 状态图：明确论文 → 获取并冻结全文 → 提取条件/生成方案 → 环境预检 → 基线、目标方法、消融 → 独立重放 → 报告。每一步保存阶段轨迹，检查点写入 SQLite。

规划会先生成 `plan.html`（可打印）、`plan.md`、`plan.json`、来源快照和逐字段引用。PDF保留物理页和页内提取行号。模型使用稳定 `citation_id` 选择已经展示的摘录，程序回填精确原文；旧逐字引用格式继续严格校验。最多一次反馈修正，失败保留 `needs_evidence`，不会偷换成离线成功。

方案区分：原文明示的事实、审核配方的算法约束、本项目预注册的有限预算选择、未知条件。对没有配方的论文，仍生成完整方案及缺口；不会自动运行网页或README里的命令。

## 网页操作

1. 在“文献库”搜索、标记阅读状态、编辑标签和笔记，或导出当前文库。
2. 点击“复现这篇”，论文标识会加入本轮资料，问题可自由编辑。
3. 可勾选“仅制定复现方案”。方案就绪后打开“排版复现方案”查看目标、实验矩阵、参数来源、预算与验收标准。
4. 点击“执行此方案”后，程序核对冻结方案、排版文件与来源哈希，再继续执行；不重新生成方案或偷改参数。
5. 证据中查看原始轨迹、环境、日志、核验、回执和曲线。完成后再次继续会读取既有结果，不重复执行。

公开论文支持 arXiv URL/编号、DOI及 `library:<id>`；CLI还支持本地PDF/文本。DOI目前可能只有题录/摘要，不能假定已取到全文。私有本地论文只用local/offline，远程模型仅处理明确公开资料。未提供具体论文时列出缺口，不猜测复现对象。

## 命令

```powershell
cd D:\ResearchAgent\ReproProof-Local-Codex
.venv\Scripts\python.exe start.py reproduction-recipes
.venv\Scripts\python.exe start.py reproduce --paper arxiv:1904.09237 --provider offline --question "复现论文的一维周期凸优化反例"
.venv\Scripts\python.exe start.py ask --paper arxiv:1904.09237 --provider deepseek --plan-only --question "制定该论文凸优化反例的局部复现方案"
.venv\Scripts\python.exe start.py reproduce-continue "实际reproduction目录"
.venv\Scripts\python.exe start.py reproduction-replay "实际experiments/reproduction目录"
.venv\Scripts\python.exe start.py organize --documents "实际documents.json" --collection "我的研究主题"
.venv\Scripts\python.exe start.py library-list --collection "我的研究主题"
```

`reproduce` 默认可执行已就绪的审核配方；`--plan-only` 或自然问题里的“不要运行/do not execute”会停止在计划阶段。明确点击继续执行时，才覆盖此前“仅计划”的模式。执行转换另存 `execution-authorization.json`。

## 本轮可执行案例

论文：[On the Convergence of Adam and Beyond](https://arxiv.org/abs/1904.09237)，Reddi、Kale、Kumar，ICLR 2018（arXiv提交于2019）。当前配方只复核§3/附录A的周期一维凸反例及AMSGrad对照，**不是整篇论文、Figure 1或MNIST/CIFAR实证的完整复现**。

原文约束：定义域[-1,1]、周期梯度C/-1/-1、beta1=0、beta2=1/(1+C²)、初值1、alpha/sqrt(t)步长，按文中设定移除去偏步骤。审核实现固定C=3、alpha=0.5、3000步为本项目有限预算选择，参数来源逐项说明。

实验包括SGD基线、Adam、AMSGrad、去掉历史最大值的消融。worker按递推执行；核验端用周期EMA闭式和投影表达独立检查全部轨迹，再重算平均遗憾等指标。不是调用同一个生产函数再次输出相同值。4×3000共12000行原始轨迹，生成PNG/SVG曲线。

worker在最小环境的子进程运行，只执行本项目已审核代码；60秒超时、步数及输出大小预算明确，模型密钥不进入进程环境。子进程不是安全容器。本机没有Docker，当前没有实现任意外部仓库自动执行或任意算法代码生成；未来扩展必须有隔离环境、依赖锁、固定提交/数据、独立核验器。

## 状态与边界

- `plan_only`：已交付计划，没有实际执行，或条件不足。
- `partial_reproduction`：指定子实验执行并独立核验通过，其他论文实验仍未覆盖。
- `verification_failed`：执行后核验未支持或证据完整性异常。
- `blocked`：获取、运行或流程失败，原因与已产生证据保留。

`supported`限定于具体配方、输入及有限步数，不能推出无穷步数学证明，也不能说明Adam在所有任务失败。确定性实验不伪造随机种子重复或置信区间。方案缺口中模型说“未看到”只表示展示片段的限制，不等于原文不存在该条件。

新增配方应在 `reproduction_runner.list_recipes()` 声明论文身份、可定位原文、范围、参数来源、预算及验收条件，并实现受审核worker与独立验证。不得在主流程按学科关键词执行任意Python模块。旧实验适配器与format=1证据包保持不变。

## 开源参考

流程组织参考 [SakanaAI AI-Scientist-v3](https://github.com/SakanaAI/AI-Scientist-v3) 的分阶段实验与独立评估设计，以及 [LangGraph](https://docs.langchain.com/oss/python/langgraph/persistence) 的检查点机制；本轮未运行外部科研仓库的代码，也未复制其实现。本项目额外把“可展示的冻结方案”与实际执行绑定，并将源引文定位、模型提案、审核方法和独立核验分开存档。
