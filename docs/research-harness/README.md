# 可扩展科研工作台

从普通工作台进入「深度研究 → 研究能力」。导入可信本地插件目录或 SKILL.md，或登记 CSV。数据默认仅供本地模型使用；确认公开的样例可以选 DeepSeek。回到研究页选择「证据与实验工具协作」、实验数据、当前允许调用的 MCP 服务。填写自然语言目标，工具与技能可留在「自动发现」。查看每次调用的观察，展开实验步骤下载图、逐样本数据、Python 源文件和独立核验。可在动作边界暂停后追问继续，或把成功研究保存为技能。

```powershell
python start.py serve --port 8784 --out runs
python start.py research-capabilities --out runs
python start.py research-deep --mode harness --question "比较给定论文的评测条件，定位各自方法段并给出处"
```

研究能力页可以封装含 `analyze(arguments, rows)` 的本机分析脚本，运行样例并保存包。工作区数据在指定的 --out 下。重新导入编辑后的包会生成内容寻址版本，已运行的研究保留原实验记录。研究模型、代理与 MCP 连接使用原工作台配置。默认完整重排；仅当请求明确设置 `harness.adaptive_rerank=true` 时使用候选缩短策略。[插件 SDK 和数据契约](SDK.md)

### 真实计算复演

下例需要公开统计数据的本地目录，其中含 statsmodels 分发的 sunspots/sunspots.csv 和 nile/nile.csv。使用新目录。第一条命令冻结数据与任务、安装公开模板及独立作者的比较插件。第二条命令实际调用配置的 DeepSeek，并运行 8 道题和独立程序验算。每个研究包里保留原始观测、字段、失败原因和候选实际执行代码。

```powershell
python scripts/demo_extensible_harness.py --out runs/harness-replay --data C:/Users/28711/anaconda3/Lib/site-packages/statsmodels/datasets
python scripts/demo_extensible_harness.py --out runs/harness-replay
python start.py serve --out runs/harness-replay/workbench --port 8785
python -m unittest discover -s tests -p "test_research_harness.py" -v
```

### 阅读对照复演

对照使用本地基线 b5ddb7e 的原有研究入口。先将该提交独立解包到新目录，以 --baseline 指向含 start.py 的解包后目录。两组题目、初始资料、参数与预算由同一个冻结文件确定。官方 PDF 哈希、出处、题目和裁判标签分别存放，研究模型不读取裁判标签。

```powershell
python scripts/prepare_harness_sources.py --out runs/harness-public-papers
python scripts/evaluate_harness_evidence.py --mode freeze --papers runs/harness-public-papers --workspace runs/harness-qa
python scripts/evaluate_harness_evidence.py --mode V1 --baseline runs/harness04-acceptance/baseline --workspace runs/harness-qa
python scripts/evaluate_harness_evidence.py --mode Harness --workspace runs/harness-qa
python scripts/score_harness_evidence.py --results runs/harness-qa --papers runs/harness-public-papers
```

来源定位检查在预登记原文行上核实数值，统计完成状态。它适合此处的数值事实问题。开放式综述的语义质量、因果判断和研究新颖性另需评阅。实跑时的 PDF 版本、原状错误、后续新题和成本见本机交付目录 `output/research-harness-v1-20261119`。

最终四篇新论文可用 `python scripts/prepare_harness_sources.py --external --out runs/harness-external-papers` 准备。在新的评测目录执行 freeze 时追加 `--suite examples/harness/evidence-holdout.json`，并把 --papers 指向该目录，即可重建冻结题目及裁判文件。

### 支持范围

科研模型从目录选用已注册的能力。已有 Python 工具在可信本地子进程中运行；生成的计算表达式只允许历史值和限定数值运算，在独立目录留存可复演的 Python 脚本。逐期预测使用过去数据，Runtime 从原始表和预测结果用 Decimal 重算 MAE 与 RMSE。MCP 接入复用原官方 Python SDK，本轮实际验收本机 stdio 自动工具的发现和调用。为测量数组提供来源时，调用方从成功的表格读取回执按列绑定数值。Python 包、数据、技能、来源类型及候选方法发生变化时均需重新验证科研结果。
