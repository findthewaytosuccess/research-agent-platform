# 专业任务如何进入原有研究循环

1. Catalog 安装包时校验 research_tasks 声明和种子源码，按版本登记。启用的数值项目能力以 project 类型出现，与普通工具同目录检索。缺 Pi 时仍可查看具体原因。
2. 原研究循环按问题选择工具。专业项目根据数据身份、列绑定、论文、方法包版本和目标生成任务指纹。SQLite 互斥阻止同一项目步骤并发写入。文献任务从论文片段抽取带字面出处的要求；包中转录、论文片段、工程选择及未决项分开保存。
3. Pi 只取得任务所需源码、方法、开发样本；正式训练集和测试特征在冻结后交给 Runtime。测试标签可由单独 private-scoring 数据侧保存。科研项目 worker 输出每个方法的逐行预测。评分器独立读取标签以 Decimal 计算误差，检查覆盖、有限值和输出名称。
4. 生产者模式使用同会话自查。可选独立 Reviewer 在两个节点使用新的模型上下文，检查 fingerprint 对应版本的全部源模块、方法依据和运行事实。需要修订时最多生成两版后继；每次检查与运行保留原版本。交接记录由已有工件依赖关联，正式实验编译为单任务冻结 DAG。
5. 研究步骤有 task-context、task-result、版本化 handoff 文件，以及可重跑的冻结包。执行结束、代码交付、正式核验、研究目标和独立审查分别标记。已受理 Runtime 绑定由幂等键复用。重新打开工作台能读取历史结果；按原预算恢复交接可用能力管理 API 的 resume_task。运行锁、剩余时间、原始输入或包版本不匹配时保留原状态。

程序入口见 [任务交接](../../reproproof/orchestration/tasks.py)、[RPC](../../reproproof/orchestration/pi_rpc.py)、[执行与复算](../../reproproof/orchestration/runtime.py) 和 [恢复](../../reproproof/orchestration/recovery.py)。
