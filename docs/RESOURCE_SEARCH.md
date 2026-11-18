# 资源检索、开放全文与学校入口

日常调研从 `python start.py ask` 或 `reproproof.agent.run_agent` 进入。默认检索 Europe PMC、arXiv、Crossref 和 OpenAlex 四个学术来源；可选 Brave 提供单独的网页线索。获得 DOI 和候选位置后，程序在已审核的 PMC/arXiv 路线上尝试正文，并记录实际取得的证据层级。需要学校订阅的资料，通过报告或文库中的人工入口继续处理。

本说明对应当前实现；[文献来源与证据范围](LITERATURE_SOURCES.md) 解释解析、网络限制和定位字段。2026-11-11 的三源运行记录在该文档中保留为历史证据，不能用于证明新增来源已通过本次联网验收。

## 1. 各入口的职责

| 入口 | 当前用途 | 是否自动取得正文 |
|---|---|---|
| Europe PMC、arXiv | 题录与摘要；已知公共仓库标识 | 对符合条件的官方 PMC XML、arXiv HTML/PDF 尝试获取 |
| Crossref | DOI 元数据、实际返回的摘要 | DOI 或许可链接本身不等于正文 |
| OpenAlex | 题录、摘要、引用数，以及 OA 位置、版本和许可线索 | 只有位置能映射到已审核的 arXiv/PMC 端点时才自动尝试 |
| Unpaywall | 按已知 DOI 补充 OA 位置 | 同上；不是题名搜索来源 |
| Brave Web Search | 配置 key 后取得网页标题、URL、片段 | 网页片段不作为论文正文进入 RAG |
| Google Scholar | 按论文信息构造人工检索链接 | 当前没有自动 Scholar 搜索或抓取 |
| 出版社、OA 落地页、西交 WebVPN/图书馆 | 人工查看全文、核查权限或继续查找 | 当前没有学校自动登录、Cookie 转移或任意出版商爬取 |

一个来源失效时，其他成功返回的候选仍可继续处理。全部来源故障与正常搜索但没有结果分别记录；论文数不包括 Brave 网页线索。

## 2. 配置

[.env.example](../.env.example) 只是变量参考，程序不会自动读取 `.env`。应在启动进程或操作系统环境中设置值，然后重新启动服务或命令。请不要把真实 key、学校会话或联系邮箱写进仓库、示例文件或截图。

| 变量 | 是否必需 | 未配置时的行为 |
|---|---|---|
| `OPENALEX_API_KEY` | 可选，推荐为自己的查询配置 | 尝试匿名基础查询；受共享额度限制，可能返回 429 |
| `UNPAYWALL_EMAIL` | 只有启用 Unpaywall DOI 补充时需要 | 跳过 Unpaywall，记录 `not_configured`；其余来源继续 |
| `BRAVE_SEARCH_API_KEY` | 只有启用 Brave 网页搜索时需要 | 网页搜索不执行，报告说明未配置；论文 API 检索继续 |

OpenAlex key 仅放在 `Authorization: Bearer …` 请求头，不进入发现 URL。Brave 使用自己的 `X-Subscription-Token` 请求头；两类 key 不能互换。Unpaywall 要求用户真实联系邮箱，客户端仅将其用于该服务要求的参数，不把它写进获取诊断或人工入口。

没有新增 Elsevier API key 配置，因为本版本没有实现其全文适配。学校订阅、出版社 API 权益与用户持有某个 API key 是不同条件。

模型仍使用原有配置：`offline` 不调用模型服务，`local` 使用配置好的本地兼容服务，`deepseek` 使用已有 DeepSeek 配置。模型选择与论文检索网络开关分别控制。

## 3. CLI 正常调研

