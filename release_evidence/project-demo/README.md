# 两轮配对比较演示

本次使用离线策略和 SQLite 顺序执行器。两份教学笔记在首轮分别提供“基线均值”和“基线最好值”的原文。两轮都保留了双来源比较。首轮缺少 CSV，第二轮补入数据后，对同一批配对单位独立核算出严格胜率分别为 2/3 和 1/3，算例 I1 的胜负发生改变。

| 内容 | 打开 |
| --- | --- |
| 九项验收结果和运行编号 | [演示回执](demo-result.json) |
| 首轮读到的原文与比较 | [首轮报告](agent-faa3b81913b04c6ab35af8369fa3de42/research.md) · [笔记](agent-faa3b81913b04c6ab35af8369fa3de42/documents.json) · [原文片段](agent-faa3b81913b04c6ab35af8369fa3de42/retrieval.json) · [比较](agent-faa3b81913b04c6ab35af8369fa3de42/synthesis.json) |
| 第二轮任务续接 | [第二轮报告](agent-a32badcd98b942ef9ed17617c03fc12d/research.md) · [项目任务](agent-a32badcd98b942ef9ed17617c03fc12d/project-tasks.json) · [步骤记录](agent-a32badcd98b942ef9ed17617c03fc12d/graph-trace.json) |
| 两种计算口径与逐算例明细 | [计算报告](agent-a32badcd98b942ef9ed17617c03fc12d/experiment/checks/c2287729f113439da27c2601d0813345/report.md) · [完整核验](agent-a32badcd98b942ef9ed17617c03fc12d/experiment/checks/c2287729f113439da27c2601d0813345/verification.json) · [冻结原始表](agent-a32badcd98b942ef9ed17617c03fc12d/experiment/checks/c2287729f113439da27c2601d0813345/snapshots/input-000.csv) |
| 在项目根目录重放冻结产物 | 见下方命令 |

```bash
python -m reproproof replay "release_evidence/project-demo/agent-a32badcd98b942ef9ed17617c03fc12d/experiment/checks/c2287729f113439da27c2601d0813345"
```

上方链接使用包内相对路径。部分原始 JSON 保存了当时进程的绝对工作路径，用于记录来源。从项目根目录使用给出的相对路径即可重新核验。需重新运行两轮交互时可使用 `python scripts/demo_research_project.py --out runs`。
