# FT06 留档排程是否可行且工期等于 55

- 任务：jssp-overlap
- 运行：4c9ffbc997f6413ab30bbcc1b5408b0f
- 适配器：jssp_schedule
- 模式：audit（本轮核验已有产物）
- 结论：mismatch
- 核验说明：M0 上 J3/op1 与 J2/op3 重叠。

## 独立核验所得指标

```json
{
  "operations": 36,
  "expected_operations": 36,
  "max_end": 55,
  "conflict_machine": 0,
  "overlap_interval": [
    21,
    22
  ]
}
```

协议见 protocol.json，输入快照映射见 snapshot.json。observation.json 记录本轮使用的原始产物，verification.json 保存适配器的核验结果。
