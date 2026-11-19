# Harness 能力对账

审计起点为本机 V6 提交 dc40138。CODEX_04 和 CODEX_06 的设计分别对照实际 SDK、研究循环及聊天入口。对照运行从该提交导出，测试使用独立工作区。

| 能力 | 起点 | 实际位置 | 问题与本轮修改 |
|---|---|---|---|
| 聊天与研究分发、条件版本 | 已实现 | conversation.py、web.py、analyst/service.py | 保留原会话和工作池，补强可确定的状态查询、续接和来源回读 |
| 完整历史、滚动摘要、召回 | 部分实现 | chat_store.py、conversation_store.py | 旧兼容视图保留六条，新入口按实际容量装配；去掉重复历史、已卸载工具大输出 |
| 请求预算与用量 | 部分实现 | analyst/model.py、conversation_budget.py、conversation_meter.py | 缺失 usage 时原实现会把输出上限入账；改为单列实测与估算，并记录窗口构成 |
| 目标循环、工具与技能 | 已实现，部分路径依赖模型反复绑定 | harness/loop.py、catalog.py、mcp_client.py | 对确定的结构化读取复用工具执行和原工件登记，每步依据观察继续；复杂目标保留原模型循环 |
| 独立专业任务 | 已实现 | orchestration/tasks.py、pi_rpc.py | 复用独立文献/代码/审查上下文与父预算；核验真实委派、收回结果与版本 |
| 研究恢复与故障 | 部分实现 | graph_runtime.py、research_runtime、conversation_recovery.py | 复用冻结 DAG、幂等运行和登记工件；验收保留故障与恢复前后状态 |
| 运行可观测性 | 部分实现 | chat-history.sqlite 的 cm_usage、cm_task，研究 progress.json | 将模型调用、条件版本、窗口、用量及工件事件关联到真实研究运行，并在工作台查看 |
