# 第二轮科研问答、记忆与检索验收

本轮以 `5b9efb2` 和同机冻结的公开评测为起点。验收沿用同一批用例、评分器和失败分母。模型为远程 `deepseek-flash`，公开论文之外的用户资料没有进入评测。HTTP 验收使用登录后的 FastAPI 和独立 MySQL 测试库。

## 产品行为

| 用户遇到的情况 | 本轮行为 | 实现 |
| --- | --- | --- |
| 要求读单篇论文，或把工具目录误当作论文检索 | 区分工具发现、论文搜索、读取和核验。读取动作有明确参数，重试保留观察与已完成回执 | [工具动作](../../reproproof/harness/actions.py)、[研究循环](../../reproproof/harness/loop.py) |
| 用背景段落证明一个论文没有报告的数值 | 直接引文、审阅背景和已读文档分别保存。背景仍可按原文哈希、偏移和证据编号打开。只有在有限范围读完后才允许完整的缺失判决 | [论文证据核验](../../reproproof/paper_qa.py)、[工作台](../../reproproof/static/deep.html) |
| 回答中有数字，但引文只有实验编号、其他量纲或另一个计数 | 按原始测量值、显式倍率和兼容量纲检查单个数值。必要时补读，缺口仍在时保留部分结果。计算题可绑定两个原始操作数。同句提到的其他数量需要区分其测量对象 | [数值核对](../../reproproof/paper_quantities.py)、[论文阅读](../../reproproof/paper_qa.py) |
| 工具没能发出模型请求 | 可重试的读取失败保留原因与次数，预算拒绝保留 `budget_exhausted`。聊天、研究状态和导出复用同一研究判决 | [预算计量](../../reproproof/analyst/model.py)、[研究结果](../../reproproof/analyst/service.py) |
| 跨会话的版本、分母和事件数混淆 | 以日期、实体及原始字段补读，给出可回查的操作数、更新记录和区间；新推荐与原话各自保留 | [历史事实](../../reproproof/history_facts.py)、[会话检索](../../reproproof/conversation_store.py) |

