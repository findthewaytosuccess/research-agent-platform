# 深度研究与检索实验

在工作台侧栏选择「深度研究」。输入问题、算力或评价约束，选择资料范围。可以只用一个问题启动公开检索，也可以从文库选择已有论文。文库题录、摘要、可读正文分别显示。使用本地文件时选 local，使用已获准的公开资料时可以选 DeepSeek。程序读取项目原有模型配置。

```powershell
python start.py research-deep --question "调研工业时序异常检测的阈值与评价协议，提出可证伪方向"
python start.py research-deep --model-profile deepseek --corpus collection:analyst-demo --question "比较模型推理预算与检索口径，并设计实验"
python start.py research-followup --session <会话ID> --instruction "只用单张3090，优先控制阈值" --material library:<新增论文ID> --budget '{"model_calls":16}'
python start.py research-result --session <会话ID> --export review.zip
```

各命令可用 `--out <研究库根目录>`，默认 runs。research-followup 的 --select 接受上一版保留的假设 ID；选择运行实验时显式使用 --mode research_and_pilot。export 指向新文件。网页支持上述操作，来源链接可展开到原文、字符范围和事实类型。

## 研究如何推进

模型先生成子问题、英文检索式和阅读重点。provided 在冻结的文库里检索，online 查询现有学术源，hybrid 同时使用两者。在给定语料内可检查参考文献中的题名/标识，从引用双方查找邻近研究；公开检索可在预算允许时使用 OpenAlex 核实引文边。远端返回 429 或缺少标识会记入行动记录。模型看到的问题、正文片段和约束用于研究；重排模型只取得评价查询和候选片段。

阅读会从整篇提取文本中选择分布于不同位置的片段。每条事实引用阅读时实际展示的一处片段，登记库重新按字符范围定位，保留来源版本和字节 SHA。表格、多栏和公式可能受提取质量影响。缺字段在卡片 unknown 中列出。模型标注的 source_explicit 或 analyst_inference 是待读者复核的来源解释。

协调器根据缺项选择补读或追踪新资料，再比较双方数据与划分、指标分母、基线和资源。模型生成候选，对最近邻工作重复、竞争解释和判别实验提出批评。选定方向形成协议。已支持的固定检索试验可以自动绑定，额外训练、仿真、用户数据欠缺等条件在协议中列出。模型调用、输出预算和失败消耗均留在 usage；JSON 截断/格式错误有一次受限修复。预算按每次明确提交的研究/追问设定。

每个会话在 deep-research/<ID>/ 下保留各版本。request.json、session.json / research_summary.json、papers.json、comparison.json、findings.json、hypotheses.json、experiment_protocol.json、research_report.md 对应八类核心产物。evidence.md 和 CSV 用于原文、版本与实验条件复核。展示、导出和 Markdown 使用同一状态；有真实试验时，首页显示实测判读，试验前的文献判断仍可查看。

## 数据准备与实跑

示例中 corpus 是研究论文的文库范围，pilot_dataset 是检索试验的 corpus/queries/qrels。两种输入用途不同。教学小数据位于 examples/analyst，仅供受控测试。真实公开试验使用 BEIR SciFact 的 5,183 篇完整候选语料，按字符串排序的正标签查询 ID、seed 42 抽 20 题。准备脚本固定 BEIR 在 Hugging Face 的两个提交和文件哈希，Parquet 读取只在准备阶段需要 pyarrow。已有 Anaconda 等环境可独立运行准备步骤。

```powershell
python scripts/prepare_research_analyst_data.py --kind scifact --out runs/benchmarks/scifact
python scripts/prepare_research_analyst_data.py --kind papers --library-root runs --out runs/public-analyst-papers
python scripts/demo_research_analyst.py --model-profile deepseek --library-root runs --materials runs/public-analyst-papers/materials.json --dataset runs/benchmarks/scifact --out runs/analyst-demo-new
```

使用新目录。公开 SciFact 固定样本可通过远端模型；其他自有检索数据走本地模型。材料准备工具核验官方落地页题名、PDF 首页题名和快照哈希，正式研究使用已有文库版本。原生 PDF/HTML/文本提取复用项目模块。

V0 在固定片段上计算 BM25，使用同文档最高片段分，得分并列时按文档 ID。V1 在原查询和最多两个扩展的各自前 50 个唯一文档上做 RRF。V2 从同一批候选中由模型提升最多十个文档，其余维持原顺序。截断长度为题名 140、片段 260 字符。评价器单独打开 qrels，按查询宏平均，失败方法在该题计零。Runtime 的 retrieval_ablation.v1 从冻结语料、查询和模型输出重新计算 BM25/RRF，核对候选集合、生成指标并接受正式工件。查询扩展与重排发生在有预算的研究协调层，Runtime 科研 worker 保持离线。

pilot/ 下保留协议、实际扩展、候选顺序、每题三组指标、配对差值、调用开销、指标表和确定性图。指标只针对已标注相关性；候选池大小消融、训练新模型、跨库复现等额外设想仍作为未执行的方案。

## 如何比较研究质量

B0 使用冻结的本地旧版 run_agent 和已缓存的 FastEmbed 混合检索。B1 使用同模型、温度 0、同一批冻结的文库版本，无外部检索。原始问答和假设设计扩展分开运行。先确定问题、资料身份、预算、样本次序和评阅规则，再运行模型。`scripts/freeze_research_analyst_eval.py` 接受逐题 library 引用列表，生成选题、单独的裁判材料与归档 B0。所有论文材料必须独立获取，人工答案、gold 段落和 qrels 不得加入研究上下文。

```powershell
python scripts/evaluate_research_analyst.py --manifest runs/my-eval/eval-manifest.json --baseline B0 --candidate B1 --out runs/my-eval-results
python scripts/research_review_packet.py --results runs/my-eval-results --out runs/my-review-packet
python -m unittest discover -s tests -p 'test_research_analyst*.py' -v
```

原题 12 道 LitQA2、12 道跨物理/光子学/HCI 的 ScholarQABench，另有固定 6 条追问。输出保留逐题失败和弃答、两组调用/用时、配对 CSV 和随机匿名答卷。LitQA2 按原选项匹配；ScholarQABench 的专家参考答案不自动构成逐事实或可比性标签。事实覆盖、语义支持、宏 F1、追问正确率以及八项协议 rubric 需要独立评阅，空白不能按满分处理。

资料来源：[BEIR](https://github.com/beir-cellar/beir)、[SciFact](https://github.com/allenai/scifact)、[LitQA2 公开分发](https://huggingface.co/datasets/futurehouse/lab-bench)、[ScholarQABench](https://github.com/AkariAsai/ScholarQABench)。
