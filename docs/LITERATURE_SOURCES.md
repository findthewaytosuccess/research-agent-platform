# 文献发现、获取与证据范围

`ask` 入口在 `discover → fetch → index_documents → retrieve` 节点中完成论文发现、全文尝试与证据检索。学术来源由 `reproproof/papers.py` 调度，OpenAlex/Unpaywall 适配位于 `scholarly_sources.py`，获取状态与人工入口由 `paper_access.py` 保存。普通使用命令及配置见 [资源检索说明](RESOURCE_SEARCH.md)。

## 当前四个学术来源

| 来源 | 本项目取得的内容 | 覆盖与限制 |
|---|---|---|
| Europe PMC | `core` 检索的题录、摘要；开放且有 PMC ID 时尝试官方 `fullTextXML` | 主要覆盖生命科学和部分交叉研究，不是全学科完整目录 |
| arXiv | Atom API 题录、摘要；官方 HTML，必要时回退官方 PDF | 预印本身份不等同同行评议；PDF 文本解析依赖 pypdf，扫描件仍需 OCR |
| Crossref | 出版者提交的 DOI 元数据和实际提供的摘要 | 有些记录只有题录；DOI 或许可链接不证明已取得全文 |
| OpenAlex | 题录、摘要倒排索引、引用数、OA 地址、版本与许可线索 | key 可选；共享匿名额度不足时会失败，返回的 OA 地址仍是候选 |

各来源可并行检索，按稳定出版标识和保守的元数据匹配去重、合并，并根据题名/摘要与查询的相关程度排序。候选排序不评估研究质量、创新性或科学结论。无法确认身份的版本差异仍需人工核查。

`OPENALEX_API_KEY` 通过请求头传送，不放在 `discovery_url`。无 key 的基础查询受共享额度限制。OpenAlex DOI 查询结果必须带有效 DOI，且规范化后与请求一致；缺失为 `invalid_response`，冲突为 `identity_mismatch`，不采纳该记录中的 OA 地址。

Unpaywall 不是第五个题名搜索源：仅当 DOI 查询仍缺少可用 OA 候选且配置了自己的真实 `UNPAYWALL_EMAIL` 时，调用 `/v2/{doi}` 补充地址；同样检查返回 DOI。未配置时记录 `not_configured` 并跳过。官方 `/v2/search` 已于 2026-09-18 退役，本项目不调用该端点。

## 网页搜索与人工入口

配置 `BRAVE_SEARCH_API_KEY` 后，Agent 的 `discover` 节点另查 Brave Web Search。每轮 `search-{round}.json` 中的 `web_search` 对象包含 `status/results/errors/requests`，报告以“网页检索线索”单独呈现标题、URL 和片段。未配置时明确记录网页搜索未执行。

网页片段不作为论文正文进入 RAG，也不计入论文数量。Google Scholar 是可点击的人工检索入口，不作为已完成的自动 API 搜索来源。

报告和文库可展示 `access_options`：出版社原始链接、公开 OA 候选、Google Scholar，以及西安交通大学 WebVPN/图书馆入口。入口的存在不表示用户已登录、学校已订购目标卷期或全文已下载。

## 全文获取顺序与边界

1. 保留既有的 PMC XML 和 arXiv HTML 获取方式。
2. arXiv HTML 不可用或不能建立正文证据时，可尝试同一已确认标识的官方 PDF；遇到限额或拒绝访问会记录失败，不立即向同一主机反复请求。
3. 对 OpenAlex/Unpaywall 的 OA 候选，仅识别 arXiv/PMC 的官方标识，并据此重建已审核端点；候选最多检查四个，自动尝试最多两个仓库位置。
4. 其他网站保留为人工 `open_access` 链接。没有任意出版商网页/PDF 爬取、学校自动登录或 Cookie 转移。
5. 用户合法取得的订阅 PDF 可经既有附件或 CLI 本地文件流程导入，并由 local/offline 私有流程处理。

