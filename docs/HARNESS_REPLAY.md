# 科研 Harness 操作与复演

从首页开始研究，在「当前研究与记忆」查看条件、累计计量、任务和近期执行事件。查看单个研究作业的事件可访问 `/api/conversations/<chat_id>/trace?run=<job_id>`。图表、代码、大结果和完整原始观测仍保存在对应研究目录与登记库。通过 `result.read` 展开原始观察，可指定 revision、step、field、row 或 offset。

单次请求的上下文由 ContextAssembler 根据实际序列化后的系统指令、当前问题、活动条件、能力、观察、近期消息和召回内容组装。估算以 UTF-8 字节作保守上界。历史消息及大观察可通过引用展开；遇到供应商明确报告上下文溢出，有限重组一次。会话累计模型额度由 REPROPROOF_SESSION_TOKENS 和 REPROPROOF_SESSION_CALLS 设置。REPROPROOF_CONTEXT_BYTES 单独控制工作窗口。普通回合和研究作业有不同 owner；文献子任务共用父账本，每份阅读另限两次调用并返回登记的事实、出处及未决项。供应商没有返回 usage 时，成本记录会标明估算依据。

### 本机命令

在项目根目录使用现有 Python 环境。以下产生新运行目录的命令需要空目标。首次检出项目可先冻结原题和公开样例，后续直接使用该目录。

```powershell
python scripts/evaluate_conversation_memory.py --freeze --out runs/harness-replay-input
```

仓库随附的 100 年流量序列逐行对应 statsmodels v0.14.4 的公开 Nile 数据，上游注明为公共领域。volume 为阿斯旺年流量，单位为一亿立方米。两份方法笔记沿用项目内的合成教学资料。[公开数据](https://github.com/statsmodels/statsmodels/blob/v0.14.4/statsmodels/datasets/nile/nile.csv) · [来源与授权](https://github.com/statsmodels/statsmodels/blob/v0.14.4/statsmodels/datasets/nile/data.py)

```powershell
python start.py serve --out runs/harness07-acceptance/ship-skill --port 8819
python scripts/demo_harness_maturity.py --select-skill --source runs/harness-replay-input/nile.csv --out runs/harness07-skill-new
python scripts/demo_harness_controls.py --source runs/harness-replay-input/nile.csv --out runs/harness07-controls-new
python scripts/replay_harness_checkpoint.py --source runs/harness-replay-input/nile.csv --out runs/harness07-restart-new
python -m unittest discover -s tests -p test_harness_maturity.py -v
python scripts/validate_clean.py
```

真实评测复用 V6 原来的八组用户消息、样例和判分函数。每组 20 个用户轮，L08 由两个 chat_id 共同完成。把 --tokens 分别设为 128000 和 256000，并使用两个新输出目录。两组调用上限都为 100，单次工作窗口均为 64000 字节保守上界。初始 V6 对照可传入解包的 dc40138 作为 --checkout。运行和独立评分均会实际调用已配置的模型。

```powershell
python scripts/evaluate_harness_maturity.py --suite runs/harness-replay-input --tokens 128000 --out runs/harness07-long-new
python scripts/score_harness_maturity.py --suite runs/harness07-long-new --out runs/harness07-grade-new
```

退出后恢复依循原会话、原请求和原 revision 的已登记动作边界。若发现下一步骤已经启动但还没有受理回执，保留现场并报告原因。科研项目的正式运行依然使用原 Runtime 的幂等提交与评分。