论文问答沿用 QASPER 的答案和段落证据两类指标。ALCE 将引用质量作为独立的评估对象。本项目用可检查的原文偏移及角色表示落实这一区分。补读和引用核验复用现有研究循环。 [QASPER 论文](https://aclanthology.org/2021.naacl-main.365/) · [ALCE 论文](https://aclanthology.org/2023.emnlp-main.398/) · [QASPER 官方评估实现](https://github.com/allenai/qasper-led-baseline)

## 如何解释本机结果

原 120 题中 109 题经过产品重跑。剩余 7 道开放检索和 4 道文献排序题各自保留未运行状态。原题适合检查回归。论文确认组按论文和问题分别去重，冻结后才开始推理。答案参考只供评分进程读取。

| 对照 | 条件 | 结果 |
| --- | --- | --- |
| 原 QASPER 20 题 | 同题实跑 | 读到原文 7/20 → 20/20，Answer F1 7.74% → 57.52%。初版修复的 Evidence F1 为 41.33% |
| 原 QASPER 20 题 | 固定旧模型答案，仅重算引用归属 | Answer F1 维持 57.52%，Evidence F1 41.33% → 71.33%。每条原文位置均保留 |
| 新论文 12 题 | 实际 DeepSeek，`78c1426` 对 `b5b56b3` | Answer F1 54.81% → 43.93%，Evidence F1 36.39% → 35.00% |
| 再封存新论文 8 题 | 实际 DeepSeek，`78c1426` 对 `b738b1b` | Answer F1 42.49% → 42.24%，Evidence F1 37.92% → 38.75%。答案分数提高、下降各 1 题 |
| 记忆与开放文献 | 原题及另外的确认题 | LongMemEval 13/20 → 19/20，最后一组新题 9/14。LitQA2 原题可比子集 0/13 → 3/13，新题 0/6 |

后续两次修复针对已暴露的错误。实验 `#8` 和词表大小 `8k` 是不同事实。“由两个组件组成”也无法确定网络层数。将保存的两条真实模型回复投入最终核验器，前者触发补读并保留缺口，后者在审阅完整论文后得到未报告判决。两例另行发起的端到端复跑遇到冻结总额度的单次预留限制，均未得到正确终答。新题的配对结果没有证明通用答案质量提升。交付中保留了原失败回执和有界重试记录。

## 与已合入的 #16 集成

`e1a2ba7` 将 #16 合入主线。本文前面的第二轮数字来自各自冻结的求解版本。集成后的默认检索在 SQLite 提供 FTS5 时使用 v3 整篇文档 BM25，旧 v1/v2 继续按原协议重放。扩大候选深度或启用实体通道时，实验协议同时冻结排序版本、候选策略和深度。

常规对话和显式启动研究现在能用同一原句核对所数的对象。要求固定终答格式时，独立阅读器还要检查对象、数值和范围。实验报告中两个不同实体恰好出现相同的数字时，不能据此作答。更新后的来源版本须重新阅读。聊天、冻结研究和导出均使用该次判决。

| 本机复演 | 样本和口径 | 集成结果 |
| --- | --- | --- |
| SciFact 官方 test | 300 题、5,183 篇，固定候选，无模型改写或重排 | v2 → v3 的 nDCG@10 为 0.6537 → 0.6848，Recall@10 为 0.7762 → 0.8110 |
| LongMemEval-S | 500 题，其中 470 题有答案 | 前七条命中 384/470，先读五条再补读一次命中 403/470，补读后全部支持消息到齐 304/470 |
| LitQA2 给定作者关键段落 | 199 题，其中 194 题有段落 | 阅读覆盖 194/194，离线最终作答得分 0/199 |

上述 999 行与 #16 提交的逐题表核对一致。LongMemEval 的组件对照显式限定两次阅读。早期集成回放得到 402/470，其中一道年龄题实际由主机直接读取两条原话并算出 32 − 21 = 11，没有调用模型。仅统计模型请求漏掉了这次读取。固定两读的对照结果和主机的实际运算分别验收。

另外以三份公开可发送的合成说明，经 FastAPI 真实调用 DeepSeek 验收了直接计数、材料缺失和毫秒换算，核对聊天、研究版本与下载 ZIP。项目测试保留错误对象、子集、旧版本引用及协议被更改的反例。公开组件的复演命令及各题分数在[主线基准说明](BENCHMARK_REPAIRS.md)和[逐题表](public-component-scores-20261128.csv)中。

## 本机复演

在项目根目录运行。环境变量沿用工作台的 DeepSeek 设置。运行 `run` 会真实使用远程 API，统一账本记录每次调用。评分、固定回复回放和报告生成可离线完成。新实验请使用新的输出目录。已有实验的对照使用其本次创建的输入、输出及求解版本。

```powershell
$py = '.\.venv\Scripts\python.exe'
$original = '..\benchmark-reevaluation-20261127-5b9efb2'
$root = 'runs/r2-repairs-5b9efb2'

& $py -X utf8 -m unittest discover -s tests -p test_paper_evidence_roles.py -v
& $py -X utf8 -m unittest discover -s tests -p test_round2_checklist.py -v
& $py -X utf8 scripts/validate_clean.py --out runs/independent-clean
& $py -X utf8 scripts/evaluate_citation_roles.py --source $original --root $root --phase replay
& $py -X utf8 scripts/evaluate_citation_roles.py --source $original --root $root --phase live
& $py -X utf8 scripts/evaluate_citation_roles.py --source $original --root $root --phase final
& $py -X utf8 scripts/evaluate_citation_roles.py --source $original --root $root --phase replay-numeric
$acceptance = (Get-ChildItem "$root/shipping-clean/clean-*/acceptance.json" | Select-Object -First 1).FullName
& $py -X utf8 scripts/report_round2_repairs.py --original $original --root $root --validation $acceptance
```

新建一次真实论文确认组可以复用以下命令。两个分支的比较需要相同的输入和参考哈希，顺次切换产品版本，分别保存自己的输出与模型回执。基准原目录包含公开样本与固定版本适配器。

```powershell
$new = 'runs/new-qasper-confirmation'
$ledger = 'runs/new-qasper-usage.sqlite'
& $py -X utf8 scripts/freeze_round2_confirmation.py --source $original --out $new --qasper-after "$root/confirmed" "$root/closed-final" "$root/citation-before" "$root/scalar-before" --qasper-per-type 2
& $py -X utf8 scripts/replay_round2_repairs.py run --source $original --out $new --ledger $ledger --family qasper --product-revision (git rev-parse HEAD) --workers 2 --token-ceiling 4000000
& $py -X utf8 scripts/replay_round2_repairs.py score --source $original --out $new --ledger $ledger --family qasper --token-ceiling 4000000
```

本机明细位于 `runs/r2-repairs-5b9efb2/delivery/README.md`。同目录提供 20 项工程问题矩阵、10 项共同验收、25 个旧问题的承接表、逐题得分、逐次模型计量和真实失败回执。未实测的范围包括在线逐轮写入基准、OCR、科学代码执行官方端到端评测，以及第二家模型提供方的独立记忆判读。
