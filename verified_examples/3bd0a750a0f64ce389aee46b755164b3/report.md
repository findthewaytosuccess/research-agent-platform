# 前向欧拉法的终点误差是否 ≤ 0.005（100 步）

- 任务：ode-pass
- 运行：3bd0a750a0f64ce389aee46b755164b3
- 适配器：ode_decay
- 模式：execute（本轮调用适配器计算）
- 结论：supported
- 核验说明：轨迹符合前向欧拉递推，终点的绝对误差在容限内。

## 独立核验所得指标

```json
{
  "steps": 100,
  "absolute_tolerance": 0.005,
  "endpoint": 0.3660323412732296,
  "analytic_endpoint": 0.36787944117144233,
  "absolute_error": 0.0018470998982127451
}
```

协议见 protocol.json，输入快照映射见 snapshot.json。observation.json 记录本轮使用的原始产物，verification.json 保存适配器的核验结果。
