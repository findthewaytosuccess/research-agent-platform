# 打开样张，比较版式

| 样张 | 看哪里 | 原件位置 |
| --- | --- | --- |
| [ICML 2026 官方样张](ICML-2026-official-example.pdf) | 第 1 页有双栏、匿名署名、审稿行号和摘要。 | `originals/icml2026.zip` 中的 `example_paper.pdf`，7 页。 |
| [Elsevier CAS 双栏官方样张](Elsevier-CAS-DC-official-example.pdf) | PDF 第 3 页是文章正文首页。前两页依次为图文摘要和 Highlights。 | `originals/els-cas-templates.zip` 中的 `els-cas-templates/cas-dc-sample.pdf`，6 页。 |

这两份 PDF 逐字节取自随包发行文件，可作为模板外观的对照。期刊最终发布版以期刊编辑和排版流程为准。

## Word 原件渲染

[IEEE PES Word 本机预览](IEEE-PES-Word-local-preview.pdf) 是将 [PES 官方 DOCX](../originals/pg4-sample-word-template-2.docx) 在 LibreOffice 中实际打开后导出的 4 页 PDF。可观察第一页题名和摘要、第二页的表格和插图、末页的参考文献与作者简介。编辑时请打开 DOCX。Word 和 LibreOffice 对浮动对象和字体的处理可能造成分页差异。

## 起稿文件的实际编译记录

在每个独立工作目录内加载对应原包，向工作目录复制本包的起稿 TeX，使用 pdfLaTeX 和 latexmk 生成 PDF。elsarticle 与 acmart 均先从发行包附带的安装源生成文类。页数对应刚开始写作的空骨架。

| 自编起稿 | 编译 | 页数 | 核对项 |
| --- | --- | ---: | --- |
| ICML 2026 | 通过 | 1 | 匿名作者和行号 |
| NeurIPS 2026 | 通过 | 8 | 首页加随原包附带的未填写 checklist |
| ACL 2026 | 通过 | 1 | review 模式与 Limitations |
| CVPR 2026 | 通过 | 1 | review 模式与论文号占位 |
| KDD 2026 Research | 通过 | 1 | ACM sigconf、anonymous、review 三个选项 |
| IEEE Transactions | 通过 | 1 | IEEEtran journal 模式 |
| Elsevier elsarticle | 通过 | 1 | preprint 版式 |
| Elsevier CAS 单栏 | 通过 | 1 | 文类、摘要正文与关键词可见 |
| Elsevier CAS 双栏 | 通过 | 1 | 文类、摘要正文与关键词可见 |

本次环境的 ACM 推荐字体包不齐全。部分临时起稿 PDF 使用了 Type 3 字体，两种 CAS 起稿的标题区也产生了盒子宽度提示。已逐页查看这两页并核对文字坐标，标题、关键词与摘要均在页内，页边保留了留白。上方两份对照样张沿用发行方自带 PDF。实际稿件填入后仍需用目标会议或期刊要求的字体与完整工具链构建，重新检查字体嵌入、超出版心、引用、匿名信息与正文页数。
