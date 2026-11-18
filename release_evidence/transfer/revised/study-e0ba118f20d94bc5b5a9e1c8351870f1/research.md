# 科研工作记录

对调度算例的工期做配对比较。A 对 B，以每个单元内 B 的最好一次为对照，越低越好，严格胜率是否达到 1/2？平局计入分母。

## 当前证据状态

本记录保存实际完成的资料取阅与研究动作；是否完成规划及实验见后文停止原因。总研究问题仍待验证。

规划模式：offline。实际模型：无。

## 来源

- S1 · note.md · SHA-256 51709102c34d5686d631754b8573dac37da1fc775177a296b24fff5fe8344ac5
- S2 · data.csv · SHA-256 76b802b11e59265221e3a9d02522e6439ec8f112c8bf82e9af2169fd8fe0412d

## 本次取阅的来源片段

- [S1:L1] 对调度算例的工期做配对比较。A 对 B，以每个单元内 B 的最好一次为对照，越低越好，严格胜率是否达到 1/2？平局计入分母。
- [S2:L1] unit,method,repeat,value
- [S2:L2] U1,A,1,30
- [S2:L3] U1,B,1,29
- [S2:L4] U1,B,2,35
- [S2:L5] U2,A,1,48
- [S2:L6] U2,B,1,45
- [S2:L7] U2,B,2,53
- [S2:L8] U3,A,1,29
- [S2:L9] U3,B,1,31
- [S2:L10] U3,B,2,33
- [S2:L11] U4,A,1,36
- [S2:L12] U4,B,1,31
- [S2:L13] U4,B,2,33

## 可检验的后续步骤

- 在新实例或独立噪声轨迹上固定口径、重复次数和评价指标，检查相同结论是否保持。

## 尚待补充的证据

- 计算所需输入齐备；外推仍需独立实验与控制变量。

## 可证伪假设（尚未证实）

- 假设：在协议 paired-trial 及其冻结输入范围内，预先声明的可检验主张为 {"min_win_rate": 0.5, "rule": "best"}。
- 可观察预测：独立核验所得指标及必需约束应满足 {"min_win_rate": 0.5, "rule": "best"}。尚未观测。
- 反驳条件：独立核验产生 mismatch，或任何必需约束不成立即可反驳此协议主张；证据不足、执行失败不等于科学反证。
- 区分解释的实验：在新实例或独立噪声轨迹上固定口径、重复次数和评价指标，检查相同结论是否保持。
- 未报告条件：null


## 计划与实际执行分开记录

- C1：依据冻结协议和独立验证器核验限定主张。；保持协议指定参数与输入快照；原文未提供的条件为 null，不能推断总体因果关系。；状态：已调用工具。

## 独立核验结果

- [protocol.json · mismatch](checks/2a13740296d4435cbf68db7d478d6d13/report.md)；独立重算：True。
  - 说明：按预注册的 best 口径，在 4 个完整配对上严格胜出 1 次，平局计入分母；胜率未达到阈值 0.5。

```json
{
  "candidate": "A",
  "baselines": [
    "B"
  ],
  "direction": "lower",
  "selected_rule": "best",
  "min_win_rate": 0.5,
  "units_observed": 4,
  "units_paired": 4,
  "excluded": {},
  "missing_policy": "reject",
  "changed_units": [
    "U1",
    "U2"
  ],
  "per_unit": [
    {
      "unit": "U1",
      "candidate": "30",
      "repeat_counts": {
        "A": 1,
        "B": 2
      },
      "mean": {
        "baseline_values": {
          "B": "32"
        },
        "reference": "32",
        "outcome": "win"
      },
      "best": {
        "baseline_values": {
          "B": "29"
        },
        "reference": "29",
        "outcome": "loss"
      }
    },
    {
      "unit": "U2",
      "candidate": "48",
      "repeat_counts": {
        "A": 1,
        "B": 2
      },
      "mean": {
        "baseline_values": {
          "B": "49"
        },
        "reference": "49",
        "outcome": "win"
      },
      "best": {
        "baseline_values": {
          "B": "45"
        },
        "reference": "45",
        "outcome": "loss"
      }
    },
    {
      "unit": "U3",
      "candidate": "29",
      "repeat_counts": {
        "A": 1,
        "B": 2
      },
      "mean": {
        "baseline_values": {
          "B": "32"
        },
        "reference": "32",
        "outcome": "win"
      },
      "best": {
        "baseline_values": {
          "B": "31"
        },
        "reference": "31",
        "outcome": "win"
      }
    },
    {
      "unit": "U4",
      "candidate": "36",
      "repeat_counts": {
        "A": 1,
        "B": 2
      },
      "mean": {
        "baseline_values": {
          "B": "32"
        },
        "reference": "32",
        "outcome": "loss"
      },
      "best": {
        "baseline_values": {
          "B": "31"
        },
        "reference": "31",
        "outcome": "loss"
      }
    }
  ],
  "mean": {
    "win": 3,
    "tie": 0,
    "loss": 1,
    "win_rate": "3/4"
  },
  "best": {
    "win": 1,
    "tie": 0,
    "loss": 3,
    "win_rate": "1/4"
  }
}
```

## 来源比较与结论边界

各来源原文片段见上文，假设是本工作流提出的待检验解释。题录仅支持题名、年份、DOI；不能证明方法性能。来源中的合成数据标记继续适用。条件、单位或独立性未给出时保持未知。计算成功、哈希一致或模型自述均不是科学正确性的证明。

## 停止原因

候选实验已执行并独立重放；每项结论仅限其冻结输入、方法、指标及容差，总研究问题仍待综合验证。

工具次数：9；完整状态与动作见 [trace.json](trace.json)。
