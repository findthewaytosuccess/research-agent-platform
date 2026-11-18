# IEEE 与 Elsevier 期刊起稿文件

四个目录内各有可编辑的 `main.tex` 和 `references.bib`。这些稿件骨架由本模板包编写，封装相应的出版社文类。IEEE PES Word 目录内另有用于测试智能体填稿的 DOCX。各出版社原包由 [catalog.json](catalog.json) 指向的官方地址提供。原包实际收录状态见根目录 README 和 catalog.json，随包起稿文件和 Word 测试底稿均标明来源。

| 起稿目录 | 用途 | 官方原件入口 |
| --- | --- | --- |
| [ieee-transactions](ieee-transactions/main.tex) | 标准 IEEEtran journal 类 | IEEEtran.zip 中的 `bare_jrnl.tex`。专刊和特殊文章类型需查 [IEEE 期刊模板选择器](https://template-selector.ieee.org/)。[CTAN 分发包](https://ctan.org/pkg/ieeetran) |
| [elsevier-elsarticle](elsevier-elsarticle/main.tex) | elsarticle 单栏 preprint，数字引用 | `elsarticle-template-num.tex`。CTAN 源版若仅带 `.dtx` 和 `.ins`，可按 [发行说明](https://ctan.org/tex-archive/macros/latex/contrib/elsarticle) 运行 `latex elsarticle.ins`。 |
| [elsevier-cas-sc](elsevier-cas-sc/main.tex) | CAS 单栏，数字引用 | 共享 CAS 发行包中的 `cas-sc-template.tex`。 |
| [elsevier-cas-dc](elsevier-cas-dc/main.tex) | CAS 双栏，数字引用 | 同一发行包中的 `cas-dc-template.tex`。 [Elsevier 下载和指南](https://www.elsevier.com/researcher/author/policies-and-guidelines/latex-instructions) |
| [ieee-pes-word](ieee-pes-word/README.md) | IEEE PES Transactions / OAJPE，Word 2016 v2 | [PES 官方 Word 文件](https://ieee-pes.org/wp-content/uploads/2023/01/pg4-sample-word-template-2.docx) |

安装相应文类及宏包后，在任一 LaTeX 目录运行 `latexmk -pdf main.tex`；也可在同一目录中补齐发行包自带的类、样式、配套文件后导入 Overleaf。切换真实刊物或文章类型时，请复核投稿阶段、匿名要求、篇幅、作者单位、关键词以及参考文献样式。这里没有指定投稿期刊、填写作者身份或编造实验结果。
