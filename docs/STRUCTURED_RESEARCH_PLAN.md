# 从文献证据继续实验

## 一期：让已有研究结果可继续使用

合并基线为 `34fa18c`。优先改 `research.study`，因为它同时影响下一次选什么实验、父流程如何核验结论。用固定模型响应和三个不同统计口径的材料做同题对照，基线中的子流程有三张证据卡、两个保留假设，父状态的证据卡、保留假设和父审核器收到的引句均为零。

| 位置 | 本期工作 | 验收方法 |
|---|---|---|
| Harness 的 `research.study` | 原有答案、会话 ID 和假设数量继续返回。观察增加子会话、子 Revision、条件版本、缺口、稳定假设键和工件映射。 | 比对同一材料、同一脚本模型下两版父流程收到的原文、关系、假设和协议。 |
| 科研工件登记库 | 从子发布清单读取冻结的字节，在父登记库生成对应引用，重新定位原文区间；同时保留两个登记库的标识。 | 用父引用重新读字节，按起止偏移还原引句，沿依赖读取原始子发布清单。 |
| 后续研究与工作台 | 按页面中显示的保留顺序或带子版本的假设键选择。当前协议须绑定该假设；另选一个假设时可重新设计。 | 选择第二个假设，在协议、实际实验回执及下一轮的回读中检查同一个键。 |
| 结论审核与研究报告 | 引句、条件差异、待补证据、样本内检索差值和指标工件分别保留；工作台可以打开源子研究。 | 核对报告的引文锚点、实际指标、数据集和判读范围；从受理检查点恢复后仍能引用相同证据。 |

实验协议沿用现有 `retrieval_ablation.v1`。冻结输入后，分别运行原查询 BM25、扩展查询的 RRF、相同候选集合上的重排。比较 V2 与 V1 的逐题 nDCG@10 和宏平均差值，并一起记录失败查询。受控样例检验接线与数值；真实模型样例检验文献阅读、执行和回读行为。四个查询的结果只用于检查这条链。

### 本地复演

项目根目录运行 `python -m unittest discover -s tests -p test_study_handoff.py -v`。三个合成来源、真实登记库、嵌套研究、Runtime 评分和恢复都在临时工作区中执行，测试控制模型的决定。

真实模型演示使用下面的命令，其中材料 ID 取自所选工作区的文库，收据路径须为新文件。DeepSeek 使用已经登记为公开的文献与通过 `scripts/prepare_research_analyst_data.py --kind scifact` 准备的公开数据。本地模型可使用 `--provider local`。不指定 `--select` 时，演示使用子研究实际选定的协议；也可以显式给出保留假设 ID。

```powershell
python scripts/demo_study_handoff.py --root <文库工作区> --material library:<ID1> --material library:<ID2> --material library:<ID3> --dataset <冻结数据目录> --provider deepseek --queries 4 --out <新收据.json>
```

在工作台中打开父研究，在“候选方向”选择假设并提交继续研究指令。检索 pilot 就绪时可输入“继续验证第二个假设”。“查看生成这些证据与假设的文献研究”指向原子版本。后续可让 Agent 用 `study.read` 读 `feedback`，根据登记指标解释已测范围。历史研究缺少交接清单时，仍按原版本展示已有结果。

## 二期：独立评价文献交付

按“研究问题、对照条件、支持引文、仍缺证据”组织报告，比较表逐项核对数据版本、划分、指标分母和计算预算。这与 Ai2 Scholar QA 按问题组织有出处的综合答案相符。OpenScholar 的检索与自反馈适合用来比较缺口触发的补查，先固定语料与模型。验收使用 ScholarQA 的四个维度：答案覆盖、内容相关、引文召回和引文精度；引文定位成功只说明引句存在，不能替代对论断支持程度的判断。[Ai2 Scholar QA](https://aclanthology.org/2025.acl-demo.49/) · [OpenScholar 官方仓库](https://github.com/AkariAsai/OpenScholar) · [ScholarQA 评价定义](https://github.com/allenai/ai2-scholarqa-eval/blob/main/rubric_building/README.md)

先冻结约 20 个检索／全文问题和 10 个综合问题，记录官方任务版本、输入、分组和评分器。用开发题确定预算与提示，验收题只在方案冻结后运行。优先选择 AstaBench 中适合所配工具的文献子集。现有 LitQA2、ScholarQABench 和 SciFact 流程可以复用输入与费用记录，但各自的版本、工具条件和指标需要单列。错误分别归入检索、读文、综合和引文支持。同期保留八组会话回归。[AstaBench 任务与工具](https://github.com/allenai/asta-bench)

## 三期：用条件变化检验后续科研决策

在共同接通的一期代码上冻结至少 12 个项目轨迹，各含初始研究、改变、补证和后续依赖动作。安排主指标改变、测试标签修订、训练数据或划分改变、相反论文四类，并包含只改版式及仍有独立支持的对照。以真实逐样本预测重算 MAE/RMSE；若预测所用特征、训练或样本已经改变则重新生成预测。对来源变化检验对象、预算、指标定义与替代证据。后续回合继续检查旧判断是否再现。

先比较现行策略、目标来源重读、依赖失效后重算，再与明确标注的 StateGraph、MemoRepair、选择性回滚的适配版本比较。固定模型、输入、工具、总预算和重复次数，以项目为统计单位，报告配对结果、不确定性、受影响结论识别的精确率／召回率、实际数值一致率、保留率、错误复发、费用和耗时。图和版本本身已有先例，只有额外收益可重复时才提出研究贡献。[StateGraph](https://arxiv.org/abs/2611.02912) · [MemoRepair](https://arxiv.org/abs/2605.07242) · [选择性重放](https://arxiv.org/abs/2608.10502) · [SciValidityBench](https://arxiv.org/abs/2610.34767)

POPPER 对可测含义和竞争解释的处理可用作实验设计参照。现有配对 pilot 给出样本内方向；序贯检验、显著性及跨数据集结论需要各自的预注册设计和数据。ScienceAgentBench 待安全的 Python 项目执行接口就绪后再用官方 verified split 和对应工件接入。[POPPER](https://proceedings.mlr.press/v267/huang25n.html) · [ScienceAgentBench verified 说明](https://github.com/OSU-NLP-Group/ScienceAgentBench)
