# 资源检索、开放全文与学校入口

日常调研从网页「文献库」、`python start.py ask` 或 `reproproof.agent.run_agent` 进入。默认学术来源为 Europe PMC、arXiv、Crossref 和 OpenAlex，可选 Brave 提供网页线索。程序根据实际取得的内容登记全文、摘要或题录。网页的「联网检索并入库」新建独立研究，把输入的检索词或公开标识交给学术服务，最多收录三篇。普通聊天里的检索结果可在「证据」中存入专题文库。

本说明对应当前实现；[文献来源与证据范围](LITERATURE_SOURCES.md) 解释解析、网络限制和定位字段。2026-11-11 的三源运行记录在该文档中保留为历史证据，不能用于证明新增来源已通过本次联网验收。

## 1. 各入口的职责

| 入口 | 当前用途 | 是否自动取得正文 |
|---|---|---|
| Europe PMC、arXiv | 题录与摘要；已知公共仓库标识 | 对符合条件的官方 PMC XML、arXiv HTML/PDF 尝试获取 |
| Crossref | DOI 元数据、实际返回的摘要、已识别的公开仓库位置 | 可据登记的 ACL Anthology、PMLR、Zenodo 正式 PDF 位置尝试正文 |
| OpenAlex | 题录、摘要、引用数，以及 OA 位置、版本和许可线索 | 自动处理可识别的 arXiv、Europe PMC、ACL Anthology、PMLR 或 Zenodo 公开全文位置 |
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

### 5.1 正文与身份都要验证

全文获取先使用原有的 PMC XML、arXiv HTML 路线。对已确认的 arXiv 标识，HTML 无法提供可核验正文时，可回退官方 arXiv PDF。HTTP 200、文件存在、预置的 `fulltext` 标签和足够长的 `<article>` 均不能单独证明已获得目标论文。

HTML/XML 身份检查必须取得正向匹配：返回的稳定论文标识与所选论文一致；没有可比的稳定标识时，则要求标题明确一致。标题按 NFKC、大小写折叠和词序列规范化，至少包含三个词、合计十二个字母数字字符，并要求完整词序一致。标点、大小写和空白变化可以通过；词序重排或大部分词重叠不能代替匹配。HTML 可以使用 `citation_title`，也可以使用 `<article>` 内、导航／表单等区域之外的可信 `<h1>`，所以缺少 `citation_*` 元标签本身不会导致无条件拒绝。明确的 DOI、arXiv ID、版本或标题冲突一律拒绝，标题匹配不能覆盖标识冲突。

身份通过后仍需满足字节上限、原始响应哈希、真实正文、原始文件与提取文本一致性等检查。只有 PDF 响应、只有题名，或把已知摘要重复一遍，都不能证明已取得全文。PDF 解析依赖 pypdf，当前不自动对扫描件做 OCR。

显式 `arxiv:` 输入与自动 OA 获取共用纯身份校验函数。元数据返回的基础 ID 必须符合请求；指定 `vN` 时还须精确匹配该版本，不符时在下载 PDF 前拒绝。未指定版本时，下载地址固定为本次元数据返回的标识／版本。PDF 身份只取首页开头的主标题和可识别的主文献标识；正文或参考文献里偶然出现目标 DOI/arXiv 字符串不构成匹配。没有打印 arXiv ID 的论文仍可用严格匹配的首页标题通过，但明确的主标题、ID 或版本冲突必须拒绝。版式或提取结果不足以建立身份时，自动路径退回摘要／题录，显式路径抛出结构化错误；两条路径均不发布失败正文的有效引用字段。成功结果继续绑定实际 PDF 字节哈希、页行映射和真实下载地址；正文取得成功不表示其中科研论断已被证实。

### 5.2 OA 候选、补充查询与有限重试

OpenAlex 搜索读取 `locations` 及 best/primary OA 位置，去重并优先保留可识别的公开仓库候选。ACL 与 PMLR 支持从规范论文页定位正式 PDF，Zenodo 支持记录下明确的 PDF 文件链接。其他出版商或仓库的落地页仍可由读者打开。所有新增 PDF 路径共用既有的候选与请求预算。

