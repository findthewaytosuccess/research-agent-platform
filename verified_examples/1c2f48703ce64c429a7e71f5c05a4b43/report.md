# 合成材料数据 A 组三行的平均导热率

- 任务：material-a-mean
- 运行：1c2f48703ce64c429a7e71f5c05a4b43
- 适配器：table_summary
- 模式：execute（本轮调用适配器计算）
- 结论：supported
- 核验说明：在给定筛选规则和容差内与预设数值一致。

## 独立核验所得指标

```json
{
  "checked_value": "2.2",
  "selected_rows": 3,
  "operation": "mean",
  "absolute_tolerance": "1E-9"
}
```

协议见 protocol.json，输入快照映射见 snapshot.json。observation.json 记录本轮使用的原始产物，verification.json 保存适配器的核验结果。