`oa_locations` 元素保存 `url`、`format`、`provider`、`version`、`license`。`pdf` 与 `html` 明确区分；普通落地页不会被标成 PDF。保留安全 HTTPS 链接，拒绝 userinfo、私网字面量和敏感签名/会话参数；候选 URL 自身不授予自动访问权限。

实际下载的内容还需通过格式、正文提取与身份检查。HTML 错误页、导航页、与目标论文身份冲突的文档，以及只有已知摘要而不能确认正文的 PDF，不升级为全文。失败后保留原摘要，不生成替代正文。

## 证据层级与获取状态分别保存

`access_level` 表示目前能使用的证据：

| 值 | 判定 | 可支撑的内容 |
|---|---|---|
| `fulltext` | 已实际取得并成功提取、核对正文 | 当前取得的正文；图表、公式、补充材料仍需分别核查 |
| `abstract` | 只有来源实际返回的摘要 | 摘要中明确写明的内容 |
| `metadata` | 没有可用摘要或正文，`text` 为空 | 题名、作者、年份、DOI 等题录，不进入正文证据检索 |

与之并行的 `acquisition` 对象包含：

| 字段 | 用途 |
|---|---|
| `status` | `fulltext_acquired`、`abstract_only`、`metadata_only` 或 `access_failed` |
| `route` | 本次采用的获取路线 |
| `attempts` | 各来源/端点的尝试结果及必要的 HTTP 状态 |
| `verified_format` | 已核实格式：`html`、`xml`、`pdf` 或 `null` |
| `reason` | 当前结果与仍需补充的条件 |

`access_failed` 与“没有 OA 副本”不同；实际可用材料仍看 `access_level`。`candidates_found` 仅表示发现链接。`no_open_access`、`not_found`、`not_configured`、`rate_limited`、`auth_required`、`connection_error`、`invalid_response`、`identity_mismatch` 等尝试状态分别保留，不都压成“没有论文”。

`fulltext_url` 和 `oa_locations` 是候选位置；只有实际正文通过检查，才把 `access_level` 升级。OpenAlex 搜索适配本身不设置已经获取全文的状态。

## 网络与许可信息

论文 API/HTML/XML 访问仅使用已审核的 HTTPS 主机和路径。原有公共来源读取上限 5 MiB、超时 20 秒；OpenAlex/Unpaywall 为 5 MiB、15 秒；官方 arXiv PDF 为 12 MiB、25 秒。PDF 解析要求未加密、最多 200 页，提取文本最多 2 MiB。各层不跟随登录/重定向，密钥、联系邮箱和原服务器错误正文不写入用户可见的获取诊断。

XML 内部 DTD、实体声明及含 NUL 的编码被拒绝；外部 DTD 声明不触发外部文件读取。论文内容作为资料处理，不执行其中代码或指令。

`license` 保存实际返回的许可信息，未知则为 `null`。免费可读不等于任意再分发或所有 AI 用途均获许可。学校 VPN 只解决授权访问入口，不自行扩张出版社许可；本版本没有实现 Elsevier API 全文适配，也没有为它添加虚假的可用配置。

## 产物与定位

`discover_papers(query, limit=5, providers=...)` 返回候选、来源错误、请求计数及检索状态。一个来源故障不会抹去其他已成功返回的候选；全部来源失败也不能报告为“成功检索但无结果”。

`fetch_paper(paper, dest)` 的结果及 `metadata.json` 保留：

- `text_path`、`raw_path`：提取文本及实际获取的 XML/HTML/PDF。
- `content_sha256`、`raw_sha256`：文本和原响应的摘要。
- `discovery_url`、`acquired_url`、`retrieved_at`、`fetched_at`：来源位置与时间。
- `errors`、`acquisition`、`access_options`：获取诊断、状态及下一步入口。
- PDF 的 `pages`、`line_map`：在成功解析时保留物理页及提取行的对应关系。

研究目录中的 `search-*.json` 记录论文搜索和独立网页线索，`papers.json` 保存候选，`documents.json` 保存实际可用材料。文库同步保留获取状态与人工入口；详情以当前运行产物为准。

