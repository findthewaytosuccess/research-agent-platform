# 随包的独立运行记录

在 Linux / Python 3.12.14 下用离线模式实际运行。使用同版本代码可以由以下命令复核每份实验。

[通用研究记录](study-56dcc5c094054536bd4c3578beabd23a/research.md) · [结构化汇总](summary.json)

| 案例 | 结论 | 原始报告 | 独立重放命令（包根目录）|
|---|---|---|---|
| ode/pass.json | supported | [报告](3bd0a750a0f64ce389aee46b755164b3/report.md) | `python -m reproproof replay verified_examples/3bd0a750a0f64ce389aee46b755164b3` |
| ode/coarse.json | mismatch | [报告](c7d7b5e9c8b3450e8822de2dd0c4c963/report.md) | `python -m reproproof replay verified_examples/c7d7b5e9c8b3450e8822de2dd0c4c963` |
| table/mean.json | supported | [报告](1c2f48703ce64c429a7e71f5c05a4b43/report.md) | `python -m reproproof replay verified_examples/1c2f48703ce64c429a7e71f5c05a4b43` |
| jssp/pass.json | supported | [报告](a16890f7e01c48e68127f359479d6bde/report.md) | `python -m reproproof replay verified_examples/a16890f7e01c48e68127f359479d6bde` |
| jssp/overlap.json | mismatch | [报告](4c9ffbc997f6413ab30bbcc1b5408b0f/report.md) | `python -m reproproof replay verified_examples/4c9ffbc997f6413ab30bbcc1b5408b0f` |

包含归档排程核验、新执行的 ODE 数值计算和 CSV 核算。开放问题规划使用确定性模板。本次未配置 DeepSeek 密钥或本地 Qwen 服务，真实模型动作轨迹须在使用端生成。
