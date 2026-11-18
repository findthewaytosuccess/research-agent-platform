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

去重时，任何稳定标识连通组件内的 DOI、arXiv 基础 ID 或 PMC ID 矛盾都会阻止自动归并，包括通过第三条题录传递形成的冲突。成员保持独立，标记可选布尔值 `identity_conflict`，候选 ID 由完整来源身份确定，原 source ID 和各自 OA 链接仍可追溯；不会因共享 DOI 的候选 ID 碰撞而在后续字典中丢掉另一条。该标记仅表示需核实，不是取得全文或确认某条记录错误的证据。无冲突的互补题录、相同 DOI 和同篇 arXiv 的不同版本仍可正常合并。

`OPENALEX_API_KEY` 通过请求头传送，不放在 `discovery_url`。无 key 的基础查询受共享额度限制。OpenAlex 搜索的 `select` 明确包含 `locations`，可同时解析 best/primary 及其他开放位置；最多检查 100 个位置对象，清洗、去重并排序后最多保存 20 条链接。OpenAlex DOI 查询结果必须带有效 DOI，且规范化后与请求一致；缺失为 `invalid_response`，冲突为 `identity_mismatch`，不采纳该记录中的 OA 地址。

Unpaywall 不是第五个题名搜索源：当 OpenAlex DOI 查询没有可自动获取的正规仓库候选时，包括已经找到出版社人工链接的情况，若配置了自己的真实 `UNPAYWALL_EMAIL`，最多调用一次 `/v2/{doi}` 补充地址，并同样检查返回 DOI。每次 DOI 查询最多一个 OpenAlex 请求和一个 Unpaywall 请求；未配置时记录 `not_configured` 并跳过。官方 `/v2/search` 已于 2026-09-18 退役，本项目不调用该端点。

## 网页搜索与人工入口

配置 `BRAVE_SEARCH_API_KEY` 后，Agent 的 `discover` 节点另查 Brave Web Search。每轮 `search-{round}.json` 中的 `web_search` 对象包含 `status/results/errors/requests`，报告以“网页检索线索”单独呈现标题、URL 和片段。未配置时明确记录网页搜索未执行。

网页片段不作为论文正文进入 RAG，也不计入论文数量。Google Scholar 是可点击的人工检索入口，不作为已完成的自动 API 搜索来源。

报告和文库可展示 `access_options`：出版社原始链接、公开 OA 候选、Google Scholar，以及西安交通大学 WebVPN/图书馆入口。入口的存在不表示用户已登录、学校已订购目标卷期或全文已下载。

## 全文获取顺序与边界

1. 保留既有的 PMC XML 和 arXiv HTML 获取方式。
2. arXiv HTML 不可用或不能建立正文证据时，可尝试同一已确认标识的官方 PDF。明确 HTTP 429 后，本次获取停止该仓库来源的后续请求；arXiv 的 API、HTML 和 PDF 一并阻断。401/403、404、格式错误与身份冲突保留各自失败类型。
3. 先处理搜索结果中的 OA 位置；未取得任何已验证全文且有 DOI 时，允许再作一次有界 DOI/OA 补充查询。初始及补充阶段共享四个自动仓库候选、两次补充仓库尝试的预算，常量不增加。
4. 只有 `_repository_location()` 识别到的 arXiv/PMC 标识能重建官方端点。不同仓库论文的代表位置先于同一论文别名和人工位置排序，避免前四个出版社链接或大量别名遮住合法副本。同一 arXiv 基础标识的不同版本／URL 表示共用一次尝试身份，不借别名重复请求。
5. 其他网站保留为人工 `open_access` 链接。没有任意出版商网页/PDF 爬取、学校自动登录或 Cookie 转移。
6. 用户合法取得的订阅 PDF 可经既有附件或 CLI 本地文件流程导入，并由 local/offline 私有流程处理。

`oa_locations` 元素保存 `url`、`format`、`provider`、`version`、`license`。`pdf` 与 `html` 明确区分；普通落地页不会被标成 PDF。保留安全 HTTPS 链接，拒绝 userinfo、私网字面量和敏感签名/会话参数；候选 URL 自身不授予自动访问权限。