XML/HTML 引用行号对应 `source.txt`，不是原 PDF 页码。PDF 路线保留页/行映射，但文本提取仍可能损失公式或表格排版。片段 ID、字符偏移和哈希用于定位证据，不能代替科学核验。

## 官方接口与访问说明

- [Europe PMC RESTful Web Service](https://europepmc.org/RestfulWebService)。
- [arXiv API User's Manual](https://info.arxiv.org/help/api/user-manual.html)；既有客户端对连续 API 查询至少间隔三秒。
- [Crossref REST API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)。
- [OpenAlex API](https://help.openalex.org/api/)、[认证与额度](https://help.openalex.org/api/authentication/)、[OA 字段](https://help.openalex.org/data/works/open-access/)。
- [Unpaywall API](https://unpaywall.org/api)、[数据格式](https://unpaywall.org/data-format)。
- [Brave Web Search API](https://api-dashboard.search.brave.com/api-reference/web/search/get)、[认证](https://api-dashboard.search.brave.com/documentation/guides/authentication)。
- [Google Scholar 使用帮助](https://scholar.google.com/intl/us/scholar/help.html)。
- [西安交通大学校园 VPN 官方说明](https://nic.xjtu.edu.cn/xxhjs/jcyyfw/xyVPN.htm)。
- [Elsevier API 权限说明](https://dev.elsevier.com/tecdoc_api_authentication.html)：API key 本身不代表已经具备数据/全文权益。

## 历史联网验收（2026-11-11，原三源版本）

2026-11-11 使用主题 `thermal conductivity polymer composites`，三源检索均成功，3 次检索请求，总计约 19.77 秒，实际取得五篇材料：

- 一篇 arXiv HTML 全文，80,684 个字符。
- 四篇实际摘要，其中两篇旧 arXiv HTML 返回 HTTP 404，保留摘要并记录降级。
- Europe PMC 开放全文端点另已实际取得 152,873 字节 XML；该独立连通性检查与五篇聚合结果分开计算。

固定实跑索引：

- summary.json（历史运行路径 `runs/source-smoke-4ac9190d0a174a97a49c9584da726ce9/summary.json`）
- discovery.json（历史运行路径 `runs/source-smoke-4ac9190d0a174a97a49c9584da726ce9/discovery.json`）
- fetched.json（历史运行路径 `runs/source-smoke-4ac9190d0a174a97a49c9584da726ce9/fetched.json`）

这些结果用于确认网络获取与标签行为，不保证未来搜索排序、论文数量或服务可用性相同。

以上为原三源版本的历史记录，保留原日期、数量和路径。它没有验收后来加入的 OpenAlex、Brave 或通用发现流程的 arXiv PDF 回退，不应当作本次新跑的结果。

## 当前复跑命令

从仓库根目录运行。使用已有虚拟环境解释器替换下面的 `python` 即可；模型配置与私有 PDF 命令见 [RESOURCE_SEARCH.md](RESOURCE_SEARCH.md)。

联网检索但不调用远程模型，也不下载嵌入模型：

~~~bash
python start.py ask --provider offline --intent-provider offline --embedding lexical --papers 5 --max-rounds 1 --question "请调研 thermal conductivity polymer composites，列出证据与获取缺口"
~~~

这里 `offline` 指模型实现；`ask` 的网络开关由 `--no-network` 控制。完全不发起外部检索的示例：

~~~bash
python start.py ask --provider offline --intent-provider offline --embedding lexical --no-network --source-scope selected --source examples/open_question/field_note.md --question "只根据这份材料列出还缺少哪些实验信息"
~~~

不联网的协议/解析测试：

~~~bash
python -m unittest discover -s tests -p test_scholarly_sources.py -v
python -m unittest discover -s tests -p test_papers.py -v
python -m unittest discover -s tests -v
~~~

这些测试使用固定响应或测试替身核对解析、身份、访问状态和失败保留，不能证明外部服务当前连通。本次新增能力的最终回归结果以对应 PR 的 CI 为准；真实网络状态、凭据条件与历史 2026-11-11 记录分别说明。
