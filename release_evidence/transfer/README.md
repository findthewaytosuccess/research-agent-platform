# 跨版本离线实验核验记录

本次使用相同的 8 组合成输入，每个版本各运行 8 次。随机种子为 3107，每题最多 16 步、1 个实验。两个版本均使用离线策略，模型调用次数为 0。原始评分、耗时与输入哈希见 [benchmark.json](benchmark.json)。

| 口径 | 修改前 | 修改后 |
|---|---:|---:|
| 判定和数值均正确 | 3/8 | 8/8 |
| 预期为反例或缺证的五题中错误接受 | 1/5 | 0/5 |
| 返回数值的任务中通过独立重算 | 3/3 | 6/6 |
| 运行异常 | 0 | 0 |

前四题在两个版本的既有能力范围内，修改前 3/4、修改后 4/4。case-04 的旧版能重算出 21，但该值来自传感器校准数据，无法回答卡尔曼滤波问题。后四题使用本次新增的配对比较协议，旧版均报告缺少证据或能力，修改版均完成。总分的五题差异包括一项错误接受修复和四项新增功能覆盖。

case-05 和 case-06 检查调度工期，越低越好；case-07 和 case-08 检查信号分类精度，越高越好。每个单位的候选值与基线重复均值或最好值比较，严格胜率阈值为 1/2，平局计入分母。两组领域都在均值口径取得 3/4，在最好值口径取得 1/4。不同领域采用相同的合成构造，八题不提供开放科学任务的成功率估计。

| 任务 | 输入协议 | 修改前轨迹 | 修改后轨迹 | 修改后结果 |
|---|---|---|---|---|
| case-01 | [条件](inputs/case-01/protocol.json) | [supported](previous/study-baf3ac38c9644c8ba37f278eb8d9b992/trace.json) | [supported](revised/study-4bca185ca40c4fda9d5f7e4193a3ddd0/trace.json) | 21 |
| case-02 | [条件](inputs/case-02/protocol.json) | [mismatch](previous/study-f508b1937f96411499559999331e3ca6/trace.json) | [mismatch](revised/study-68b63a3b827844c5a6047418a325bc8d/trace.json) | 21 |
| case-03 | [条件](inputs/case-03/protocol.json) | [needs_evidence](previous/study-cca5edb78b7b46e3af801c7d2fe0ff83/trace.json) | [needs_evidence](revised/study-f1adffa7cfc848d2910c591b3cd65a3d/trace.json) | 待补证 |
| case-04 | [条件](inputs/case-04/protocol.json) | [supported](previous/study-3d19d42a3db24b74b61eda8c03b79f22/trace.json) | [needs_evidence](revised/study-1aef1fd0a1f84ffe9db24e96cda6cc84/trace.json) | 待补证 |
| case-05 | [条件](inputs/case-05/protocol.json) | [needs_evidence](previous/study-9adc4ee8c8ca4de3a1137f2b91c55d52/trace.json) | [supported](revised/study-99ed1aef640b4b778d8fe83a16992e23/trace.json) | 3/4 |
| case-06 | [条件](inputs/case-06/protocol.json) | [needs_evidence](previous/study-a506fe324e314ad8b8f1fb58d4b82f36/trace.json) | [mismatch](revised/study-e0ba118f20d94bc5b5a9e1c8351870f1/trace.json) | 1/4 |
| case-07 | [条件](inputs/case-07/protocol.json) | [needs_evidence](previous/study-953cd51e5a514528b4c7f814396cdaef/trace.json) | [supported](revised/study-9de1c5f2d113463c8f4f702a8f23cf86/trace.json) | 3/4 |
| case-08 | [条件](inputs/case-08/protocol.json) | [needs_evidence](previous/study-16f7545c1ec3435da39a8b17d4c4910f/trace.json) | [mismatch](revised/study-cf1943a716cd46ccb41aef04fce387b6/trace.json) | 1/4 |

本目录保留 16 份研究轨迹、相应报告和 9 份实际执行的实验包。复制后逐项核对了输入 SHA-256、评分表中的 16 个轨迹路径和人工复核表中的报告路径；实验包也在当前版本下重新通过独立重放。原始日志内记录的是运行当时的绝对路径，离线浏览优先使用本页和评分表中的相对路径。

[逐条主张人工复核表](claim-review.csv) 的 judgment 和 note 栏留空，供评审填写。当前汇总中的正确性按任务判定与精确数值计算，未计入人工引文评分。
