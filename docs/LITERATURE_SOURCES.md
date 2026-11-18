# 文献发现、抓取与证据范围

新版 `ask` 入口在 LangGraph 的 `discover → fetch → index_documents → retrieve` 节点中调用 `reproproof/papers.py`。文献先经过公开数据库检索、去重和获取，再由 RAG 保存与检索片段。获取到论文不代表已经独立验证其科学结论。

## 三个公开来源

| 来源 | 本项目取得的内容 | 覆盖与限制 |
|---|---|---|
| Europe PMC | `core` 检索结果的题录、摘要；若记录明确标注开放访问且有 PMC ID，则尝试 `fullTextXML` | 以生命科学为主，也包含部分材料与交叉学科论文；不是全部学科的完整目录 |
| arXiv | Atom API 的题录与摘要；尝试同一 arXiv ID 的官方 HTML 正文 | 覆盖物理、数学、计算机等学科；旧论文常没有 HTML；预印本状态不能当作同行评议证明 |
| Crossref | 出版者存入的 DOI 元数据，以及确实提供的摘要 | 跨学科，但有些结果只有题录；本项目不沿任意出版商 URL 抓全文，也不把许可链接当作全文已获取 |

三源请求可并行进行；结果按 DOI 去重，没有 DOI 时按规范化题名和年份去重。合并后用查询词在题名、摘要中的覆盖进行排序。这个排序仅用于候选发现，不评估研究质量、新颖性或正确性。不同版本、预印本与出版版的识别仍有局限。

官方接口说明：

