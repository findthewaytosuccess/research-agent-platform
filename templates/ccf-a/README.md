# 科研智能体论文模板包

5 个 CCF A 类会议的 2026 年主会模板，以及 IEEE Transactions、IEEE PES 和 Elsevier 期刊模板。下表收录 10 个“版式 × 输出格式”选择项。核对日期为 2026 年 11 月 13 日。

## 先看版面效果

[IEEE Transactions 双栏样稿](examples/paired-preview/paired-ieee.pdf)使用包内合成数据，提供[同一份稿件的可编辑 TeX](examples/paired-preview/paired-ieee.tex)。会议和期刊的完整版面可打开[ICML 2026 官方样稿](previews/ICML-2026-official-example.pdf)和[Elsevier CAS 双栏官方样稿](previews/Elsevier-CAS-DC-official-example.pdf)。编译结果和软件依赖列在[排版实测记录](previews/README.md)。

## 给 Codex 与客户端

1. 将本目录解压到电脑。用 Codex 打开已有的 ReproProof 科研智能体工程，让它也能读取这个解压目录。把 [01-Codex.txt](prompts/01-Codex.txt) 全文复制给 Codex。它会看到已收录原件、可编辑骨架和验收材料，从平台的实际写作与导出入口完成接入。
2. 接入以后，在科研智能体客户端上传 [paired-evidence.csv](examples/paired-evidence.csv) 与 [evidence-notes.md](examples/evidence-notes.md)。打开 [02-Client.txt](prompts/02-Client.txt)，先发送第 1 条新建 IEEE 稿件，再在同一对话发送第 2 条切到 ACL 匿名版。第 3 条验证 Word，第 4 条可替换成自己的课题和附件；第 5 条可在同一会话切到 Elsevier CAS 双栏。
3. 用 [expected.md](examples/expected.md) 核对数字及换模板前后的内容。测试时将这份对照表留在本地。

## 模板索引

此次 ZIP 实际收录 **9/9 份独立上游原件**。两个 Elsevier CAS 版式共享一份发行包。点击表中的文件名即可打开随包原件。包内的 conferences/ 与 journals/ 另有为智能体编写的可编辑骨架，供字段映射、回归测试和写作使用。机器可读清单见 [catalog.json](catalog.json)。

| 目标 | 格式 | 模板 ID | 上游原件 | 原件中的起稿文件 |
| --- | --- | --- | --- | --- |
| NeurIPS 2026 主会 | LaTeX | `neurips-2026` | [Formatting_Instructions_For_NeurIPS_2026.zip](originals/Formatting_Instructions_For_NeurIPS_2026.zip) | `neurips_2026.tex` |
| ICML 2026 主会 | LaTeX | `icml-2026` | [icml2026.zip](originals/icml2026.zip) | `example_paper.tex` |
| ACL 2026 主会／ARR | LaTeX | `acl-2026` | [acl-style-files-master.zip](originals/acl-style-files-master.zip) | `acl_latex.tex` |
| CVPR 2026 主会 | LaTeX | `cvpr-2026` | [cvpr-author-kit-2026.zip](originals/cvpr-author-kit-2026.zip) | `main.tex` |
| KDD 2026 Research Track | LaTeX | `kdd-2026` | [acmart.zip](originals/acmart.zip) | `kit-manuscript.tex`（初始化后） |
| IEEE Transactions 通用期刊 | LaTeX | `ieee-transactions` | [IEEEtran.zip](originals/IEEEtran.zip) | `bare_jrnl.tex` |
| Elsevier elsarticle | LaTeX | `elsevier-elsarticle` | [elsarticle.zip](originals/elsarticle.zip) | `elsarticle-template-num.tex` |
| Elsevier CAS 单栏 | LaTeX | `elsevier-cas-sc` | [els-cas-templates.zip](originals/els-cas-templates.zip) | `cas-sc-template.tex` |
| Elsevier CAS 双栏 | LaTeX | `elsevier-cas-dc` | [els-cas-templates.zip](originals/els-cas-templates.zip) | `cas-dc-template.tex` |
| IEEE PES Transactions / OAJPE | Word | `ieee-pes-word` | [pg4-sample-word-template-2.docx](originals/pg4-sample-word-template-2.docx) | `pg4-sample-word-template-2.docx` |

