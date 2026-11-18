# IEEEtran 双栏排版样稿

打开 `paired-ieee.pdf` 可查看基于包内 9 行合成记录排出的 1 页英文短稿。`paired-ieee.tex` 是可编辑源文件。它采用 IEEEtran 的 journal 模式，展示标题、摘要、关键词、双栏正文、编号公式与三线表。署名栏说明数据为演示用途。

**复现。** 在 `originals/IEEEtran.zip` 中找到 `IEEEtran/IEEEtran.cls`，放到 `paired-ieee.tex` 同目录，再运行 `latexmk -pdf -halt-on-error paired-ieee.tex`。需要安装含 pdfLaTeX、amsmath、booktabs 和标准 Times 字体支持的 TeX 发行版。也可在 Overleaf 同一项目上传 `.cls` 和 `.tex`，将该 TeX 文件设为主文件，用 pdfLaTeX 编译。

**核对。** 表 1 对应 `examples/paired-evidence.csv` 的三个算例。以全部三个算例为分母，DF 对 Base 均值严格胜出 2/3，对 Base 最好值严格胜出 1/3。I1 的判断随基准改变，I3 两次均平。真实投稿应依据目标 Transactions 的作者须知补齐稿件。