发现阶段去重检查整个稳定标识连通组件：共享 arXiv ID 不能覆盖 DOI 冲突，共享 DOI 也不能覆盖 arXiv 基础 ID 冲突，间接连接产生的矛盾同样保留为独立候选。这些候选标记可选的 `identity_conflict=true`，使用与完整来源身份绑定的确定性候选 ID，原来源 ID 留在 `provenance`，OA 链接不互相挪用；再次去重不会改变这些 ID 或追加重复历史。该标记表示待人工核实，不判断哪条来源正确，也不是全文验证结论。无冲突的同 DOI、互补题录和同篇 arXiv 不同版本仍按原兼容规则合并。

获取器先复用已有 `oa_locations`。如果这些位置尚未产生任何已验证全文，且论文有有效 DOI，则允许本次获取中进行一次补充 DOI 查询：先查 OpenAlex；未找到可自动获取的仓库位置时，包括只有人工出版社链接的情形，若已配置真实联系邮箱，再最多查一次 Unpaywall。两个 DOI 接口都会核对返回 DOI：缺失／无效为 `invalid_response`，冲突为 `identity_mismatch`，对应回包的候选被拒绝；其他来源的合法候选仍可独立核验。

元数据适配每批最多检查 100 个位置对象，清洗后最多保存 20 条位置；这不是下载预算。自动获取始终只使用 `_repository_location()` 可识别、能从标识符重建官方端点的候选。先考虑不同仓库论文的代表位置，再保留同一论文的 URL／版本别名及人工链接，防止前四条人工链接或大量别名遮住另一份合法仓库副本。

初始候选和 DOI 补充候选共享 `MAX_LOCATIONS=4` 个仓库候选及 `MAX_REPOSITORY_FETCHES=2` 次补充仓库尝试预算，常量未提高；超出部分记录预算限制。同一 arXiv 论文的 `/abs`、`/html`、`/pdf` 地址及不同版本号共用一次尝试身份，不会靠换版本反复获取。某一仓库来源明确返回 HTTP 429 后，本次获取不再请求该来源；arXiv 的 API、HTML、PDF 一并停止，保留限流原因。401/403、404、正常无候选、格式错误与身份冲突仍分别记录。

安全的 HTTPS 查询参数可保留为人工入口，含用户凭据、签名令牌、学校会话或私网字面量的位置会被拒绝。没有任意 URL 抓取，也不会把候选地址的存在当作订阅权限。

### 5.3 副本版本、许可与降级清理

`oa_locations[].version/license` 描述对应候选链接。顶层 `version/license` 只描述实际选中并验证的正文：搜索或仅有摘要／题录时保持未知，不从第一条出版社候选推断。arXiv 版本标签必须能对应实际获取的精确版本；PMC XML 中的许可优先使用这份已验证响应本身的许可。候选标签冲突、来源不对应或没有可靠信息时保留 `None`。

验证失败会退回真实摘要或题录，并清空失败正文的 `raw_path/raw_sha256/acquired_url`、`pages/line_map/page_map`、`fulltext_url` 及旧 `local_text_path/local_source_path` 等正文引用字段。程序为最终可用的摘要／题录重新写 `source.txt` 和 `content_sha256`，不会把失败响应作为 RAG 正文或引用来源。清理的是结果中的引用，不会删除用户原始文件或仓库资产；失败类型以不含完整敏感 URL、原异常内容的诊断分类保留在 `acquisition.attempts`。

文库以所选正文为单位维护内容哈希、路径、来源、公开性、获取状态、版本和许可。弱记录及未选中的另一份全文不会补入该正文缺失的版本或许可；新正文胜出时，相应字段更新或清空，来源历史保留。`raw_path/raw_sha256/acquired_url` 作为受验证的既有可选 JSON 字段保存到文库和 JSON 导出中；没有新增数据库列，缺少这些字段的旧记录仍可读取。

文库即使只匹配到一条既有记录，也会在正文合并前核对双方同时非空的 DOI、arXiv 基础 ID 和可用 PMC ID。冲突抛出 `LibraryError`，整批数据库事务回滚，既有正文、哈希、公开性、版本、许可、来源历史和笔记不更新。PMC ID 作为格式验证后的可选 JSON 字段保存，不新增索引列或迁移。`identity_conflict` 只接受布尔值，可随题录归档和导出；发现阶段携带的 provenance 只保留经验证的身份字段，不把其中的路径、哈希或全文声明导入为可信正文。

