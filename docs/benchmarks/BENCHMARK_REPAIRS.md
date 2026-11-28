# 公开基准驱动的证据检索与记忆改进

本轮从用户提供的 100 题冻结报告出发，在含项目记忆的 `00c38a1` 上重新定位问题。一个受控的文献题在修复前连续 6 次选择工具目录，没有发出论文搜索。另一个请求允许联网、没有附件，图经过 `evidence_review` 后尝试检索的次数为零。两条路径有不同的修复点。

## 正常入口

- 在首页打开联网检索，明确要求“查找有关……的论文并给出原文依据”。聊天会进入后台研究。同一请求限定使用附件、又没有选资料时，系统会指出缺少输入。
- 带有明确备选项的文献问题可以走聊天、独立研究或默认 Agent。研究页显示报告交付和目标状态，聊天中的最终选项、引用和冻结版本使用同一份决策。选项可以包含用户给定的弃答项。
- 在有历史的对话中询问“根据之前的对话，当时的值是什么，后来改成了什么”。系统可回读原始消息，答案中的原文链接可以打开对应聊天位置。更改项目约定和回查以前的实验版本继续使用已有项目记忆。

## 失败、修复与验收

| 问题 | 产品行为 | 验收及边界 |
| --- | --- | --- |
| P01、P02，目录与论文混淆、循环停滞 | `discover_tools` 返回能力元数据，`research.search` 查询文献。旧 `search_catalog` 仍可用。可读文本、读出事实、全文升级和新能力都有各自的进展判据。断点保存已发现工具、已尝试动作、连续无进展次数。 | 对目录循环注入故障，保留真实插件发现与恢复。限定资料时不会因此获准联网。 |
| P03、P06，选项输出与完成状态 | 选项题校验选项、立场、工件编号和逐字出处。研究回执提供 `workflow_status`、`goal_status`、`decision` 和 `evidence_funnel`。 | 缺来源时可交付报告、明确弃答。错误数值、未知引用、冲突终答和非法选项有独立测试。开放式科研结论继续走现有证据与协议校验。 |
| P04、P05、R04，空材料路由及文献获取 | 默认图允许无材料的联网证据问答发现论文。收到可读材料后先判断是否足以回答；证据不足时，根据缺口和上次候选修订查询。近似题名只能成为获取线索。Harness 可升级正文、补读尚未检查的结果段落，并区分检索返回、可读论文与已核验摘录。 | HTTP 测试覆盖真实调度、选定来源范围和冻结答复。开放检索、给定论文和无证据弃答分别验收。受限全文、仅有题录、图中数值仍可能造成弃答。 |
| M01、M03、M04，支持会话与完整原文 | 对授权原消息做词频和逆文档频率排序。结合说话人、会话覆盖与时间选择候选，按句子边界提取原文。未答全时，可补读其余相关消息和同一会话相邻原话，保留日期、字符位置与消息 ID。 | 冷导入剥离答案标记，产品只看日期、角色和消息内容。偏好类问题单独保留类型，词项变化大或偏好没有原话时仍可能漏召回。 |
| M02、M05、E01、E02，时效与评分 | 显式时点限制召回和近期历史；已撤销依赖沿用项目记忆的失效校验。历史回答有单一立场和可核对引用。单独记录上游 rubric 与严格终答 rubric 的判断和分歧。 | 测试覆盖初始事实、后续事实、跨范围读取、补读和矛盾终答。冷导入和给定支持会话的 oracle 不能合并为在线记忆成绩。 |
| R01、R02、R03、V01，候选与重排 | 保留已有 BM25/RRF 前 50。标题检索只补充至 100 个候选。重排器读取与问题相关的原文段落，首次输出候选集合外的 ID 时，可按给定位置再校验一次。旧协议可独立重放。 | 标题候选直接提到前面曾使留出集变差。保留失败记录、逐题下降、候选召回、同查询重排的配对区间；未将该试验设成默认策略。 |
| S01、S02、S03，失败与用量 | 评测逐调用预留、结算、记录模型标识和失败，缺失 usage 用保守上界。错误回执的显式重试保留旧版本。论文服务响应和候选筛选写入运行目录。 | 模型输出错误、学术站点限流和全文不可达会减少有效覆盖。跨提供方账单及金额另需实际账单。 |
| V02、V03、O01、O02，外推与复现 | 保存盲测清单和各阶段预测，源代码检查点、求解、独立评分分开。评测工具用 PyArrow 读公开发行文件，产品启动依赖不变。 | AstaBench、ScienceAgentBench、PaperBench 的官方全链路，以及其他提供方、不同人群的线上试用，尚待单独验收。 |

