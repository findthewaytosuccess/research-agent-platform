# 科研工作记录

对信号分类轨迹的精度得分做配对比较。A 对 B，以每个单元内 B 的最好一次为对照，越高越好，严格胜率是否达到 1/2？平局计入分母。

## 当前证据状态

本记录保存实际完成的资料取阅与研究动作；是否完成规划及实验见后文停止原因。总研究问题仍待验证。

规划模式：offline。实际模型：无。

## 来源

- S1 · note.md · SHA-256 60d3fb34e19c9860eba886ce53babf49bff066f7f2215d6df535d4bcc15e35a9
- S2 · data.csv · SHA-256 854e9e9faf247668555c9e0461b0b95e1589e66b2b6e203e1abee4ff0ccf027c

## 本次取阅的来源片段

- [S1:L1] 对信号分类轨迹的精度得分做配对比较。A 对 B，以每个单元内 B 的最好一次为对照，越高越好，严格胜率是否达到 1/2？平局计入分母。
- [S2:L1] unit,method,repeat,value
- [S2:L2] U1,A,1,50
- [S2:L3] U1,B,1,51
- [S2:L4] U1,B,2,45
- [S2:L5] U2,A,1,63
- [S2:L6] U2,B,1,66
- [S2:L7] U2,B,2,58
- [S2:L8] U3,A,1,38
- [S2:L9] U3,B,1,36
- [S2:L10] U3,B,2,34
- [S2:L11] U4,A,1,64
- [S2:L12] U4,B,1,69
- [S2:L13] U4,B,2,67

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

- [protocol.json · mismatch](checks/653336198f1642a5a830025b9f1681be/report.md)；独立重算：True。
  - 说明：按预注册的 best 口径，在 4 个完整配对上严格胜出 1 次，平局计入分母；胜率未达到阈值 0.5。

```json
{
  "candidate": "A",
  "baselines": [
    "B"
  ],
  "direction": "higher",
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
      "candidate": "50",
      "repeat_counts": {
        "A": 1,
        "B": 2
      },
      "mean": {
        "baseline_values": {
          "B": "48"
        },
        "reference": "48",
        "outcome": "win"
      },
      "best": {
        "baseline_values": {
          "B": "51"
        },
        "reference": "51",
        "outcome": "loss"
      }
    },
    {
      "unit": "U2",
      "candidate": "63",
      "repeat_counts": {
        "A": 1,
        "B": 2
      },
      "mean": {
        "baseline_values": {
          "B": "62"
        },
        "reference": "62",
        "outcome": "win"
      },
      "best": {
        "baseline_values": {
          "B": "66"
        },
        "reference": "66",
        "outcome": "loss"
      }
    },
    {
      "unit": "U3",
      "candidate": "38",
      "repeat_counts": {
        "A": 1,
        "B": 2
      },
      "mean": {
        "baseline_values": {
          "B": "35"
        },
        "reference": "35",
        "outcome": "win"
      },
      "best": {
        "baseline_values": {
          "B": "36"
        },
        "reference": "36",
        "outcome": "win"
      }
    },
    {
      "unit": "U4",
      "candidate": "64",
      "repeat_counts": {
        "A": 1,
        "B": 2
      },
      "mean": {
        "baseline_values": {
          "B": "68"
        },
        "reference": "68",
        "outcome": "loss"
      },
      "best": {
        "baseline_values": {
          "B": "69"
        },
        "reference": "69",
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