KDD 的 ACM 官方 CTAN 源版以 acmart.ins 生成文类，随包匿名起稿文件为 [main.tex](conferences/kdd-2026/main.tex)，执行 prepare_manuscript.py 后可从 kit-manuscript.tex 编辑。[KDD 参考说明与可选 Word 官方入口](conferences/kdd-2026/README.md)

NeurIPS、ICML、ACL 和 CVPR 在 CCF 推荐目录的人工智能方向，SIGKDD 在数据库／数据挖掘／内容检索方向。会议项对应所列年份和赛道，后续届次应核对当年征稿页。ICML、CVPR 和 KDD 初审正文最多 8 页，NeurIPS 最多 9 页，ACL 长文／短文分别为 8／4 页。CCF 对会议论文的目录口径限正式发表的 Full / Regular Paper，ACL 短文、Findings 等不在此范围。[CCF 第七版说明](https://www.ccf.org.cn/Academic_Evaluation/By_category/2026-03-31/870181.shtml)

附录、参考文献、检查表和匿名稿要求因会议而异，各目录 README 附有当届说明。[CCF 人工智能目录](https://www.ccf.org.cn/Academic_Evaluation/AI/) · [CCF 数据库等方向目录](https://www.ccf.org.cn/Academic_Evaluation/DM_CS/)

IEEE Transactions 的通用期刊 LaTeX 版式和 IEEE PES 的 Word 底稿各有适用范围。选择具体期刊后仍需核对该刊的 article type 和投稿阶段。Elsevier 部分包含 elsarticle 数字引用初稿、CAS 单栏及 CAS 双栏；具体期刊的 Guide for Authors 决定使用哪一套。[IEEE 模板选择器](https://template-selector.ieee.org/) · [Elsevier LaTeX 指南](https://www.elsevier.com/researcher/author/policies-and-guidelines/latex-instructions)

想看 Word 排版，可打开 [IEEE PES 官方 Word 模板的四页渲染预览](previews/IEEE-PES-Word-local-preview.pdf)。

## 直接在官方模板上写

可直接解压选中的官方 ZIP，打开上表所列 TeX 示例，另存为自己的稿件；Word 原件可直接另存并编辑。保留原件附带的宏包、文献样式、图件和许可。创建匿名评审稿时请按各会议说明启用 review/anonymous 选项，并替换演示内容。

也可在本目录运行以下命令。工具只用 Python 3.8+ 标准库。命令会在新目录中准备文件并打印准确入口。Windows 上的 `python` 也可换为 `py -3`。

```sh
python prepare_manuscript.py icml-2026 my-icml-paper
python prepare_manuscript.py cvpr-2026 my-cvpr-paper --starter
python prepare_manuscript.py ieee-pes-word my-pes-word
```

第一和第三行复制上游示例或 DOCX。第二行同时保留官方文件，并在上游主文件旁创建本包的可填骨架。需要使用模板内的 class 或 style 时，请在上游说明指定的目录编译；若示例位于子目录，上级目录的类和样式也可能需要安装到 TeX 搜索路径。缺 TeX 或对应字体／宏包时，可先拿工作副本编辑，用匹配的 TeX 环境生成 PDF。此处 elsarticle 原包分发的是类的源文件。进入含有 elsarticle.ins 的子目录，先运行 `latex elsarticle.ins` 生成 elsarticle.cls，再运行 `latexmk -pdf 文件名.tex`。Word 自制测试底稿仅用于验证锚点功能；选择 PES 时应使用上表的官方 DOCX。

## 复查或补齐原件

```sh
python download_official.py --verify-only
python download_official.py
python download_official.py --only elsevier-cas
python download_official.py --import-dir "Downloads"
```

第 1 行离线逐项校验 ZIP/DOCX 成员、CRC 和已记录的 SHA-256。第 2 行会获取当前目录缺少的原件。第 3 行只处理 CAS 的共享原包。也可用浏览器从清单的官方地址下载并按 filename 命名，把最后一行的 Downloads 换成下载目录进行导入。若跨年份换用新模板，请单独建立版本记录。保留原件可按散列复现所用版本。