对应的主要代码为[聊天路由和原文补读](../../reproproof/conversation.py)、[默认研究图](../../reproproof/agent.py)、[工具与观察循环](../../reproproof/harness/loop.py)、[文献证据操作选择](../../reproproof/harness/literature.py)、[最终决策与评分](../../reproproof/literature_answer.py)、[原消息检索](../../reproproof/memory_retrieval.py)、[历史回答核对](../../reproproof/history_answer.py)和[候选召回及重排](../../reproproof/analyst/retrieval.py)。

## 开源实现与研究依据

- FutureHouse 的 PaperQA 显式执行文献搜索、证据收集和带引文作答。本项目据此把论文操作与能力目录区分，并用已有注册表上真实的引文回执验收。SWE-agent 的 NeurIPS 2024 研究为动作接口和明确反馈提供了设计参照。[PaperQA](https://github.com/Future-House/paper-qa) · [SWE-agent 论文](https://proceedings.nips.cc/paper_files/paper/2024/hash/5a7c947568c1b1328ccc5230172e1e7c-Abstract-Conference.html)
- LongMemEval 的 ICLR 2025 论文研究了会话拆分、时间线索与读取。TACL 的《Lost in the Middle》报告了长上下文中证据位置的影响。本项目在检索后按需补读精确原文，并单独测量检索命中和端到端答案。[LongMemEval 论文](https://proceedings.iclr.cc/paper_files/paper/2025/hash/d813d324dbf0598bbdc9c8e79740ed01-Abstract-Conference.html) · [官方评测实现](https://github.com/xiaowu0162/LongMemEval) · [TACL 论文](https://aclanthology.org/2024.tacl-1.9/)
- BEIR 的公开评测结构、SIGIR 的 RRF 方法和 EMNLP 的生成式重排研究用于设计分阶段对照。标题加权、候选深度、选段方式及其效果均以本机实测为准。[BEIR](https://github.com/beir-cellar/beir) · [SIGIR RRF 论文](https://cormack.uwaterloo.ca/cormack/cormacksigir09-rrf.pdf) · [EMNLP 重排论文](https://aclanthology.org/2023.emnlp-main.923/)
- 文献选择题保留 LAB-Bench 的原始字母准确率、精确率和覆盖率，另统计有效作答、弃答、部分、非法与矛盾。项目清单只登记公开样例 ID；原始发行数据、canary 和答案键保留在独立评测目录。[LAB-Bench](https://github.com/Future-House/LAB-Bench)

## 复演

从仓库根目录运行。将 `$source` 指向包含原报告和 `datasets`、`sources` 的评测目录。准备阶段可以使用装有 PyArrow 的独立 Python，求解使用项目虚拟环境。`$before` 应指向包含 `00c38a1` 源码的单独目录。`--out` 使用新的运行目录。

```powershell
$source = '..\benchmark-evaluation-20261127'
$out = 'runs\public-quality-replay'
$before = 'runs\benchmark-repairs-20261127\before'
$plan = 'docs\benchmarks\memory-reread-confirmation-20261127.json'
python -X utf8 scripts/evaluate_benchmark_repairs.py prepare --source $source --out $out --campaign $plan
.\.venv\Scripts\python.exe -X utf8 scripts/evaluate_benchmark_repairs.py before --source $source --out $out --product-root $before
.\.venv\Scripts\python.exe -X utf8 scripts/evaluate_benchmark_repairs.py after --source $source --out $out
.\.venv\Scripts\python.exe -X utf8 scripts/evaluate_benchmark_repairs.py score --source $source --out $out
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p test_benchmark_repairs.py -v
```

真实模型使用已有 `DEEPSEEK_API_KEY` 或 `DEEPSEEK_APIKEY`。下列各阶段分别保留原始预测和用量。评测计划模式遵循用户给定的可选 `--token-ceiling`；未指定时仍逐调用记账。网络失败可用 `--retry-errors` 重试，原失败记录保留在 `live/attempts`。

```powershell
foreach ($suite in 'memory','judge','ranking','literature','direct') {
  .\.venv\Scripts\python.exe -X utf8 scripts/replay_benchmark_repairs.py --source $source --out $out --campaign $plan --suite $suite --workers 3
}
```

论文检索的返回顺序、开放全文与远程模型输出可能随时间变化。重算已保存结果可固定输入；新发起的在线研究构成一次新的测量。

## 2026-11-27 本机结果

| 对照 | 真实结果及解释 |
| --- | --- |
| LitQA2 新选的 8 道观察题 | 最终证据 Harness 在 8/8 题发出论文检索，目录搜索 0 次，答对 1 题，7 题弃答。默认图 0/8，含 6 次弃答和 2 次部分答案。同模型直接作答 0/8。此前两个原失败样例的定向回放中，默认图在计算物理题答对 1 题。两个样本集单列，不能换算成原始 30 题的新成绩。 |
| LongMemEval 原 20 题 | 同一上游 rubric、DeepSeek 裁判，冻结首轮 6/20，最终冷导入 15/20。逐题有 10 题由错变对、1 题由对变错。首轮 2 个争议判断仍按原记录保留。 |
| LongMemEval 两组各 20 道留出题 | 上游 rubric 为 15/20、12/20；严格终答 rubric 为 14/20、13/20。最后 20 题的平均支持会话 Recall@7 从 0.6125 升至 0.8917。60 道最终复演中有 23 道触发了第二轮原文补读；仍存在补读后选错的答案。 |
| SciFact 23 道实际模型重排 | 固定查询扩展和候选头部。nDCG@10 从 0.7346 至 0.7937，配对差值 +0.0591，bootstrap 95% 区间为 [+0.0012,+0.1535]。4 题改善、1 题下降，其余持平，双侧符号检验 p=0.375。首次无效排序按失败进入分母，后续格式修复回放单列。 |
| 真实网页协议 | 在登录的 MySQL 验收环境，通过 FastAPI `POST /api/turns` 从空会话发起联网任务。DeepSeek 查到 LongMemEval 作者论文，读取原文，以 500 作答。数据库聊天、来源链接与冻结版本一致。提供论文的对照也读出 500。 |
| 回归与用量 | 干净副本运行 763 项测试，747 通过，16 因 Word 运行时、符号链接权限或官方 Pi 工具未配置而跳过。8 个验收命令退出码均为 0，6 个旧包完成独立重放。本轮 917 次实际模型调用，供应商报告 1,422,032 tokens，含开发、失败、复跑、对照与裁判。未运行本地大模型。 |

同批文献题的两次复演均保留。题录通过筛选、下载到文本、定位到支持句、答对选项是四项不同的观测。部分回执记录了全文获取失败、OpenAlex 限流或已读段落不足。图表及补充材料是否含有缺失数值，仍需逐篇核查。此轮没有测量所有学科的科研完成率。

本机运行目录保留[可读验收报告](../../runs/benchmark-reread-final/acceptance.md)、[全部逐题指标与回执索引](../../runs/benchmark-reread-final/acceptance.json)、[真实 HTTP 回执](../../runs/benchmark-repairs-confirmed/http-workbench/http-receipt.json)和[干净副本验收](../../runs/benchmark-release-validation-20261127/clean-validation-41b01c0b07c4406aae3b2b31ecb87814/acceptance.json)。这些运行数据不随仓库分发。可在本机重新汇总已保存的证据。

```powershell
python -X utf8 scripts/report_benchmark_confirmation.py --original ..\benchmark-evaluation-20261127 --probes runs/benchmark-repairs-20261127 --confirmation runs/benchmark-repairs-confirmed --final-memory runs/benchmark-reread-final --out runs/benchmark-reread-final/acceptance.json
```

## 2026-11-28 三个公开题库的逐题复测

团队的首轮报告使用了冻结的 100 题。下面三行覆盖对应公开数据中的 999 个不同题号，各自有评分口径。此次环境缺少首轮完整清单、预测文件和同配置的 DeepSeek 服务，原 100 题的端到端成绩仍待复现。

| 测试条件 | 样本 | 主线 c78e094 | 本次改动 |
| --- | ---: | ---: | ---: |
| SciFact，不扩写查询、无模型重排，nDCG@10 | 官方 test 300 题，5,183 篇论文 | 0.6537 | 0.6848 |
| LongMemEval-S，前七条消息中命中至少一条标注原话 | 全部 500 题中 470 题有答案 | 384/470 | 384/470 |
| LitQA2，直接提供作者关键段落，该段落进入默认阅读流程 | 全部 199 题中 194 题公开关键段落 | 10/194 | 194/194 |
| LitQA2，同一附件对照，离线最终选对 | 199 题 | 0/199 | 0/199 |

SciFact 在官方 809 道训练题上比较方案，整篇文档 BM25 由 0.6555 提至 0.6937 后，固定方案测试。两个版本每题的 100 篇候选相同，测试集 Recall@10 由 0.7762 升到 0.8110，Recall@100 均为 0.8759。按 nDCG@10 逐题比较，47 题上升，41 题下降，212 题持平。宏平均差值 +0.0311，按题配对重采样的 95% 区间为 [+0.0080, +0.0546]。新协议将整篇文档 BM25 用于原始查询。含模型改写的查询继续使用原有融合排序，历史 v1/v2 协议可重放。[BEIR 官方数据集](https://github.com/beir-cellar/beir#beir-available-datasets) · [SQLite FTS5](https://sqlite.org/fts5.html)

LongMemEval 的显著进步来自此前的 PR #15。合入前，前七条消息的标注原话命中数为 87/470，支持会话平均召回率为 50.73%。主线和本次修复的对应数字均为 384/470 和 90.95%。旧导入器在 13 个题目中遇到重复的源会话编号。上表统一修复导入后再比较检索。本次改动保留了重复编号的不同日期和消息，还可在同一评测库中重新冷启动这道题。30 道应弃答题均已输入系统，召回率仅以 470 道有支持原话的题为分母。[LongMemEval 官方发布](https://github.com/xiaowu0162/LongMemEval)

在固定的补读对照中，先读排名前五条，然后通过现有阅读工具再补读一次。含任一标注消息的题数由 376 增至 403，读到全部标注消息的题数由 268 增至 304。两次阅读只测量证据是否进入可读范围。另一次仅用此前 60 题的开发试验，把前七条消息分散到更多会话。在其中 56 道有答案的题上，标注消息命中从 43 降为 39，这项改动已淘汰。

LitQA2 使用原题和固定乱序的备选项，关闭联网和模型，按需提供作者关键段落。修复前，194 道有段落的题中有 184 道停在澄清。修复后 194 份段落均进入阅读，余下 5 题的资料范围为空。离线选择题策略要求语义核验，两个版本在这个配置下都弃答 199 次。联网检索能力和真实模型的作答准确率需要另行测量。[LAB-Bench 官方数据卡](https://huggingface.co/datasets/futurehouse/lab-bench)

[逐题结果（999 行 CSV）](public-component-scores-20261128.csv) 中的 `main_evidence_hit` 和 `proposed_evidence_hit` 在记忆题中表示前七条消息有标注原话，在文献选择题中表示所提供的段落进入阅读。空值表示该指标对本题不适用。复测使用官方 SciFact 压缩包、LongMemEval-S cleaned JSON 和 LAB-Bench 修订 `5c77cec648430f30611808808861eb86f81d5eaa` 的 LitQA2 Parquet。读取 Parquet 需要 PyArrow。

```powershell
python -X utf8 scripts/evaluate_public_scifact.py --archive scifact.zip --out runs/public-audit/scifact.json
python -X utf8 scripts/evaluate_public_evidence.py memory --input longmemeval_s_cleaned.json --out runs/public-audit/memory.json
python -X utf8 scripts/evaluate_public_evidence.py litqa --input train-00000-of-00001.parquet --out runs/public-audit/litqa.json
```