实际下载的内容还需通过格式、正文提取与身份检查。HTML/XML 必须有正向标识匹配；没有可比稳定标识时，使用 NFKC、casefold 后的完整标题词序匹配，至少三个词、合计十二个字母数字字符。标点／大小写／换行差异可规范化，不能用词集合的大部分重叠或重排标题通过验证。HTML 标题可来自 `citation_title` 或 `<article>` 内非导航／表单区域的可信 `<h1>`，所以合法页面不因缺少 `citation_*` 元标签被无条件拒绝。所有明确 ID、版本或标题冲突优先拒绝，标题匹配不能覆盖 DOI/arXiv 冲突。

原始字节上限、哈希、正文充分性、原文与提取文本一致性仍逐项检查。HTTP 200、原文件存在、`fulltext` 预设标签、只有长 `<article>`，以及只有已知摘要而不能确认正文的 PDF，都不足以升级为全文。没有正向身份依据的登录页／错误页退回已有真实摘要或题录。

显式 `resolve_reference("arxiv:…")` 与自动 PDF 路线复用 `_check_arxiv_metadata_identity()`／`_check_pdf_content()`。元数据须匹配请求的基础 ID 和已指定的精确版本；无版本请求固定到元数据返回的版本后再下载。PDF 身份取自首页开头主标题和可识别的主文献标识，不能借正文／参考文献里的目标字符串通过；主标题或主标识明确冲突时拒绝。合法但未打印 arXiv ID 的正文可用严格标题匹配通过；提取版式无法明确身份时，显式路径抛错，自动路径保留真实摘要／题录。通过校验后才保存可引用的原文哈希、下载地址及页行映射。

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

发现阶段的 `fulltext_url` 和 `oa_locations` 仅是候选位置，OpenAlex 搜索适配本身不设置已经获取全文的状态。获取结果只有在正文验证完成后才设置 `fulltext_url`，并使它指向实际 `acquired_url`；获取失败时清空该字段，候选仍可在 `oa_locations/access_options` 中人工查看。

降级时清空无效正文的 `raw_path/raw_sha256/acquired_url`、`pages/line_map/page_map` 及旧 `local_text_path/local_source_path` 等引用，`verified_format` 保持 `null`。最终 `text_path` 和 `content_sha256` 对应重新写出的真实摘要或空题录，不引用失败响应。这个清理只移除结果字段，不删除用户文件或仓库资产；诊断保留失败分类及必要 HTTP 状态，不保存可能包含凭据的原异常文本或完整 URL。

## 网络与许可信息

论文 API/HTML/XML 访问仅使用已审核的 HTTPS 主机和路径。原有公共来源读取上限 5 MiB、超时 20 秒；OpenAlex/Unpaywall 为 5 MiB、15 秒；官方 arXiv PDF 为 12 MiB、25 秒。PDF 解析要求未加密、最多 200 页，提取文本最多 2 MiB。各层不跟随登录/重定向，密钥、联系邮箱和原服务器错误正文不写入用户可见的获取诊断。

标准化论文的一次 `acquire_paper()`，初始 Europe PMC 最多 9 个实际请求，Crossref/OpenAlex 最多 8 个，带有效 ID 的 arXiv 最多 6 个。这里不含前序发现、Brave 或显式标识解析。最坏九次由初始 PMC XML 一次、两个 arXiv 候选各最多元数据／HTML／PDF 三次、DOI/OA API 最多两次构成；初始和 DOI 补充阶段共用仓库预算，已尝试别名和 429 来源不再请求。

显式 arXiv 解析最多请求元数据一次、PDF 一次，元数据身份失败时不下载；共用的纯校验函数不作网络请求。获取成功仍不构成对论文科研论断的验证。

