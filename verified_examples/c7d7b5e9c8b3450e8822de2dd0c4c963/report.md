# 前向欧拉法的终点误差是否 ≤ 0.005（4 步）

- 任务：ode-coarse
- 运行：c7d7b5e9c8b3450e8822de2dd0c4c963
- 适配器：ode_decay
- 模式：execute（本轮调用适配器计算）
- 结论：mismatch
- 核验说明：实际运行的终点误差超过预设容限。

## 独立核验所得指标

```json
{
  "steps": 4,
  "absolute_tolerance": 0.005,
  "endpoint": 0.31640625,
  "analytic_endpoint": 0.36787944117144233,
  "absolute_error": 0.051473191171442334
}
```

协议见 protocol.json，输入快照映射见 snapshot.json。observation.json 记录本轮使用的原始产物，verification.json 保存适配器的核验结果。
