# 本地接口契约

- POST /api/turns 使用原工作台的资料、模型和预算选项，另需 chat_id、32 位十六进制 request_id、question。相同会话重发同一请求返回相同回执；同一 ID 的载荷改变将被拒绝。消息最多 16000 字。初次回复含 action、reply、user_id 和 message_id；研究分发另含 job_id、research_session_id 和 state_version。排队回执与正式结果有各自状态。
- GET /api/conversations/<chat_id>/state 返回当前条目、版本、研究及观察的 revision 与 ref；来源消息可回到原文。POST /api/turns 的 edit 数组支持 add、replace、retract，后两者需带目标 ID，每个变更引用当前消息中的原文。
- GET /api/conversations/<chat_id>/recall?q=... 可用 message、since、until、task 限定。返回原文片段、偏移、角色、时间和历史条目状态。只在所属会话中搜索。滚动摘要按消息序号和状态版本提交，失败或竞争时保留旧游标。
- POST /api/conversation-study 用于明确的深度研究表单或会话绑定。绑定指定旧研究时先验证拥有关系。研究 state、export 可按 revision 打开。result.read 指定 revision、step、field 和可选的一基 row，返回原始登记观察或核对过 SHA 的表格行。
- 控制与任务有不同的 ID。pause_requested/cancel_requested 代表请求刚登记；paused/cancelled 才代表已到执行边界。同一条已完成的正式实验不会因恢复聊天被自动重做。
