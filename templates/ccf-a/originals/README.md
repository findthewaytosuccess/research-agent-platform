# 官方原件存放目录

在模板包根目录运行 `python download_official.py`，脚本会逐项获取并核对原始 ZIP 或 DOCX，将文件保存于本目录。成功获取的原件会记录在 `receipts.json`，含来源和 SHA-256。可在浏览器手动下载清单中的文件，按清单中的 filename 命名后运行 `python download_official.py --import-dir "下载目录"`。脚本使用 Python 3.8 或更高版本的标准库。

执行 `python download_official.py --verify-only` 即可离线复核各原件。指定部分模板时可加 `--only 模板来源ID`；两个 Elsevier CAS 版式共用来源 ID `elsevier-cas`。SHA-256 用于识别同一份文件和发现后续变化，第一次下载的来源以官方地址和返回的实际地址为依据。
