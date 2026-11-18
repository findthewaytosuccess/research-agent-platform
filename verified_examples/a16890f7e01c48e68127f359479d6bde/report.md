# FT06 留档排程是否可行且工期等于 55

- 任务：jssp-pass
- 运行：a16890f7e01c48e68127f359479d6bde
- 适配器：jssp_schedule
- 模式：audit（本轮核验已有产物）
- 结论：supported
- 核验说明：记录的标准 JSSP 排程满足约束，重算工期与声明吻合。

## 独立核验所得指标

```json
{
  "operations": 36,
  "expected_operations": 36,
  "max_end": 55,
  "makespan": 55
}
```

协议见 protocol.json，输入快照映射见 snapshot.json。observation.json 记录本轮使用的原始产物，verification.json 保存适配器的核验结果。
