# 给本地 Codex 的任务

你现在接手已经修改过的 ReproProof 通用计算科研工作台。直接在包含 `start.py` 的解压目录工作。目标是在我的机器上复验这版改动，修复真实出现的兼容问题，交付我能从网页复演的一条科研流程。先读取 README.md、docs/PAIRED_COMPARISON.md、release_evidence/README.md，再检查工作区现有改动。历史交付说明里的机器路径、端口、模型名只属于当时的运行记录。

## 1. 建立基线和环境

记录操作系统、Python、依赖、当前图后端、GPU 和可用的模型服务。先用现有 Python 3.10+ 跑离线演示。如果需要完整环境，在项目自己的 .venv 中按 README 安装依赖。Windows 优先使用 .venv/Scripts/python.exe，WSL/Linux 用 .venv/bin/python。后续命令中的 python 均指实际选定的解释器。保留用户已有改动、实验数据、环境变量和模型权重。

运行下列命令，记录实际输出路径及退出码。

```bash
python scripts/demo_research_project.py
python scripts/benchmark_transfer.py
python -m unittest discover -s tests -v
python scripts/validate_clean.py
```

两轮演示第一轮应保留两份方法材料并等待原始 CSV。第二轮补表后应复用相同来源，得到均值口径 2/3、最好值口径 1/3，点名算例 I1 的胜负改变，且能从最终报告打开独立重放的实验包。新八题为公开的合成回归题。如果我本机保留了一份可确认的旧版本，额外运行 `python scripts/benchmark_transfer.py --baseline-root "<旧版工程根目录>"`，把前后同题结果单列。

## 2. 用本机原生依赖和真实模型复验

完整依赖就绪后，在一个新的输出目录将 REPROPROOF_GRAPH_BACKEND 设为 langgraph，重新运行两轮演示、断点恢复及测试。检查结果中的 graph。若本地模型服务已运行，使用其实际回环地址及模型 ID 设置 LOCAL_BASE_URL、LOCAL_MODEL_NAME，运行以下命令。不要输出任何密钥，不要把我的私有文献或实验数据交给云端。

```bash
python scripts/demo_research_project.py --provider local
python scripts/benchmark_transfer.py --provider local --direct
```

对照条件使用相同原始材料、题目和评分标准。单次直接回答与工具工作流分别记录实际调用次数、token、用时和是否独立核验。若模型不可达或缺少真实 Word、Visio、LaTeX 或字体，把具体依赖与失败步骤单列；其余验收继续。需要检查正文时可先看生成的 Markdown、真实导出的 LaTeX 或 DOCX，区分“生成源码”“编译 PDF”“完成视觉检查”。

## 3. 通过网页走一次真实用户流程

启动 `python start.py serve`，使用终端打印的网址。新建会话，上传两份自有或随包方法说明和 CSV，显式选择本地/离线与资料范围。在配对比较设置中选择真实列名、候选算法 DF、基线 Base、工期越低越好、候选重复 1 次、基线重复 2 次、胜率阈值 0.5。可以使用 examples/project_demo 的方法说明及 examples/paired/scheduling.csv。先只交资料，再补 CSV，确认报告及聊天均保留两种口径、平局分母、改变判断的算例和可追溯证据。再换用 filtering.csv 和该目录下对应协议，记录两种领域任务的结果。

重点验收以下反例。

- FT06 的反例应报告最大结束时间 55、排程不可行、M0 上 J3/op1 与 J2/op3 在 [21, 22] 重叠。检查写作输入、正文和导出成品。
- 卡尔曼误差问题搭配无关材料均值协议、Adam 的 MNIST 请求搭配一维反例配方时，检查错误实验是否被阻止，说明是否对应用户的问题。
- 给出“误差由 2 上升至 3”的原文，检查系统如何处理“误差由 2 降至 1”的陈述。将答案放入陌生论文附录，核查页码和证据。
- 单篇精读、空的扩展搜索、动作预算耗尽和跨轮只沿用第二篇论文时，逐项核对原始资料、判定、原因及保留下来的来源编号。
- 如果存在本地自有资料，确认附件所属会话和数据来源权限正常，失败重试后仍遵循原项目的处理范围。

## 4. 修复与交付

遇到失败，记录最小输入、调用入口、实际与期望输出，定位根因，补针对性回归，然后重跑对应流程和全量测试。保留原验证包和历史回执。适配器的核验状态、重放结果和系统运行状态分别报告。记录任何跳过项及原因。

最后生成一份本机验收记录，给出实际运行命令、真实模型 ID、模型与离线结果的差异、修复文件及验证结果。给我网页复演步骤、可打开的结果报告路径，及仍需我提供的外部条件。
