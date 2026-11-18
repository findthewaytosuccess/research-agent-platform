# KDD 2026 Research Track · 匿名初稿

本目录对应 2026 年主会研究赛道。初稿使用英语、双栏、双盲评审。正文最多 8 页，参考文献与可选附录随后放入同一份 PDF。正文应足以让审稿人独立判断论文贡献。终稿和其他赛道各有自己的作者指南。[KDD 研究赛道征稿说明](https://kdd2026.kdd.org/research-track-call-for-papers/)

**随包 LaTeX 源版。** 本包实际收录 ACM 的 acmart 官方 CTAN 源码发行包（保留完整原件）。如需立即创建匿名审稿的可写 TeX 文件，可在本包根目录运行 `python prepare_manuscript.py kdd-2026 my-kdd-paper`，并按屏幕提示在含 acmart.ins 的子目录运行 `latex acmart.ins`。该目录下的 kit-manuscript.tex 为本包留出的匿名正文入口。完整的 ACM 示例源代码由 samples/samples.ins 和 samples/samples.dtx 生成；在 samples 子目录运行 `latex samples.ins` 后打开 sigconf.tex，原包附有 samples/sigconf.pdf。[CTAN 的 ACM 发行页](https://ctan.org/pkg/acmart)

**另一种官方分发方式。** 下载并解压 ACM 的 Primary Article Template。在包含 `acmart.cls` 的项目中放入本目录的 `main.tex`，再运行 `latexmk -pdf -halt-on-error main.tex`。也可从官方 `samples/sample-sigconf.tex` 的副本起稿，将文档类设为 `\documentclass[sigconf,anonymous,review]{acmart}`。两种起稿方式均须在定稿前清除占位符，核对 PDF 中的署名、致谢、补充材料和元数据。[ACM 官方模板 ZIP](https://portalparts.acm.org/hippo/latex_templates/acmart-primary.zip)

**Word 起稿。** KDD 的征稿页也接受 ACM Word Interim Template。需要 Word 稿时，在官方双栏 DOCX 的副本里应用其现有样式；匿名审稿时检查修订记录、作者属性和文中身份线索。使用此文件可保留可编辑的段落和表格。[ACM Word Interim Template](https://www.acm.org/binaries/content/assets/publications/word_style/interim-template-style/interim-layout.docx)

`main.tex` 是为本包编写的可编辑起稿骨架。出版方发布的完整示例、排版类和参考文献样式见 ACM 原包。没有该发行包时，也可用已安装相应 acmart 版本及依赖的 TeX 发行版。CCF 目录的简称为 SIGKDD，属于数据库／数据挖掘／内容检索方向的 A 类会议。[CCF 分类目录](https://www.ccf.org.cn/Academic_Evaluation/DM_CS/)
