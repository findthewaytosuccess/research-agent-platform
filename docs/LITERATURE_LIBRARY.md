# 文献整理与持久化文库

`reproproof/library.py` 将已获取的论文或用户明确选择的本地资料整理为 SQLite 文库。它不自行联网抓取，不运行论文代码，也不把阅读状态当成科学核验状态。论文下载与 RAG 检索继续由现有 `papers.py`、`rag.py` 负责。

## 文库内容

每条记录保存：稳定文库 ID、标题、作者、年份、DOI、arXiv ID、URL、提供来源、许可、摘要、正文路径和 SHA-256，以及文库归属、标签、研究笔记、阅读状态和来源历史。

- `access_level`：metadata / abstract / fulltext；表示当前实际持有的证据级别。
- `reading_status`：unread / reading / reviewed；是研究者的整理状态，不能设置为“科学已验证”。
- `metadata_origin`：publication_metadata / local_document；本地文件名仅为显示名称，不据此猜测论文题名、作者或年份。
- `publication_metadata_verified` 始终为 false；资料归档不意味着独立验证出版元数据。
- `public`：公开学术API来源默认 true，本地文件默认 false。加入公开题录不会把此前保留的私有全文变成可发送远程模型的内容。此标记跟随实际保留的证据版本，不是“任何同 DOI 文件都公开”的推断。

同一篇文献可以属于多个文库。返回记录中 `collections` 是完整归属列表，`collection` 是按名称排序的首个归属，保留简单客户端兼容。`update(collection=...)` 添加归属，不删除已有项目。

## 去重与升级

在工作台「文献库」输入关键词、DOI 或 arXiv 编号即可检索并按专题入库。普通调研完成后也可以从「证据」把本轮文献加入文库。

筛选「待补全文」可以集中查看仍缺原文的记录。通过学校图书馆或其他授权来源取得 PDF 后，在对应条目点「补入已取得的 PDF」。工作台核对首页论文身份和正文，保留原有笔记、阅读状态与专题归属。手动补入的文件在本机按私有资料处理。已取得的 PDF 或全文文本可从条目下载。

优先使用规范化 DOI、arXiv ID 去重；arXiv版本后缀如 v1/v2 归到同一篇，但来源历史保留输入记录。标题与年份一致时可作为较弱的关联依据，但两个已知不同DOI不会被强行合并。DOI与arXiv分别指向两条已有记录时会明确报冲突，等待人工处理。

没有年份和正式标识的本地资料按内容或明确来源身份区分，不会仅因两份文件都叫 `report.md` 就合并。重新导入不会清除标签、笔记或阅读状态。证据只能从题录升级到摘要或全文，不会被后来的题录覆盖成较低级别。

如果输入有文本但没有持久化文本路径，库会保存内容哈希命名的 UTF-8 快照。本地含BOM文本和PDF提取文本也会冻结成实际可校验的文本；原文件位置保存在来源历史中。已下载全文原有路径可继续复用，不重复复制全文。

## Python 接口

```python
from pathlib import Path
from reproproof.library import LiteratureLibrary, organize_documents, documents_from_paths

library = LiteratureLibrary(Path("runs/literature-library.sqlite"))

# 直接整理已有抓取结果。
result = organize_documents(
    Path("实际研究目录/documents.json"),
    library.path,
    Path("runs/library-exports"),
    collection="材料导热综述",
)

paper_id = result["ingest"]["paper_ids"][0]
library.update(paper_id, tags=["待复现"], reading_status="reading",
               notes="需要核对数据集划分与评价指标。", collection="复现候选")
rows = library.list(collection="复现候选", query="thermal", tag="待复现")
record = library.get(paper_id)
exports = library.export(Path("runs/library-exports"), collection="复现候选")

# 明确选择的本地资料；不会仅依据文件名猜测出版信息。
local_documents = documents_from_paths([Path("examples/open_question/field_note.md")])
library.ingest(local_documents, collection="本地研究资料")
```

`organize_documents` 接受论文对象列表或现有 `documents.json` 路径，返回入库统计、记录 ID、导出路径、可阅读矩阵路径。它的 `scientific_status` 为 `not_evaluated`。

`update` 仅接受 `tags`、`reading_status`、`notes`、`collection`；不可通过更新接口直接改变DOI、正文来源或公开授权。参数和JSON大小有边界，SQLite查询使用绑定参数。输入文献字段需属于明确白名单，避免未知字段静默进入存储。

## 导出

每次导出到新的 `library-export-<uuid>` 子目录，不覆盖旧导出：

- `references.bib`：BibTeX引用。未知作者、年份、DOI不填写；特殊LaTeX字符进行转义。
- `evidence-matrix.md`：文献证据矩阵，包含证据级别、归属、标签、阅读状态和研究笔记。
- `evidence-matrix.csv`：可用于表格软件，防止标题或笔记被当成公式执行。
- `library.json`：完整记录与来源历史，供进一步处理。

Markdown导出会转义HTML与链接控制字符；论文中的脚本或“执行此命令”等文本始终只是资料。网页显示这些字段时也应使用安全文本/DOM渲染。

## 实跑验收

已对先前真正联网获取的五条材料导热文献进行入库、编辑阅读状态/标签/笔记、多文库归档和四种格式导出，再在新对象中重开SQLite。

- 五条记录保留为 **1篇全文、3篇摘要、1条题录**。
- 同一批资料第二次导入新增数为 **0**，五条均未被重复创建。
- 用户整理笔记和文库归属在重新导入后保留。
- 九项专项测试通过，覆盖强/弱身份去重、证据升级、私有全文授权不扩大、持久化、导出安全、BOM文本快照及非法输入。

实际证据位于 summary.json（历史运行路径 `runs/library-smoke-772b42042d994d8f92522a70cfcf1127/summary.json`），导出示例为 证据矩阵（历史运行路径 `runs/library-smoke-772b42042d994d8f92522a70cfcf1127/library-export-c041e1de14db479f9fc765f3d5b63051/evidence-matrix.md`） 和 BibTeX（历史运行路径 `runs/library-smoke-772b42042d994d8f92522a70cfcf1127/library-export-c041e1de14db479f9fc765f3d5b63051/references.bib`）。

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p test_library.py -v
```
