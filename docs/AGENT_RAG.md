# 意图识别、LangGraph 与文献 RAG

本轮将自然问题入口实现为真实 LangGraph StateGraph。意图识别复用 DeepSeek 或本地兼容模型的结构化 JSON 分类，并生成英文学术检索词；没有训练专用意图分类模型。现在也支持显式选择TypeSafe托管的Jev作为独立分类器；它只做Choice决策，需要文本查询时再进入prepare_query。配置见 [JEV.md](JEV.md)。离线规则只识别任务动作，明确标记为 offline_rules。

```mermaid
flowchart TD
  Q[自由问题] --> I[结构化意图识别]
  I -->|文献调研| D[多源论文检索]
  D --> F[获取开放全文或摘要]
  F --> C[清洗与精确分块]
  C --> V[本地 embedding 与 SQLite 持久化]
  V --> R[BM25 与向量混合检索]
  R -->|不足两篇且尚有预算| D
  R --> S[证据归纳与跨论文比较]
  S --> J[逐字引文及出处校验]
  J --> O[综述、待检假设、缺口报告]
  I -->|计算实验| P[依据原文生成注册协议]
  P -->|参数与引用齐备| E[执行与独立重放]
  P -->|条件缺失| O
  E --> O
  I -->|已有证据| C
  I -->|意图不明确| O
```

## 启动

```powershell
cd D:\ResearchAgent\ReproProof-Local-Codex
uv venv .venv --python "C:\Program Files\Python310\python.exe"
uv pip sync requirements.lock.txt --python .venv\Scripts\python.exe
.venv\Scripts\python.exe start.py serve
```

已有虚拟环境不必重复创建。只安装到项目 .venv，未改系统 Python 包。锁文件记录实际安装版本。当前 LangGraph 1.2.20、FastEmbed 0.9.1；旧标准库 demo 仍可单独用系统 Python。

网页选择自动模式时，服务端若有 DEEPSEEK_API_KEY 或 DEEPSEEK_APIKEY 就用 DeepSeek，否则用离线基线。密钥只用于服务端鉴权，浏览器只得到“是否配置”。私有本地资料不自动送远端，CLI 可选择本地模型。

## 一句话调研与保存

```powershell
.venv\Scripts\python.exe start.py ask --question "帮我调研 polymer composites thermal conductivity 的相关文献，比较方法和证据缺口" --provider deepseek --papers 5
```

默认最多两轮检索，每轮每来源一次查询，最多保存八条候选。来源为 Europe PMC、arXiv、Crossref；说明见 LITERATURE_SOURCES.md。全文无法访问时保留摘要并记录错误；无正文和摘要的题录不进入科学证据索引。

FastEmbed 在本机 CPU 运行 BAAI/bge-small-en-v1.5，产生 384 维神经向量；模型缓存位于 .cache/embeddings。此模型面向英文，在线意图识别将中文研究主题译为英文查询。中文本地文档可选 --embedding lexical 的中英文词项基线，或后续配置中文/多语言 embedding；不能把当前英文模型宣称为通用跨语言检索。没有把论文发送给第三方 embedding API。

SQLite 保存文档元数据、正文版本、内容哈希、约 1200 字符/150 字符重叠的 chunk、来源字符偏移与提取行号、模型名及向量。相同内容复用，更新保留历史版本。BM25 与 dense cosine 排序通过 RRF 合并；生成仅检索本轮文档 ID，防止混入其他研究资料。排序分数不是证据可信度或科学真值。

## 复用知识库

```powershell
.venv\Scripts\python.exe start.py library-search --query "interfacial thermal resistance" --database runs\literature-live\knowledge\fastembed.sqlite --limit 5
```

此命令从既有 SQLite 读取，不抓取论文、不调用生成模型。结果包含 chunk ID、文献、来源 URL、字符偏移和行号。默认数据库在每个 --out 下的 knowledge/fastembed.sqlite。

## 检查点与失败恢复

每个 agent-* 目录内有 checkpoints.sqlite，真实保存 LangGraph 状态；graph-trace.json 和 progress.json 记录阶段与耗时。中断后可以继续：

```powershell
.venv\Scripts\python.exe start.py resume "实际agent目录"
.venv\Scripts\python.exe start.py resume "实际agent目录" --retry-failed
```

retry-failed 只恢复可安全重试的抓取/索引/检索/综述节点，保留历史失败轨迹及结果备份。已经成功的抓取和入库无需重跑。综述允许最多两次结构/逐字引文修正，记录 synthesis-attempts.json；若仍失败则输出 partial，不用离线文字冒充模型成功。

## 从明确参数生成实验协议

```powershell
.venv\Scripts\python.exe start.py ask --provider deepseek --no-network --embedding lexical --question "请执行线性衰减数值实验：前向欧拉 forward_euler，y0=1，k=1，end_time=1，steps=100。指标 endpoint_absolute_error，absolute_tolerance=0.005，生成协议并独立核验。"
```

参数与主张必须逐字段引用 Q（用户问题）或 S1 等资料的精确行和引文；数据只能用本轮授权来源 ID。候选通过注册 schema 和预检后才执行。缺参数、指标或容差会返回 needs_evidence；未知插件不执行。引用匹配仍不能自动证明所选方法具有科学适用性。

## 报告与证据边界

报告分别列文献发现、跨文献比较、待检假设、后续实验及缺口。claims 每项需可定位的逐字摘录；comparisons 需来自至少两篇不同论文。程序校验引用存在且内容相符，无法保证语义蕴含或论文质量。文献中的实验结果不标为本项目新实验。流程 status=completed 与 scientific_status=pending_verification 分开。

尚不支持付费墙绕过、任意网页全自动抓取、图片/扫描论文 OCR、系统综述级完整召回保证、任意新学科求解器生成。模型预算、有限来源覆盖和检索片段均限制综述结论。模型服务和公开学术API不可用时会保留失败原因。

实现依据：[LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)、[持久化](https://docs.langchain.com/oss/python/langgraph/persistence)、[FastEmbed](https://qdrant.github.io/fastembed/Getting%20Started/)。
