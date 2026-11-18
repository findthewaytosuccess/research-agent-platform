# FT06 留档排程的证据范围

核验以下主张：给定的 FT06 排程覆盖全部 36 道工序，符合标准非抢占作业车间约束，
并且 makespan 等于 55。机器、工序从零编号，时间区间为左闭右开。

正常样本来自先前按固定种子 42 实际运行的 JobShopLib 1.7.2 模拟退火教程；
另一样本是人为将 M0 上 J3/op1 平移 1 个时间单位后的工件。这里仅回放记录，
不做新的求解，也不单独证明 55 的最优性。完整教程的初始日志、复跑说明、独立核验脚本
以及原始数据副本见同一交付中的 FT06-replay.zip。

## 数据来源

[data/instance.json](data/instance.json) 把 Google FT06 样例中的两张 machines、durations 表逐项转换为
按作业排序的 [机器号, 工时] 数组，保留原始机器顺序和数值。Google 示例固定在提交
100f66e6242ab8bf8d32feb8f3bf086db66ae2b5。上游文件的 SHA-256 为
d0703b063281d9d8758d238016b79faf5894108fed0ca380b9d00a2ceb5e563b。
[原始示例](https://github.com/google/or-tools/blob/100f66e6242ab8bf8d32feb8f3bf086db66ae2b5/examples/python/jobshop_ft06_sat.py)。
版权声明和许可证见 [NOTICE](data/NOTICE.txt) 和 [Apache-2.0](data/OR-Tools-LICENSE.txt)。

[data/valid.json](data/valid.json) 与 [data/overlap.json](data/overlap.json) 为 FT06-replay.zip
中 recorded/first/default.json 和 mutations/machine_overlap.json 的逐字节副本。
[JobShopLib 模拟退火教程](https://job-shop-lib.readthedocs.io/en/stable/tutorial/04-Simulated-Annealing.html)。
