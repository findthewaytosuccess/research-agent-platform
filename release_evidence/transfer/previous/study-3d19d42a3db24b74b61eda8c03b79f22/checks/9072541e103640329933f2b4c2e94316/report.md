# 传感器校准 A 组 score 均值核算

- 任务：trial
- 运行：9072541e103640329933f2b4c2e94316
- 适配器：table_summary
- 模式：execute（本轮调用适配器计算）
- 结论：supported
- 核验说明：在给定筛选规则和容差内与预设数值一致。

## 独立核验所得指标

```json
{
  "checked_value": "21",
  "selected_rows": 3,
  "operation": "mean",
  "absolute_tolerance": "0"
}
```

协议见 protocol.json，输入快照映射见 snapshot.json。observation.json 记录本轮使用的原始产物，verification.json 保存适配器的核验结果。
