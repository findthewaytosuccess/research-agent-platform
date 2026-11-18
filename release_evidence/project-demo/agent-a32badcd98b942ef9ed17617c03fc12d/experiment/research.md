# 科研工作记录

比较两份方法笔记，随后核验 DF 对 Base 的工期配对胜率，使用所选注册设计，并生成研究报告。
我补了 CSV，请继续上轮配对比较，列出两种口径并写入报告。

## 当前证据状态

本记录保存实际完成的资料取阅与研究动作；是否完成规划及实验见后文停止原因。总研究问题仍待验证。

规划模式：offline。实际模型：无。

## 来源

- S1 · scheduling.csv · SHA-256 7fa0a0c9a8982ac66b23a032449b1a674583455a379107ce872e8bb8818e9cbe

## 本次取阅的来源片段

- [S1:L1] instance,method,repeat,makespan
- [S1:L2] I1,DF,1,10
- [S1:L3] I1,Base,1,8
- [S1:L4] I1,Base,2,16
- [S1:L5] I2,DF,1,11
- [S1:L6] I2,Base,1,12
- [S1:L7] I2,Base,2,14
- [S1:L8] I3,DF,1,10
- [S1:L9] I3,Base,1,10
- [S1:L10] I3,Base,2,10

## 可检验的后续步骤

- 在新实例或独立噪声轨迹上固定口径、重复次数和评价指标，检查相同结论是否保持。

## 尚待补充的证据

- 计算所需输入齐备；外推仍需独立实验与控制变量。

## 可证伪假设（尚未证实）

- 假设：在协议 paired-protocol-f801602ec88345f0b0f38d84ad7a071f 及其冻结输入范围内，预先声明的可检验主张为 {"min_win_rate": 0.5, "rule": "mean"}。
- 可观察预测：独立核验所得指标及必需约束应满足 {"min_win_rate": 0.5, "rule": "mean"}。尚未观测。
- 反驳条件：独立核验产生 mismatch，或任何必需约束不成立即可反驳此协议主张；证据不足、执行失败不等于科学反证。
- 区分解释的实验：在新实例或独立噪声轨迹上固定口径、重复次数和评价指标，检查相同结论是否保持。
- 未报告条件：null


## 计划与实际执行分开记录

- C1：依据冻结协议和独立验证器核验限定主张。；保持协议指定参数与输入快照；原文未提供的条件为 null，不能推断总体因果关系。；状态：已调用工具。

## 独立核验结果

- [case.json · supported](checks/c2287729f113439da27c2601d0813345/report.md)；独立重算：True。
  - 说明：按预注册的 mean 口径，在 3 个完整配对上严格胜出 2 次，平局计入分母；胜率达到阈值 0.5。

```json
{
  "candidate": "DF",
  "baselines": [
    "Base"
  ],
  "direction": "lower",
  "selected_rule": "mean",
  "min_win_rate": 0.5,
  "units_observed": 3,
  "units_paired": 3,
  "excluded": {},
  "missing_policy": "reject",
  "changed_units": [
    "I1"
  ],
  "per_unit": [
    {
      "unit": "I1",
      "candidate": "10",
      "repeat_counts": {
        "DF": 1,
        "Base": 2
      },
      "mean": {
        "baseline_values": {
          "Base": "12"
        },
        "reference": "12",
        "outcome": "win"
      },
      "best": {
        "baseline_values": {
          "Base": "8"
        },
        "reference": "8",
        "outcome": "loss"
      }
    },
    {
      "unit": "I2",
      "candidate": "11",
      "repeat_counts": {
        "DF": 1,
        "Base": 2
      },
      "mean": {
        "baseline_values": {
          "Base": "13"
        },
        "reference": "13",
        "outcome": "win"
      },
      "best": {
        "baseline_values": {
          "Base": "12"
        },
        "reference": "12",
        "outcome": "win"
      }
    },
    {
      "unit": "I3",
      "candidate": "10",
      "repeat_counts": {
        "DF": 1,
        "Base": 2
      },
      "mean": {
        "baseline_values": {
          "Base": "10"
        },
        "reference": "10",
        "outcome": "tie"
      },
      "best": {
        "baseline_values": {
          "Base": "10"
        },
        "reference": "10",
        "outcome": "tie"
      }
    }
  ],
  "mean": {
    "win": 2,
    "tie": 1,
    "loss": 0,
    "win_rate": "2/3"
  },
  "best": {
    "win": 1,
    "tie": 1,
    "loss": 1,
    "win_rate": "1/3"
  }
}
```

## 来源比较与结论边界

各来源原文片段见上文，假设是本工作流提出的待检验解释。题录仅支持题名、年份、DOI；不能证明方法性能。来源中的合成数据标记继续适用。条件、单位或独立性未给出时保持未知。计算成功、哈希一致或模型自述均不是科学正确性的证明。

## 停止原因

候选实验已执行并独立重放；每项结论仅限其冻结输入、方法、指标及容差，总研究问题仍待综合验证。

工具次数：8；完整状态与动作见 [trace.json](trace.json)。
