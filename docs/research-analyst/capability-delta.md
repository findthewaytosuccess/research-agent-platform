# 研究能力差异与对照冻结（2026-11-19）

基线是本机 3004fde3736d6392478c326b2f372a91e819978a，起始分支 feat/research-workflow-runtime-v1，工作区干净。以 git archive 冻结 B0。B0 使用 agent.run_agent 的模型分类、查询准备、RagStore、原有检索缺口判断、synthesize 及原文验证。公开检索有 Europe PMC/arXiv/Crossref/OpenAlex，开放 PDF/XML/HTML 取得和论文身份检查已有实现。给定同一冻结语料时，两组均只在这些资料中检索。

| 已有能力 | 增量 |
|---|---|
| planner.live_client 对接 DeepSeek 或 loopback 模型，支持 JSON、token 用量与超时 | 研究角色共用该客户端，按请求限制开销 |
| papers、paper_input、library、rag、paper_passages、synthesis | 按子问题选正文片段，缺项触发二读；卡片绑定字面证据，比较条件、批判、实验协议和追问版本共用同一状态 |
| task_dag 和 research_runtime，固定输入、worker、产物和引用的 SQLite 登记 | 模型在协调层生成查询和候选顺序；离线 Runtime 接受冻结的检索实验并复算、登记结果 |
| ThreadingHTTPServer、任务池、聊天工作台 | 同一服务的深度研究入口，展示中间进度、比较、候选、实验和出处 |

当前已有 DeepSeek 配置；模型名使用客户端返回值。未配置本地 Qwen、Brave、OpenAlex key 或 Unpaywall 邮箱。没有发现独立的 Model Router 或云端 Worker，因此复用现有 provider 选择。科研效果比较固定输入、模型与预算，保留失败题。人工语义支持和协议质量由独立评阅者判定。