- [Europe PMC RESTful Web Service](https://europepmc.org/RestfulWebService)，以及[同站官方 staging 文档镜像](https://staging.europepmc.org/RestfulWebService)。
- [arXiv API User's Manual](https://info.arxiv.org/help/api/user-manual.html)。客户端对连续 arXiv API 请求至少间隔三秒。
- [Crossref REST API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)。Crossref 文档提醒部分摘要仍受出版者或作者版权约束。

## 全文、摘要、题录分别保存

每篇文献的 `access_level` 只取以下三个值：

| 标签 | 判定方式 | 能够支撑的内容 |
|---|---|---|
| `fulltext` | 实际获取并成功提取 PMC XML 的文章主体，或 arXiv HTML 的 `article` 主体 | 当前提取到的正文段落；仍需核对图表、公式、补充材料和研究适用条件 |
| `abstract` | API 确实返回摘要，但全文没有获取成功 | 摘要实际写明的内容；不能补写正文中的方法或实验细节 |
| `metadata` | 没有可用摘要或正文，`text` 保持空字符串 | 题名、作者、年份、DOI 等题录信息；不进入正文证据检索 |

题录中的 `fulltext_url` 表示候选获取位置，并不代表已获得全文。只有取得并解析正文后才升级到 `fulltext`。HTML 错误页、导航页或没有文章主体的页面不会被标成全文。脚本、样式和导航文本不作为文章正文。

全文获取失败时保留原有摘要，记录错误，不生成替代正文。例如旧 arXiv HTML 的 HTTP 404 会得到 `abstract` 和明确的错误信息，而不是一篇“模型补全的论文”。

## 访问规则与版权信息

网络层只允许审核过的 HTTPS 主机及端点：`www.ebi.ac.uk/europepmc/webservices/rest/`、`export.arxiv.org/api/query`、`arxiv.org/html/` 和 `api.crossref.org/works`。获取地址由来源和经过格式校验的论文 ID 构造；输入记录中的任意 URL 不授予访问权限。程序不跟随重定向、不登录、不绕付费墙，也不携带 DeepSeek 密钥到论文数据库。

单个响应上限为 5 MiB，连接读取超时为 20 秒。XML 内部 DTD、实体声明及含 NUL 的编码被拒绝；正常外部 DTD 声明不会触发外部文件读取。公开论文文本始终按数据处理，不执行论文中的代码或指令。

`license` 记录 API 或正文实际提供的许可内容；无法确定时保留 `null`。能公开阅读不等于可以任意再分发全文。项目保留本地研究副本与来源，不把完整论文自动发布到外部网站。

## 产物、错误与定位

`discover_papers(query, limit=5, providers=...)` 返回 `papers`、`errors`、`requests` 等字段。一个数据源失败不会冒充全网无结果，其他已成功返回的数据源仍可使用。`fetch_paper(paper, dest)` 返回正文及以下追踪字段：

- `text_path`：提取后的 UTF-8 `source.txt`。
- `raw_path`：实际取得的 XML/HTML 文件；没有取得原文响应时为 `null`。
- `content_sha256`：对 `text.encode("utf-8")` 计算的哈希，RAG 用它核对字符偏移和正文一致性。
- `raw_sha256`：对实际响应字节计算的哈希；未取得原文时为 `null`。
- `discovery_url`、`acquired_url`、`retrieved_at`、`fetched_at`：来源位置与获取时间。
- `errors`：具体请求或提取错误，以及当前证据只有摘要/题录的限制。
- `metadata.json`：不重复存储 `text` 的文献信息与获取记录。

研究目录中的 `search-1.json` 等文件记录每轮检索，`papers.json` 保存候选，`documents.json` 保存实际获取结果。`graph-trace.json` 记录图节点与每篇保存事件。逐篇获取降级原因应以 `documents.json` 和对应 `metadata.json` 为准。

**RAG 引用的行号是提取后 `source.txt` 的行号，不是原 PDF 页码。** XML/HTML 提取保存段落顺序，但没有恢复 PDF 的分页、表格几何或公式排版。字符偏移、片段 ID 和哈希证明引用能定位到当前文本，不证明综述推论已经成立。

## 本轮真实联网验收

2026-11-11 使用主题 `thermal conductivity polymer composites`，三源检索均成功，3 次检索请求，总计约 19.77 秒，实际取得五篇材料：

- 一篇 arXiv HTML 全文，80,684 个字符。
- 四篇实际摘要，其中两篇旧 arXiv HTML 返回 HTTP 404，保留摘要并记录降级。
- Europe PMC 开放全文端点另已实际取得 152,873 字节 XML；该独立连通性检查与五篇聚合结果分开计算。

固定实跑索引：

- summary.json（历史运行路径 `runs/source-smoke-4ac9190d0a174a97a49c9584da726ce9/summary.json`）
- discovery.json（历史运行路径 `runs/source-smoke-4ac9190d0a174a97a49c9584da726ce9/discovery.json`）
- fetched.json（历史运行路径 `runs/source-smoke-4ac9190d0a174a97a49c9584da726ce9/fetched.json`）

这些结果用于确认网络获取与标签行为，不保证未来搜索排序、论文数量或服务可用性相同。

## 复跑命令

完整意图识别、联网发现与 RAG 调研入口：

```powershell
cd D:\ResearchAgent\ReproProof-Local-Codex
.venv\Scripts\python.exe start.py ask --question "帮我调研聚合物复合材料导热率及界面热阻相关文献" --provider deepseek --papers 5 --embedding fastembed
```

只验收公开论文获取，不调用模型、不建立向量索引：

```powershell
cd D:\ResearchAgent\ReproProof-Local-Codex
@'
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json, uuid
from reproproof.papers import discover_papers, fetch_paper

out = Path("runs") / ("source-smoke-" + uuid.uuid4().hex)
out.mkdir(parents=True)
found = discover_papers("thermal conductivity polymer composites", 5)
(out / "discovery.json").write_text(json.dumps(found, ensure_ascii=False, indent=2), encoding="utf-8")
with ThreadPoolExecutor(3) as pool:
    documents = list(pool.map(lambda p: fetch_paper(p, out / "papers"), found["papers"]))
(out / "fetched.json").write_text(json.dumps(documents, ensure_ascii=False, indent=2), encoding="utf-8")
print(out.resolve())
print([(p["provider"], p["access_level"], len(p["text"])) for p in documents])
'@ | .venv\Scripts\python.exe -
```

获取模块本身只依赖标准库，也可将最后一行解释器改为 `python -`。不联网的模块测试：

```powershell
python -m unittest discover -s tests -p test_papers.py -v
```

专项测试包含解析、去重、明确降级、公开端点限制、响应大小、XML 实体攻击和 HTML 主体识别；测试中的网络响应替身与上方真实联网记录分别标明。
