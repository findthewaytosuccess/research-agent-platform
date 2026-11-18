# 逐单位配对比较

用同一份长表检验预先声明的胜率主张。项目内置调度工期和滤波误差两套小样本，两者都使用同一个计算与重放器。示例数据是合成数据。

## 运行示例

从项目根目录运行下列单行命令。命令分别冻结数据和规则，执行计算，再从快照独立重算。

```bash
python start.py compare-paired examples/paired/scheduling.csv --unit-column instance --value-column makespan --candidate DF --baseline Base --candidate-repeats 1 --baseline-repeats 2 --direction lower --rule mean --min-win-rate 0.5 --out runs
python start.py compare-paired examples/paired/filtering.csv --unit-column trajectory --value-column rmse --candidate KF --baseline Ref --candidate-repeats 1 --baseline-repeats 2 --direction lower --rule best --min-win-rate 0.5 --out runs
```

第一条的主张获得支持，第二条的主张得到反例。两个数据集的均值口径均为 2 胜 1 平，最好值口径均为 1 胜 1 平 1 负。调度实例 I1 的候选工期为 10，基线两次为 8 和 16。候选优于基线均值 12，劣于基线最好值 8。两条命令都会输出这两种口径以及发生变化的实例，最终判定只对应命令中预先选定的口径。此外可以运行随包的冻结协议。

```bash
python -m reproproof run examples/paired/scheduling.json
python -m reproproof run examples/paired/filtering.json
```

## 你的表需要哪些列

| 列角色 | 调度示例 | 含义 |
|---|---|---|
| 配对单位 | instance | 比较双方共享的唯一算例或轨迹编号 |
| 方法 | method | 候选和基线方法的精确名称 |
| 重复 | repeat | 同一单位、同一方法内部唯一的重复编号 |
| 数值 | makespan | 本次运行的有限数值 |

四列名称通过 `--unit-column`、`--method-column`、`--repeat-column`、`--value-column` 指定，默认依次为 `unit`、`method`、`repeat`、`value`。表格须为带表头的 UTF-8 CSV，支持 BOM，最多 12 MiB、100,000 条记录和 5,000 个被选方法覆盖的单位。重复记录、非有限数值或选中方法的空编号会阻断运行并记入证据包。与所选方法无关的行不参与计算。

## 比较口径

1. 每个单位内先取候选方法的重复均值。默认要求每单位有一次候选记录；若计划重复五次，传 `--candidate-repeats 5`。
2. 基线的 `mean` 取该方法在本单位的重复均值；`best` 取该方法在本单位的最好一次。两种口径使用相同单位。基线重复次数已知时应传 `--baseline-repeats N`；省略时每个被选基线至少须有一条记录，并保留实际重复数。
3. 如果要与多种基线中的最优者比较，重复指定 `--baseline B1 --baseline B2`。每个单位分别从各基线的均值或最好值中按指定方向再取最优，不会把不同方法的所有记录合并求均值。
4. `--direction lower` 表示越小越好，`higher` 表示越大越好。按精确分数对比，相等计平。严格胜率等于胜出单位数除以完整配对单位数，分母包括平局。阈值通过 `--min-win-rate` 明确声明，取值为 0 到 1。
5. 默认 `--missing reject` 在任一选中单位不满足重复要求或缺少某方法时，将整体主张标记为证据不足。显式传 `--missing complete` 时只对完整单位判定，逐项保留剔除原因。单位全集取选中方法在表中出现的单位并集；若目标实验名单中某个单位的所有方法记录都缺失，需要用外部实例名单先做覆盖核对。
6. 这些结果描述当前数据上的胜率。方法之间的随机种子匹配、样本独立性、置信区间和显著性需另选统计设计。若目标是跨种子的成对检验，请在输入中把研究上真正共享的轨迹或种子作为单位。

## 交付物

命令输出中的 `report` 指向结果报告，`run_dir` 指向独立实验包。报告展示两种口径的胜平负、改变结论的单位和前 50 个完整单位；`verification.json` 包含所有单位、分数、基线和剔除原因。需要复核时，在项目根目录用项目解释器运行 `python -m reproproof replay 实验包目录`。科学判定可为 `supported`、`mismatch` 或 `insufficient_evidence`。前两者代表计算和核验本身完成。
