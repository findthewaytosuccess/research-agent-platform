# 研究报告

比较两份方法笔记，随后核验 DF 对 Base 的工期配对胜率，使用所选注册设计，并生成研究报告。

意图：literature_review；模型模式：offline；流程：SQLite-sequential。

## 资料与索引

检索方式：lexical。来源内容保存在本轮的 [文献快照](documents.json)。

来源分别标为全文、摘要或题录。文献摘录附原文位置，定量归纳另核对可识别的数值、方向和条件。独立复算结果列在实际实验部分。

- mean_protocol.md ·  · fulltext · 
- best_protocol.md ·  · fulltext · 

## 文献报告的发现与方法

- 来源摘录（未经模型归纳，不是已验证结论）
  - [mean_protocol.md](documents.json) · fulltext · 文献 `local-1c25a6d5a5630788db26e7d9` · 原文行 1–4 · `ch_a4a265e1d78410c78c9b4583`：# 方法笔记 A · 重复均值口径
这是一份合成演示材料。对于每个调度算例，DF 给出一个工期，Base 在相同算例上独立重复两次。工期越低越好。
把 Base 的两个工期取算术平均，再与 DF 的工期比较。DF 更小时记一胜，数值相等记平局。分母包括所有具备完整记录的算例。
这种口径回答 DF 能否优于基线的平均表现。收录本材料不代表已完成任何实验。
- 来源摘录（未经模型归纳，不是已验证结论）
  - [best_protocol.md](documents.json) · fulltext · 文献 `local-6b1734ddf3de7ace8c7082b0` · 原文行 1–4 · `ch_61f69a92f6c6117268236b44`：# 方法笔记 B · 最佳重复口径
这是一份合成演示材料。比较对象是同一调度算例上的 DF 和 Base，指标为工期，方向为越低越好。
每个算例取 Base 两次重复中的较小值，再与 DF 比较。相等计为平局并保留在分母中。该口径衡量 DF 能否胜过基线在这两次机会中取得的最好表现。
关于“胜率是否达到一半”的判断须说明采用的口径，并给出算例级依据。

## 跨文献比较与分歧

- 两份方法笔记对基线重复结果给出不同的汇总口径。

重复均值口径的原文是“把 Base 的两个工期取算术平均，再与 DF 的工期比较。”

重复最好值口径的原文是“每个算例取 Base 两次重复中的较小值，再与 DF 比较。”
  - [mean_protocol.md](documents.json) · fulltext · 文献 `local-1c25a6d5a5630788db26e7d9` · 原文行 1–4 · `ch_a4a265e1d78410c78c9b4583`：把 Base 的两个工期取算术平均，再与 DF 的工期比较。
  - [best_protocol.md](documents.json) · fulltext · 文献 `local-6b1734ddf3de7ace8c7082b0` · 原文行 1–4 · `ch_61f69a92f6c6117268236b44`：每个算例取 Base 两次重复中的较小值，再与 DF 比较。

## 待检假设与实验设计

协议构造状态：needs_evidence

- 配对比较需要一张长表 CSV。

## 缺口与停止原因

- 已摘录两份笔记中的汇总口径，实际胜率与优劣须以配对数据核验。
- 配对比较需要一张长表 CSV。

[检索片段](retrieval.json) · [论文与来源](documents.json) · [完整图轨迹](graph-trace.json)