旧版本已经保存的摘要／题录记录，如果仍带有正文版本、许可或 raw 引用，读取和 JSON 导出时会将这些顶层副本字段呈现为未知。纯读取不回写数据库；后续正常合并才清理相应顶层字段。原 `content_sha256`、摘要快照路径、公开性和历史 `provenance` 不会被改写为新的验证结论。

### 5.4 每篇论文的请求预算与超时

下面是标准化论文输入一次 `acquire_paper()` 的最坏实际 HTTP 请求数，不包含前序四源发现、Brave 搜索或显式 DOI／arXiv 标识解析；成功或限流通常使实际数量更少。

| 初始论文来源 | 最大请求数 | 构成 |
|---|---:|---|
| Europe PMC | 9 | 初次 XML 1 次；两个 arXiv 补充候选各最多元数据、HTML、PDF 三次；OpenAlex／Unpaywall 合计最多 2 次 |
| Crossref／OpenAlex | 8 | 初始仅元数据不发正文请求；两个补充仓库候选各最多 3 次；DOI/OA 查询最多 2 次 |
| arXiv（有效 arXiv ID） | 6 | 初次 HTML、PDF 最多 2 次；两个补充仓库候选至多各 1 次，其他 arXiv ID 在元数据身份检查时即被拒绝；DOI/OA 查询最多 2 次 |

显式 `arxiv:` 解析独立使用最多一次元数据查询和一次 PDF 请求；元数据身份冲突时不发送后者。共享校验函数只处理已收到的数据，不增加网络请求。

| 网络路径 | HTTP 客户端超时参数 | 响应字节上限 |
|---|---:|---:|
| OpenAlex／Unpaywall | 15 秒 | 5 MiB |
| 原有论文元数据 API、HTML、XML | 20 秒 | 5 MiB |
| 已识别的公开仓库 PDF | 25 秒 | 12 MiB |

PDF 还限制为未加密、最多 200 页、提取文本最多 2 MiB。九次请求路径的单次超时参数之和为 `20 + 2 × (20 + 20 + 25) + 2 × 15 = 180` 秒，**这不是整个获取任务的硬截止时间**。实际耗时还受连接／读取行为、arXiv API 至少三秒的节流、并发锁等待及本地解析影响；本实现没有额外的总墙钟 deadline。没有循环重试、递归 DOI 查询或登录／重定向跟随。

## 6. 学校订阅资料的人工流程