这些请求的客户端超时参数之和最高为 180 秒，**不构成任务的总墙钟硬截止时间**。还可能有网络读取行为、arXiv API 至少三秒节流、锁等待和本地解析耗时。本实现没有循环自动重试或总 deadline；预算分解见 [资源检索说明](RESOURCE_SEARCH.md#54-每篇论文的请求预算与超时)。

XML 内部 DTD、实体声明及含 NUL 的编码被拒绝；外部 DTD 声明不触发外部文件读取。论文内容作为资料处理，不执行其中代码或指令。

`oa_locations[].version/license` 是该候选链接的信息。顶层 `version/license` 只属于实际已验证的正文；尚未取得全文、精确版本无法对应或候选标签冲突时保持 `null`，不借用第一条出版社位置。arXiv 标签需要对应实际取得的精确版本；PMC XML 优先采用已验证响应里的许可。免费可读不等于任意再分发或所有 AI 用途均获许可。学校 VPN 只解决授权访问入口，不自行扩张出版社许可；本版本没有实现 Elsevier API 全文适配，也没有为它添加虚假的可用配置。

## 产物与定位

`discover_papers(query, limit=5, providers=...)` 返回候选、来源错误、请求计数及检索状态。一个来源故障不会抹去其他已成功返回的候选；全部来源失败也不能报告为“成功检索但无结果”。

`fetch_paper(paper, dest)` 的结果及 `metadata.json` 保留：

- `text_path`、`content_sha256`：当前可用证据文本及其哈希；可以是全文、摘要或空题录。
- `raw_path`、`raw_sha256`：仅验证成功的 XML/HTML/PDF 原始响应及其哈希；失败正文引用清空。
- `discovery_url`、`acquired_url`、`retrieved_at`、`fetched_at`：来源位置与时间。
- `errors`、`acquisition`、`access_options`：获取诊断、状态及下一步入口。
- PDF 的 `pages`、`line_map`：在成功解析时保留物理页及提取行的对应关系。

研究目录中的 `search-*.json` 记录论文搜索和独立网页线索，`papers.json` 保存候选，`documents.json` 保存实际可用材料。文库同步保留获取状态与人工入口，并在 JSON 记录／导出中保留经验证的可选 `raw_path/raw_sha256/acquired_url`；没有新增 SQLite 列或迁移，缺少字段的旧记录仍兼容。

文库合并以正文选择为单位维护哈希、路径、provider、URL、public、获取状态、版本和许可：弱输入或未选中的另一份全文不能补填这些副本字段；新正文胜出时随正文更新或清空，不能继承旧副本的版本／许可。历史 `provenance` 继续保留，私有正文不会因补充公开题录而变成公开。

已定位既有记录后，文库 `_identity_conflict()` 在 `_merge()` 前检查双方同时已知的 DOI、arXiv 基础 ID 和 PMC ID；单条匹配也不能绕过检查，冲突通过 `LibraryError` 触发整批数据库事务回滚。`pmcid` 和布尔型 `identity_conflict` 沿用可选 JSON 字段存储和导出，无 schema migration。待核实候选的来源历史仅导入受验证的身份属性，不采信外部 provenance 携带的正文路径、哈希或获取成功声明。

对于旧数据库中的摘要／题录记录，读取／JSON 导出会隐藏遗留的顶层正文版本、许可和 raw 字段，纯读取不回写原 JSON。正常再摄入时清理这些顶层声明，同时保留原内容哈希、摘要路径、公开性和完整来源历史；没有补造任何获取成功状态。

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
python -m unittest discover -s tests -p test_paper_access.py -v
python -m unittest discover -s tests -p test_paper_input_identity_review.py -v
python -m unittest discover -s tests -p test_publication_versions.py -v
python -m unittest discover -s tests -p test_resource_provenance_review.py -v
python -m unittest discover -s tests -p 'test_*_review.py' -v
python -m unittest discover -s tests -p test_resource_integration.py -v
python -m unittest discover -s tests -p test_papers.py -v
python -m unittest discover -s tests -v
~~~

这些测试使用固定响应或测试替身核对解析、身份、访问状态和失败保留，不能证明外部服务当前连通。本次独立审查修复未进行新的真实联网验收；匿名 OpenAlex 曾返回 429，Brave 和 Unpaywall 未使用有效配置完成成功联调。新增能力的最终回归结果以对应 PR 的 CI 为准；真实网络状态、凭据条件与历史 2026-11-11 记录分别说明。维护者的小规模手动 smoke-test 清单见 [资源检索说明](RESOURCE_SEARCH.md#9-本次开发的联网验收边界)。

本轮身份修复使用合成 PDF／元数据并阻断意外外网，真实 OpenAlex／Unpaywall／Brave 仍为 `NOT VERIFIED`。安全测试样例的哈希审查补丁只有获维护者明确批准后才能应用；无授权时保留 `BLOCKED: security review awaiting maintainer approval`，不放宽扫描器或 CI，也不将旧 HEAD 的成功记录充当新 HEAD 的完整验收。