以下命令从包含 `start.py` 的项目根目录运行；使用已有虚拟环境的 Python 即可。安装依赖见 [README](../README.md#完整依赖与复跑)。

先检查检索和获取链路，不调用远程模型，也不下载嵌入模型：

~~~bash
python start.py ask --provider offline --intent-provider offline --embedding lexical --papers 5 --max-rounds 1 --question "请调研 distributed blocking flow shop scheduling 的主要方法，区分正文证据、摘要信息与待获取资料"
~~~

这里的 `--provider offline` 指模型实现；论文检索仍允许联网。`--embedding lexical` 使用词项检索。未设置 Brave key 时，网页搜索未执行；其他论文 API 仍会按当前网络和额度条件尝试。

已配置 DeepSeek 且希望模型综合公开文献时：

~~~bash
python start.py ask --provider deepseek --intent-provider model --embedding lexical --papers 5 --max-rounds 1 --question "请调研 distributed blocking flow shop scheduling，按研究问题、方法和证据限制比较文献"
~~~

本地模型可将 `--provider deepseek` 换成 `--provider local`，并使用已有本地模型配置。参数 `--papers` 是候选预算，不是保证取得全文的数量；`--max-rounds 1` 限制当前检索轮数。

`python start.py search` 保留旧版 Crossref 兼容入口，不等于四源调研。四源和可选网页线索在 `ask` / `run_agent` 的 `discover` 流程中使用。

## 4. Python 调用

~~~python
from pathlib import Path
from reproproof.agent import run_agent

result = run_agent(
    "请调研 distributed blocking flow shop scheduling，列出证据与全文获取缺口",
    out=Path("runs"),
    provider="offline",
    intent_provider="offline",
    network=True,
    paper_limit=5,
    embedding="lexical",
    max_rounds=1,
)
print(result)
~~~

`network=True` 允许公共来源检索；`network=False` 关闭外部文献发现。若要完全本地处理材料，同时使用 `provider="offline"` 或已配置的 `"local"`、`intent_provider="offline"` 和 `embedding="lexical"`。`source_scope="selected"` 表示只使用选定材料。

需要直接集成来源适配时，接口为：

~~~python
from reproproof.scholarly_sources import search_openalex, lookup_open_access

papers = search_openalex("distributed scheduling", limit=5)
oa = lookup_open_access("10.1234/your-actual-doi")
# papers: 标准化题录列表；oa: {"locations": [...], "attempts": [...]}
~~~

上面的 DOI 是占位符，必须换为真实 DOI。返回的 OA 位置是候选链接，不能直接当成下载成功。`search_openalex` 的来源故障通过带 `status` 的 `SourceError` 返回；`lookup_open_access` 将正常查询中的来源故障记录进 `attempts`，无效输入 DOI 则抛出 `SourceError`。

## 5. 全文怎样取得

全文获取先使用原有的 PMC XML、arXiv HTML 路线。对已确认的 arXiv 标识，HTML 无法提供可核验正文时，可回退官方 arXiv PDF。遇到同主机限流不会立即反复重试。

搜索结果已有 `oa_locations` 时，获取器复用这些候选；需要按 DOI 补充时先查 OpenAlex。仍无可用位置且已配置真实联系邮箱时，才调用 Unpaywall DOI 查询。两个 DOI 接口都会核对返回的 DOI：缺失/无效为 `invalid_response`，与请求冲突为 `identity_mismatch`，对应位置不会进入后续正文获取。

OA 位置最多检查四个，自动尝试最多两个可识别的 arXiv/PMC 仓库候选。程序从官方标识重建已审核端点，不任意抓取候选 host。其他网站保留为人工链接；安全的 HTTPS 查询参数可保留，含用户凭据、签名令牌、学校会话或私网字面量的位置会被拒绝。

成功获取还必须满足正文格式、提取和论文身份检查。只有 PDF 响应、只有题名、或把已知摘要重复一遍，都不能证明已取得全文。失败时保留已有摘要/题录及失败原因。

`oa_locations` 保存位置的 `format`、`provider`、`version` 和 `license`；成功采用该位置时保留其版本信息。预印本、接收稿和出版社正式版本应按实际标注区分；未知许可不补写推测值。PDF 解析依赖 pypdf，当前不自动对扫描件做 OCR。

## 6. 学校订阅资料的人工流程

1. 在报告或文库的人工入口中打开 [西交 WebVPN](https://webvpn.xjtu.edu.cn/) 或 [图书馆](https://www.lib.xjtu.edu.cn/)，按学校要求完成个人身份认证。
2. 在图书馆数据库导航中进入目标数据库，使用 DOI、题名或作者定位论文，并核查学校订购范围、卷期与可用文件版本。
3. 按该数据库和学校的使用条件取得自己有权使用的 PDF。
4. 在工作台的附件入口上传，或通过 CLI 的 `--paper` 指定本地 PDF，由原有私有资料流程处理。

示例中的路径需要替换为自己的文件：

~~~bash
python start.py ask --provider offline --intent-provider offline --embedding lexical --no-network --source-scope selected --paper "<本地PDF路径>" --question "只精读这份论文，按原文证据梳理研究问题、方法、结果和局限"
~~~

也可使用配置好的 `--provider local`。私有上传流程限定本地处理，不将订阅 PDF 自动交给远程模型。扫描版需要先由用户完成 OCR，再导入可提取的文本或 PDF。

界面中的学校入口标注需要认证；程序没有检查当前登录状态、账号权限、目标数据库订阅或下载资格。学校 VPN 是网络/身份入口，不能直接转换成科研智能体的批量访问许可。具体使用范围仍应以当前学校和出版社规定为准。

## 7. 看懂运行结果

每轮 `search-{round}.json` 同时保留论文检索结果和独立的 `web_search` 对象，后者包含 `status/results/errors/requests`。报告中“网页检索线索”列出网页标题、链接和片段；片段不进入论文正文 RAG，也不计入 `paper_count`。

`documents.json`、单篇 `metadata.json` 和文库记录保存两个互补维度：

| 维度 | 含义 |
|---|---|
| `access_level=fulltext` | 实际获得并核对了可提取正文 |
| `access_level=abstract` | 当前只有真实来源返回的摘要 |
| `access_level=metadata` | 当前只有题录，不能作为正文证据 |
| `acquisition.status=fulltext_acquired` | 本次获取获得了可用正文 |
| `acquisition.status=abstract_only / metadata_only` | 本次保留相应材料层级 |
| `acquisition.status=access_failed` | 获取过程遇到故障；能否仍用已有摘要需另看 `access_level` |

`acquisition` 还保存 `route`、`attempts`、`verified_format` 和 `reason`。`attempts` 的常见含义：

| 状态 | 应如何理解 |
|---|---|
| `candidates_found` | 发现 OA 链接，尚未证明已取得正文 |
| `no_open_access` / `no_open_copy` | 该次查询/路线未给出可用开放副本，不代表整个互联网都没有 |
| `not_found` | 该来源未找到对应记录 |
| `not_configured` | 可选来源缺少配置，本次没有执行 |
| `rate_limited` | 服务返回限流，不能当成正常无结果 |
| `auth_required` / `access_denied` | 认证或访问权限问题，不能当成已经获得订阅权益 |
| `connection_error` | 连接或读取失败 |
| `invalid_response` / `identity_mismatch` | 返回不能验证，或论文身份冲突 |
| `unsupported_host` / `candidate_limit` | 当前自动获取范围/预算不包含此位置 |

`access_options` 保存人工入口，其字段为 `label/url/kind/requires_auth`；`kind` 区分 `scholar`、`publisher`、`open_access` 和 `institutional`。这些链接帮助继续查找材料，不提升当前证据层级。

报告中没有已取得的正文时，不应把元数据、网页片段或检索相关性转述成已核实的论文实验结论。

## 8. 不联网的验证命令

只根据随包材料运行，不请求外部文献：

~~~bash
python start.py ask --provider offline --intent-provider offline --embedding lexical --no-network --source-scope selected --source examples/open_question/field_note.md --question "只根据这份材料列出尚缺的实验信息"
~~~

来源与获取回归使用固定响应和测试替身，不要求真实 key 或学校账号：

~~~bash
python -m unittest discover -s tests -p test_scholarly_sources.py -v
python -m unittest discover -s tests -p test_paper_access.py -v
python -m unittest discover -s tests -p test_papers.py -v
python -m unittest discover -s tests -v
~~~

先运行聚焦测试定位适配问题，再按 PR 的 CI 要求运行完整回归。测试通过只说明相应协议、解析和降级行为符合断言，不能代替真实 API 或学校订阅连通性检查。

## 9. 本次开发的联网验收边界

本次公开探测中的匿名 OpenAlex 请求遇到 HTTP 429，表示当时共享匿名额度不可用；没有据此宣称 OpenAlex 实际搜索成功。Brave 未配置可用 key，网页搜索没有完成真实成功验收。Unpaywall 没有使用用户真实邮箱完成成功的 DOI 联调。也没有登录学校、转移会话或实际下载学校订阅论文。

因此，当前结论是接口与降级路径已实现、真实可用性仍受各服务网络/额度和用户配置影响。新增能力的最终代码回归以对应 PR 的 CI 为准，历史 2026-11-11 三源结果单独保留。配置自己的凭据后，可用上面的低预算正常入口复验，并检查实际生成的搜索、获取状态和正文证据，不必把测试替身的结果当作联网证据。

## 10. 官方依据

- [OpenAlex API](https://help.openalex.org/api/)、[认证](https://help.openalex.org/api/authentication/)、[错误处理](https://help.openalex.org/api/errors/)、[Works OA 字段](https://help.openalex.org/data/works/open-access/)、[Location 字段](https://help.openalex.org/data/locations/)。
- [Unpaywall API](https://unpaywall.org/api)、[数据格式](https://unpaywall.org/data-format)。只使用 DOI lookup；官方 `/v2/search` 已于 2026-09-18 退役。
- [Brave Web Search API](https://api-dashboard.search.brave.com/api-reference/web/search/get)、[认证指南](https://api-dashboard.search.brave.com/documentation/guides/authentication)。
- [Google Scholar 使用帮助](https://scholar.google.com/intl/us/scholar/help.html)。
- [Europe PMC RESTful Web Service](https://europepmc.org/RestfulWebService)、[arXiv API 手册](https://info.arxiv.org/help/api/user-manual.html)、[Crossref REST API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)。
- [西安交通大学校园 VPN 官方说明](https://nic.xjtu.edu.cn/xxhjs/jcyyfw/xyVPN.htm)、[图书馆](https://www.lib.xjtu.edu.cn/)、[WebVPN](https://webvpn.xjtu.edu.cn/)。
- [Elsevier API 认证与权益](https://dev.elsevier.com/tecdoc_api_authentication.html)、[Elsevier 文本与数据挖掘说明](https://www.elsevier.com/about/policies-and-standards/text-and-data-mining/faq)、[IEEE Xplore 使用条件](https://ieeexplore.ieee.org/Xplorehelp/overview-of-ieee-xplore/terms-of-use)。本版本不把学校可读权限自动视为批量抓取、再分发或所有 AI 用途的授权。
