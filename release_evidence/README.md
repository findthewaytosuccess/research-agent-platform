# 修改版验收记录

| 可复查的项目 | 本次结果 | 包内材料 |
| --- | --- | --- |
| 从干净副本运行 | Python 3.12，308 项 Python 测试通过，8 条验收命令退出码均为 0。主图使用 SQLite-sequential。 | [验收回执](acceptance.json) · [完整测试日志](python-tests.log) |
| 原有实验兼容性 | 原包中 6 份冻结实验全部重放成功，其中 2 份仍判为 mismatch。 | [原包实验](../verified_examples/README.md) · [逐项重算结果](acceptance.json) |
| 两轮科研任务 | 先比较两份方法笔记，缺表时等待。补交原始 CSV 后保留两个文献来源，复算出均值口径胜率 2/3、最好值口径胜率 1/3，算例 I1 从胜变负。 | [报告、输入与重放命令](project-demo/README.md) |
| 从网页后端上传附件 | 真实 HTTP 会话两轮提交成功，聊天返回两种胜率和 I1，附件按私有输入处理。配对配置表单的 2 个 JavaScript 测试通过。 | [HTTP 回执](http-result.json) · [表单测试日志](node-tests.log) |
| 反例写入论文 | FT06 最大结束时间为 55。机器 M0 上 J3/op1 与 J2/op3 在 [21, 22] 重叠，导出的正文保留“排程不可行”和证据编号 E1。DOCX 已用 LibreOffice 渲染并核看两页。 | [核验回执](ft06/receipt.json) · [LaTeX 源码](ft06/manuscript.tex) · [Word 文稿](ft06/manuscript.docx) |
| 原版和修改版同题比较 | 8 道合成离线题。原有能力相关的 4 题从 3/4 到 4/4，新增配对计算的 4 题从 0/4 到 4/4。两个版本使用相同数据及评分条件。 | [按题查看输入、判定和轨迹](transfer/README.md) |

这些记录测量离线工作流的行为。没有真实模型调用，也没有对任意论文摘录的语义正确率做人工评分。当前环境未验证原生 LangGraph、GPU 推理、Word/Visio 原生渲染或 LaTeX 编译；浏览器进程受宿主套接字限制，页面点击及视觉验收留给本机运行。项目演示和对照使用的是随包合成资料。部分原始 JSON 保留运行当时的路径，请使用各页的包内相对链接。

要在自己的机器上生成新的记录，在项目根目录运行以下命令。脚本会打印本次输出位置。

```bash
python scripts/demo_research_project.py
python scripts/benchmark_transfer.py
python scripts/validate_clean.py
```

真实模型、原生图后端和网页操作的完整复验步骤见 [本机 Codex 提示词](../CODEX_PROMPT.md)。



本机Windows复验、实际修复、原生LangGraph/Office结果与网页复演步骤见 [本机验收与合并报告](../LOCAL_ACCEPTANCE_REPORT.md)。该记录与包内历史验收分开保存。
