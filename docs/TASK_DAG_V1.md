# 任务 DAG 规划器 V1

用 `plan-task` 审阅一个研究目标将来需要哪些步骤、哪些步骤可以独立开始、哪些资料还要补齐。提供的问题是唯一输入材料。提到 CSV、附件或 URL 只表示未来工作所需的资料。

```powershell
python start.py plan-task --question "调研相关论文，同时核验已有CSV，最后整理报告" --provider offline --out runs/task-plan-branch-demo
python start.py plan-task --question "帮我做科研" --provider offline --out runs/task-plan-clarify-demo
```

每次使用一个尚不存在的输出目录。成功时 stdout 是一个 JSON 对象，包含 `plan_id, mode, status, execution_allowed, provider, task_count, topological_order, output_dir, plan_json, plan_markdown`。最后三个字段给出绝对路径。可保存的两种状态都退出 0。参数、生成、校验或写入失败时退出 2，诊断在 stderr。

第一条命令中的文献整理和 CSV 核验可以分别开始。任务编号按声明顺序生成。

| 任务 | kind | depends_on | 用途 |
|---|---|---|---|
| T1 | literature_search | [] | 确定候选来源 |
| T2 | evidence_review | [T1] | 基于所选论文整理证据 |
| T3 | independent_verification | [] | 针对已有数据规划复算 |
| T4 | report_writing | [T2,T3] | 两条分支都准备好后汇总 |

第二条命令产生 `needs_clarification` 和一个澄清任务。打开 Markdown 查看要补充的问题，准备好后在新目录重新规划。

## 读取 plan.json

| 字段 | 含义 |
|---|---|
| schema_version、plan_id、created_at | 整数 1、本地生成的 UUID、UTC 生成时间 |
| question | 去首尾空白后的当前问题，1–1600 字符 |
| mode、execution_allowed | 固定为 plan_only 和布尔 false |
| status | 全部是澄清任务时为 needs_clarification，必须列出问题。含其他任务时为 proposed，仍可缺资料 |
| generator | provider、model、strategy。离线为 offline/null/fixed_offline_template，模型模式使用配置模型名和 llm_json |
| tasks | 1–12 个节点，保留声明顺序 |
| topological_order | 依赖顺序。多个节点同时就绪时选原数组中位置最前的节点 |
| open_questions | 未来执行前需要澄清的事项，0–8 条，每条 1–250 字符 |

每个节点包含 `id, kind, title, description, depends_on, expected_outputs, approval_required`。ID 只能取 T1–T12，允许不连续和前向引用。title 为 1–120 字符、description 为 1–500 字符。预期产物 1–5 条，每条 1–140 字符。文本去首尾空白后按 Python len 计数。依赖必须唯一且存在，自依赖和环均报错。

kind 包括 clarify_requirements、literature_search、evidence_review、experiment_design、experiment_execution、independent_verification、scientific_plotting、report_writing、other。只有 experiment_execution 显示未来审批提示 true。**当前仅 Plan-Only；不会自动检索、读论文、执行实验或提供经过科学核验的结论。** Schema 校验保证结构有效，研究方案的适用性和文本真实性由人审阅。

## 离线规则

离线规划使用有限中文动作词和短语。按检索、阅读、设计、运行、核验、绘图、报告组合节点，合并同类动作。报告依赖所有分支末端。已有 CSV 的核验可以独立开始。仅要求报告时，计划会询问撰写依据。

“设计可复现实验”和“规划复现实验”只规划设计。“复现实验”或“规划运行……实验”增加待批的运行及随后独立核验。“不运行实验”排除运行步骤。“暂时不要执行”和“本次只生成计划”限定当前命令，保留明确要求规划的未来运行步骤。检测到相互冲突的范围或无法识别动作时返回澄清计划。离线规则只识别常见短语和连接词，复杂指代、多层否定、任意自由表述和跨语言推断可能需要改写问题或使用模型。

## 模型规划

- `--provider local` 使用项目原有回环接口以及 `LOCAL_BASE_URL`、`LOCAL_MODEL_NAME`。
- `--provider deepseek --allow-remote` 表示同意把本次问题文本发送到 DeepSeek。沿用项目现有的凭据配置。只有问题和静态规划说明进入请求。
- 每次最多一次模型请求，输出预算 4096 tokens，传输超时配置为 35 秒。结果不合法则报错。默认 provider 始终是 offline。

模型只提交 `tasks` 和 `open_questions`。任务草稿只包含上述节点字段中的前六项。其余元数据、状态、排序和权限提示由本地计算。模型接口返回已经解码的对象，解码前的重复 JSON 键不在此层的检查范围内。

## 输出与错误

目录预检发生在模型初始化前。生成和渲染完成后排他创建目标目录，在其中用临时文件发布 plan.json 和 plan.md。两个进程竞争同一目标时仅创建者可以写入。遇到可捕获的写入错误，仅清理本次可识别的文件。若进程被强杀，可能留下不完整目录，下一次应使用新路径。Markdown 中的问题和模型文本作为字面内容展示。

| stderr 代码 | 处理方式 |
|---|---|
| INPUT_INVALID | 检查问题的类型、去空白长度或 API 的 provider |
| REMOTE_NOT_ALLOWED | 仅在同意发送当前问题时指定 --allow-remote |
| MODEL_UNAVAILABLE / MODEL_FAILED | 检查模型配置、连接或 JSON 输出 |
| DRAFT_INVALID / DAG_INVALID | 核查草稿结构、ID、依赖和环 |
| OUTPUT_EXISTS / OUTPUT_IO_ERROR | 检查新目录名称、文件系统和写入权限 |

现有 `ask`、`reproduce --plan-only` 各自沿用原流程。此版本的计划交给人审阅。后续若接入执行器，需要另行设计授权、资料绑定和执行回执。回归入口为 `python -m unittest discover -s tests -p test_task_dag.py -v`。
