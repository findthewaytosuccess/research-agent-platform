# 扩展通用科研工作台

## 新领域与新输入

仅研究新主题时，从 `python start.py research` 开始。可通过 Crossref 搜题录或加载 .md/.txt/.csv/有文本层的 PDF；检索返回稳定行号，报告保存出处与“下一步”和“尚缺信息”。换学科不需改代码。

## 新的可计算主张

1. 先写可检验的协议，明确输入、单位、范围、容差、参照、指标，以及什么结果足以反驳。来源笔记和数据放在案例清单旁边，使用相对路径。若现有 `table_summary` 已能验证所需统计量，写新的 JSON 清单即可。它支持对一个数值列按字符串等值过滤后计算 count/mean/min/max；对缺失、无穷值和空选择会返回不能完成的结果。
2. 全新方法在 `reproproof/adapters/` 实现两个入口。生产函数 `produce(inputs, parameters) -> dict` 输出可读的原始观测。检验函数 `verify(inputs, parameters, claim, observation) -> dict` 返回 status、reason 和 metrics。验证端应针对原始产物及冻结输入另行计算：有解析解就核解析误差，有独立约束就找第一条反例。只读取已授权的输入。
3. 在 `registry.py` 将唯一名字映射到模块与允许的模式。execute 表示在本轮计算，audit 表示在本轮读取和核验已有产物。入口不动态导入用户提交的模块、不执行用户脚本。默认工具在同一 Python 进程运行，适合受信任的内置代码。
4. 提供一个正例和一个有解释力的反例，注明宽容差、舍入、随机性和复现条件。运行 `python -m reproproof run <协议>` 并重放。先检错与接受合法输出，再讨论扩大范围。
5. 在 `capabilities.py` 声明新能力的输入/参数/主张 schema、方法、限制、所需证据与下一实验，并扩展预检支持。候选协议通过 `--case` 进入 `workflow.py` 的通用动作循环；模型可选择 inspect_case/design_experiment/execute/verify，离线基线按证据状态选择。不要在核心写学科关键词路由。更新适配器意味着版本哈希变化，旧包需保留旧适配器或显式迁移；不能悄悄重签旧回执。

## 只有研究设计、还没有插件

研究资料可附一行 `PROPOSED_HYPOTHESIS_JSON: {...}`，仅允许 statement、prediction、falsification、next_experiment 四个非空字符串。示例为 `examples/open_question/kalman_design.md`。离线策略只在工具已返回完整行且未截断后读取该声明；它始终是未检验的方案，不是原文事实，也不授予执行权限。未知条件保留 null。此能力只解决显式方案的复用，不等于通用语言理解。

## 版本与动作预算

研究 plan/trace schema_version=2；原实验 manifest format=1 不变。旧单独 planner 的 schema_version=1 入口保留。`TOOLS` 给出参数类型，dispatcher 限定候选 ID 和已读行号；执行必须预检成功、有假设/设计/证据，并为 verify/report 预留预算。verify 会检查 bundle 完整性并从原始产物独立重算。只有 verification_recomputed=true 的 metrics 进入报告数字。研究总体 pending_verification 与单个子主张 supported/mismatch 分开。

没有注册能力也能取阅资料、形成待检假设、设计实验和停止；源文本不能变成工具指令。新插件应至少测试支持、约束反例、错误输入、预算与重放，并为执行失败保留失败审计。

逐单位配对比较的 CSV 约定、冻结口径和两组跨领域运行命令见 [逐单位配对比较](PAIRED_COMPARISON.md)。
