# 科研执行契约与 DeepSeek 复验记录

2026-11-20，本机 Windows，Python 3.10。评测基线为 `65df3d6`，开始开发时本地 `11c9dc5` 的代码树与该基线相同。本轮保留先前的文献链接和分段展示改动。以下 `runs/` 路径均相对项目根目录。实验材料为随包公开资料或明确编写的合成数据。

## 本机运行

在项目根目录执行以下 PowerShell 命令。服务读取已有的 `DEEPSEEK_API_KEY` 或 `DEEPSEEK_APIKEY`。未设置这两个变量时，显式选择 DeepSeek 会返回配置错误。当前工作台沿用原数据库，位于 [127.0.0.1:8820](http://127.0.0.1:8820/)。

```powershell
.\.venv\Scripts\python.exe start.py serve --no-local-models --out runs/study-handoff-public --port 8820
```

`--no-local-models` 仅对本次服务进程生效。公开会话可调用 DeepSeek，私有会话受原有资料范围约束。该模式关闭本地语言模型和视觉模型的配置，研究文库使用 BM25。CPU 数值计算、工作进程和独立评分仍可用。

以下命令为每次复演建立独立目录。

```powershell
$run = "runs/check-" + [guid]::NewGuid().ToString("N")
.\.venv\Scripts\python.exe -X utf8 scripts/demo_condition_repairs.py --provider deepseek --out $run
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p test_research_contract_repairs.py -v
```

## 实际行为

| 复验任务 | 实际结果 | 证据 |
|---|---|---|
| CPU 一元线性回归，前七成训练，以均方根误差报告 | 模型选择 `python.ols`。训练用第 1–14 行，评估用第 15–20 行。独立评分得到 RMSE 1.4142135623730951、MAE 1.0。API 调用 3 次，2,659 tokens，19.08 秒。 | [重启后逐题回执](../runs/repair1120-api-after-restart/acceptance.json) · [研究报告](../runs/repair1120-api-after-restart/deep-research/37cc5cee304b4c1993f4a5f855940a81/rev-2df670e00ba6/research_report.md) |
| 同一输入改为平均绝对百分比误差 | 主指标解析为 MAPE，当前执行器不支持，研究返回 partial。实际评分次数为零，报告保留原因。API 调用 3 次，2,608 tokens，18.74 秒。 | [研究报告](../runs/repair1120-api-after-restart/deep-research/3b2adcd6327f4919964d22e8b5b1c450/rev-568eb7a9c32b/research_report.md) |
| MCP 测量来源 | 旧代码允许 anyOf 包装的内联数组 `[999]` 通过。专项回归检查嵌套、联合和本地引用，拒绝过期版本、错列和错序。正常 Harness 入口把源行 1、2（从零起）的值 11、13 送入本机 MCP 服务，服务实回均值 12。决策模型使用测试替身。 | [宿主绑定](../reproproof/harness/provenance.py) · [真实工具参数断言](../tests/test_research_contract_repairs.py) |
| 只改报告指标 | 在源表、划分、预测参数和计算实现匹配时，从登记的预测工件读取，重新独立评分。保留旧版指标与新评分运行号。早停、模型选择和训练目标的变更，当前适配器会指出相应执行缺口。 | [冻结预测复用条件](../reproproof/harness/runtime.py) · [双版本回归](../tests/test_research_contract_repairs.py) |
| 暂停、恢复、取消、版本隔离 | 公开年流量研究的控制回执先返回 request_accepted，Worker 在执行边界确认。暂停中普通聊天可用，旧研究按 RMSE 完成，后继版本使用 MAE。八项定向检查全部通过。 | [时间顺序](../runs/repair1120-controls-v2/trace.json) · [检查与状态](../runs/repair1120-controls-v2/receipt.json) |
| Pi 预算 | 一次真实 Pi 1.5.2 RPC 通过 DeepSeek 结算，提供方 665 tokens，共享账本占用 665，在途预留归零。未知用量、并发占额和进程退出对账用临时 SQLite 与人工构造的回执验证。软预算无法约束 Pi 内部发起的全部调用；硬预算模式在启动前拦截。 | [实测对账](../runs/repair1120-pi-smoke/acceptance.json) · [预算实现](../reproproof/conversation_budget.py) |
| 给定全文的科学比较 | 两份合成笔记在不同站点给出相反结果。DeepSeek 保留了 North 冬季 24 天的 1.8 对 2.0 K 和 East 夏季 12 天的 3.1 对 2.7 K，将后者识别为反例。共 6 次调用、9,497 tokens。 | [研究报告](../runs/repair1120-given-text/deep-research/97cccbaa018c4f4ea5e1ed21eb067ff6/rev-3fbef68762ea/research_report.md) · [主张核验](../runs/repair1120-given-text/deep-research/97cccbaa018c4f4ea5e1ed21eb067ff6/rev-3fbef68762ea/claim_support.json) |
| OpenAlex 正文 | 已接入 work ID 的 PDF/TEI 路径。使用本地 TEI 字节验证下载接口替身、题录匹配、章节和矩形表格抽取、归档。表格状态保留为 extracted_unverified。本机缺少 OPENALEX_API_KEY，在线正文获取率未测。 | [内容适配器](../reproproof/openalex_content.py) · [获取入口](../reproproof/paper_access.py) · [OpenAlex 官方接口](https://help.openalex.org/access/fulltext/) |

## 同模型小型对照

三组使用 DeepSeek 和同一份预测插件，公开合成表相同，每题上限 8 次调用、32,000 tokens、120 秒。比较对象是预测划分、主指标和不支持条件的处理。脚本保留了第一次尝试的实际协议、指标、模型用量和回答。两题属于同一类预测任务，未进行统计显著性推断。

| 系统 | 两项契约符合数 | 模型调用 | tokens | 两题用时之和 |
|---|---:|---:|---:|---:|
| [冻结版本](../runs/repair1120-comparison-frozen/results.json) | 0/2 | 15 | 16,301 | 94.05 秒 |
| [简洁 ReAct](../runs/repair1120-comparison-react/results.json) | 2/2 | 3 | 1,001 | 19.63 秒 |
| [改进版本](../runs/repair1120-comparison-improved/results.json) | 2/2 | 6 | 4,343 | 39.44 秒 |

两个改进版任务都得到预期结果，简洁 ReAct 在此任务集上也做对了，用量更少。该对照未评开放式假设质量或跨领域泛化。可以用 [对照脚本](../scripts/compare_forecast_contracts.py) 的 `--checkout`、`--arm`、`--out` 指定基线源码树和新的输出目录。

## 长会话与失败记录

原八组各 20 轮均执行完毕。研究侧共 164 次调用、505,855 tokens。按登记版本回查并纳入异步交付的口径为 7/8。原始即时答复口径为 5/8，原程序检查为 6/8。这是开发期间的回归批。L08 没有在任务完成前取得预期控制序列，保留失败。另一次独立、有在途任务的定向控制实跑取得了 Worker 的真实确认。[长会话总表](../runs/repair1120-long-128k/review/summary.json) · [L08 明细](../runs/repair1120-long-128k/review/L08.json)

首次定向控制复演暴露了一个错误。“按更新后的主指标重新评价”曾被当作指定未知指标。修复后继承有效指标并保留原始轨迹。关机前的本地 `deepseek-r1:8b` 复演也发生结构化决策输出截断；本地语言模型的端到端验收未通过。重启后按用户要求切换到 DeepSeek API，跨本地模型确认暂停。[首次控制轨迹](../runs/repair1120-controls/trace.json) · [本地模型首轮回执](../runs/condition-repairs-ollama-v1/acceptance.json)

## 重启后的全量验收

干净副本运行 692 项单测，676 项通过、16 项跳过、0 项失败。全量验收命令退出码 0，六个旧工件完成独立重放。模型协议测试使用替身，DeepSeek 实际联网结果见上方两条重启后回执。[全量验收记录](../runs/repair1120-api-after-restart/clean-validation-5d59fa5b215e40849162fc2889454b4f/acceptance.json) · [单测日志](../runs/repair1120-api-after-restart/clean-validation-5d59fa5b215e40849162fc2889454b4f/tests.stderr.log)

## 复验材料的保存范围

测试程序及本说明随源码提交。`runs/` 下的实验回执、数据库、模型原始用量和报告保存在验收机器上，文中相对路径可在该机器打开。

## 当前验证边界

- CPU 适配器限于注册的一元 OLS。任意科研仓库、GPU 训练、模型选择标准改变后的重新搜索和重训未验收。
- 源表绑定支持登记的列、标量、配对行和指定的均值变换。更复杂的转换与部分 JSON Schema 组合会返回不支持。
- 已验证预测复用和版本回查。相互独立的多条证据支持路径、完整语义失效传播和仅改展示的重绘策略尚未完成系统性验收。
- 目前证据来自定向探针、两题对照和长会话回归。60 题封存确认集、双人匿名评审、Reviewer 与重排消融、真实在线获取基准尚未完成。API 账本记录 tokens；没有据此推算账户实付金额。
