# Jev 意图识别接入

Jev 是 TypeSafe 的有限选项决策模型。本项目用其官方 Choice 接口从 literature_review、experiment、evidence_review、clarify 等类别中选择用户意图；现新增literature_organize与paper_reproduction。后续全文获取、RAG、检索词生成、综述与协议设计仍使用原有工具及生成模型。

## 当前状态

已实现官方 HTTP 协议适配、CLI/网页选择、LangGraph 集成、概率校验和低确定性澄清、独立耗时记录以及对照评估命令。当前机器未配置 TypeSafe/Jev 密钥，因此 Jev 响应相关测试是明确的协议替身；未实测真实 Jev 准确率或延迟。现有 DeepSeek 密钥不能用于 Jev，程序不会将它发送到 TypeSafe。

## 配置和使用

从 [TypeSafe 控制台](https://console.typesafe.ai/) 获取该服务的密钥，配置 Windows 环境变量 `TYPESAFE_API_KEY`，然后重新启动终端或后端使新进程继承。不要将密钥写进源码、报告或聊天。也支持 `JEV_API_KEY` 别名；若同时设置则 TYPESAFE_API_KEY 优先。历史命名兼容 TYPESAFE_APIKEY/JEV_APIKEY。

默认模型为 `jev-latest`，可通过 `JEV_MODEL` 固定具体版本。日志记录响应的实际模型标识。当前官方模型列表中的稳定版为 jev-1.14.0；使用前以账号模型列表为准。

```powershell
cd D:\ResearchAgent\ReproProof-Local-Codex
.venv\Scripts\python.exe start.py intent --intent-provider jev --question "帮我调研聚合物导热率文献"
.venv\Scripts\python.exe start.py ask --provider deepseek --intent-provider jev --question "帮我调研聚合物导热率文献" --papers 5
.venv\Scripts\python.exe start.py benchmark-intent --provider deepseek --intent-provider model --intent-provider jev
```

网页“意图识别”下拉框可选 Jev。密钥状态只展示布尔值。默认仍用原模型，以免未配置服务造成回归；auto 仅在生成模式为 DeepSeek 且 TypeSafe 密钥存在时选 Jev，local/offline 自动模式保持本地。显式选择 jev 表示用远端 TypeSafe 分类问题，即使后续生成模型选择 local/offline。

## 速度测量应分开

Jev 不生成英文检索词。中文问题的文献分支会进入单独的 prepare_query 节点，由生成模型提取/翻译查询；实验分支不增加此步骤。因此“分类耗时”不等于“完整研究耗时”。route_seconds 记录分类；query_preparation 记录后续改写耗时；论文抓取和综述有自己的图轨迹。

官方发布说明给出70–500毫秒端到端范围，并说明多数测试位于美国西海岸。这是供应商报告，不能据此保证当前机器相同速度。benchmark-intent 固定12条中英任务，包含否定和模糊表达，统计P50/P95、分类准确率、澄清率和错误路由到执行的次数。缺配置整列为未测，不记为零延迟或零准确率；接口错误单独报告。样本很小，不能推断所有科研任务。

当前原 model 分支可能同时生成 query，Jev 分支仅返回类别，所以对照还会标注输出工作量不同；不宣传未经验证的加速倍数。

## 门禁与限制

HTTP仅连接 `https://api.typesafe.ai/v1/systemone`，不跟随重定向；10秒超时、128KB响应上限。发送内容只含问题和固定类别定义，不发送科研源文件或整个RAG库。概率键必须与候选类别完全一致，值有限且在[0,1]，和约为1；choice必须为最高概率类别。usage必须为非负整数。缺密钥、HTTP错误和无效JSON均不静默替换成其他模型。

初始路由门槛为confidence>=0.65、所选概率>=0.65、前两名差>=0.15，未达门槛进入clarify。这些是保守工程初值，尚未通过科研语料校准。官方confidence是由分布集中程度得到的量，n分类为(p_max-1/n)/(1-1/n)；不能把confidence和p_max当成两份独立正确性证据。Jev分类成功也不会绕过实验的参数、来源和独立核验门禁。

实现参考：[API](https://docs.typesafe.ai/api/system-one)、[Choice](https://docs.typesafe.ai/primitives/choice)、[Confidence](https://docs.typesafe.ai/confidence)、[模型](https://docs.typesafe.ai/models)、[速度说明](https://typesafe.ai/blog/introducing-system-one-models-and-jev)。

## 本机验收记录（2026-11-11）

干净副本103项测试通过，6个旧包重放成功。Jev相关响应均为协议替身；真实Jev未调用。

DeepSeek基线12条请求，成功取得分类12条，正确12条，错误执行路由0条，P50=5.755秒。Jev列因未配置密钥全部标未测。此基线包括原分类器的query字段生成，不能直接等同于Jev的纯分类工作量。

对照报告（历史运行路径 `runs/jev-comparison/intent-evaluation-e343be4592644d28ab3844785892e6ce/report.md`） · 最终验收（历史运行路径 `runs/clean-validation-13cac41e00814cb287fafa14566fd15b/acceptance.json`）