1. 在报告或文库的人工入口中打开 [西交 WebVPN](https://webvpn.xjtu.edu.cn/) 或 [图书馆](https://www.lib.xjtu.edu.cn/)，按学校要求完成个人身份认证。
2. 在图书馆数据库导航中进入目标数据库，使用 DOI、题名或作者定位论文，并核查学校订购范围、卷期与可用文件版本。
3. 按该数据库和学校的使用条件取得自己有权使用的 PDF。
4. 在「文献库 → 全文状态 → 待补全文」找到原条目，点击「补入已取得的 PDF」。工作台核对首页题名或出版标识，检查正文并保存带页码、行号的文本。归档使用原条目 ID，保留笔记、标签和专题。用户导入的 PDF 仅供本地或离线阅读。无法匹配的文件保留原题录状态，也可通过普通附件单独阅读。
5. 在已有全文的条目点击「下载 PDF 原文」或「下载全文文本」。返回文件前会再次核对内容哈希。公共检索遇到限流或连接失败时，记录保留当次来源状态，学校订阅范围仍以读者登录后看到的结果为准。[西安交通大学网信中心的校外访问说明](https://nic.xjtu.edu.cn/xxhjs/jcyyfw/xyVPN.htm)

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
python -m unittest discover -s tests -p test_paper_input_identity_review.py -v
python -m unittest discover -s tests -p test_publication_versions.py -v
python -m unittest discover -s tests -p test_resource_provenance_review.py -v
python -m unittest discover -s tests -p 'test_*_review.py' -v
python -m unittest discover -s tests -p test_resource_integration.py -v
python -m unittest discover -s tests -p test_papers.py -v
python -m unittest discover -s tests -p test_web_search.py -v
python -m unittest discover -s tests -v
~~~

先运行聚焦测试定位适配问题，再按 PR 的 CI 要求运行完整回归。测试通过只说明相应协议、解析和降级行为符合断言，不能代替真实 API 或学校订阅连通性检查。

合成负向测试命中安全扫描时，应逐项核对当前／历史文件字节和精确 SHA-256，提供最小审查补丁。没有维护者对具体规则与哈希的明确授权，不修改 `.github/security-review.json`、扫描器或 CI；门禁仍阻塞时标记 `BLOCKED: security review awaiting maintainer approval`。功能回归通过不能替代最新 HEAD 的完整 CI 结果。

## 9. 本次开发的联网验收边界

本次公开探测中的匿名 OpenAlex 请求遇到 HTTP 429，表示当时共享匿名额度不可用；没有据此宣称 OpenAlex 实际搜索成功。Brave 未配置可用 key，网页搜索没有完成真实成功验收。Unpaywall 没有使用用户真实邮箱完成成功的 DOI 联调。也没有登录学校、转移会话或实际下载学校订阅论文。

因此，当前结论是接口与降级路径已实现、真实可用性仍受各服务网络/额度和用户配置影响。新增能力的最终代码回归以对应 PR 的 CI 为准，历史 2026-11-11 三源结果单独保留。配置自己的凭据后，可用上面的低预算正常入口复验，并检查实际生成的搜索、获取状态和正文证据，不必把测试替身的结果当作联网证据。

本次独立审查修复只使用确定性的合成 HTML/XML/PDF 和 API 响应替身；新增真实联网功能仍标记为“未验证”。维护者可在自己的环境做少量 smoke-test，每项使用一个已知公开论文或一个查询，并记录实际结果：

1. 使用自己的 OpenAlex 配置进行一次题名查询，核对返回的多个 OA 位置、DOI 和版本；若出现 429 或认证失败，按实际状态记录。
2. 选择有出版社落地页及已知正规仓库副本的 DOI，配置自己的 Unpaywall 邮箱后运行一次低预算 `ask`，检查 `attempts`、`requests` 和成功正文的 `acquired_url/raw_sha256/version/license`；无全文时检查失败引用字段已清除。
3. 配置 Brave key 做一次网页查询，检查线索单独展示，未进入论文正文；学校访问继续由用户在浏览器人工核验，取得的文件经私有本地流程导入。

## 10. 官方依据

- [OpenAlex API](https://help.openalex.org/api/)、[认证](https://help.openalex.org/api/authentication/)、[错误处理](https://help.openalex.org/api/errors/)、[Works OA 字段](https://help.openalex.org/data/works/open-access/)、[Location 字段](https://help.openalex.org/data/locations/)。
- [Unpaywall API](https://unpaywall.org/api)、[数据格式](https://unpaywall.org/data-format)。只使用 DOI lookup；官方 `/v2/search` 已于 2026-09-18 退役。
- [Brave Web Search API](https://api-dashboard.search.brave.com/api-reference/web/search/get)、[认证指南](https://api-dashboard.search.brave.com/documentation/guides/authentication)。
- [Google Scholar 使用帮助](https://scholar.google.com/intl/us/scholar/help.html)。
- [Europe PMC RESTful Web Service](https://europepmc.org/RestfulWebService)、[arXiv API 手册](https://info.arxiv.org/help/api/user-manual.html)、[Crossref REST API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)。
- [西安交通大学校园 VPN 官方说明](https://nic.xjtu.edu.cn/xxhjs/jcyyfw/xyVPN.htm)、[图书馆](https://www.lib.xjtu.edu.cn/)、[WebVPN](https://webvpn.xjtu.edu.cn/)。
- [Elsevier API 认证与权益](https://dev.elsevier.com/tecdoc_api_authentication.html)、[Elsevier 文本与数据挖掘说明](https://www.elsevier.com/about/policies-and-standards/text-and-data-mining/faq)、[IEEE Xplore 使用条件](https://ieeexplore.ieee.org/Xplorehelp/overview-of-ieee-xplore/terms-of-use)。本版本不把学校可读权限自动视为批量抓取、再分发或所有 AI 用途的授权。
