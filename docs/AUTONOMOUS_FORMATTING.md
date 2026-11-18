# 平台运行时排版 skill

平台已接入“选定文稿 → 读取注册 skill → 制定受约束计划 → 检查原稿 → 选择排版工具 → 机器检查 → 有限修复 → 返回附件”的执行流程。这里的 skill 是任务运行时真正读取的项目文件，不是只给 Codex 使用的一段提示词。

当前注册一个技能 `research-paper-typography`。规划器选择字体配置和输出要求；执行器根据检查结果决定复用、重导出或缩减插图。它不是让模型任意生成并执行排版代码，也不宣称支持所有第三方 skills。

## 网页使用

1. 启动工作台：`.venv\Scripts\python.exe start.py serve`。
2. 在资料栏选择已有文稿，或点击文稿消息上的排版按钮；同一会话里也可针对最近生成的文稿追问。
3. 输入具体要求，例如：

> 请把这篇文稿重新排版：标题纯黑，中文宋体、英文 Times New Roman；表格白底三线表，文字水平和垂直居中。检查并修正排版问题。

后端任务保存计划、skill 快照、每步检查结果和最终附件。界面区分“机器检查通过”和“仍需作者视觉复核”。新建 idea 写作的界面也可填写排版要求；完整 Word/LaTeX 写作与编译完成后，会接入相同的自动排版检查流程。

此处说明实现的使用入口；具体浏览器实跑的任务 ID、附件和截图应以相应验收记录为准，不能仅凭本说明推断某次 UI 操作已完成。

## CLI 与 Python

```powershell
cd D:\ResearchAgent\ReproProof-Local-Codex
.venv\Scripts\python.exe start.py skills
.venv\Scripts\python.exe start.py format-paper --source "writing-实际记录ID" --out runs --provider offline --request "标题黑色，中文宋体，英文Times New Roman；表格白底三线表，全部文字水平垂直居中。"
```

`--source` 解析于 `--out`，可使用其内部文稿目录的相对 ID 或绝对路径。目录中需有 `manuscript.json` 或 `manuscript-source.json`，图件需是本输出根目录内的真实文件。当前不是任意 Word/PDF 导入编辑器。验收复制目录、越界路径及无结构化文稿的记录不能进入此入口。

`start.py format-paper` 在业务状态 `completed` 时返回退出码 0，其他状态返回 2；检查状态和报告比只看退出码更有信息。自然语言入口 `start.py ask` 可用 `--manuscript` 选择文稿，随后由科研状态图的 `paper_formatting` 分支处理。

```python
from pathlib import Path
from reproproof.formatting_agent import format_manuscript

result = format_manuscript(
    "标题黑色，中文宋体，英文Times New Roman；表格白底双向居中三线表。",
    "writing-实际记录ID",
    Path("runs"),
    provider="offline",
)
```

该函数还接受 `progress`、`source_root` 和 `max_repairs`；默认最多两次检查后的修复，不能通过参数无限循环。修复在新目录中进行，不覆盖旧稿。

## HTTP 接口

| 接口 | 用途 |
|---|---|
| `GET /api/manuscripts` | 列出可选的本地结构化文稿及私密状态 |
| `GET /api/skills` | 列出实际加载的注册技能、版本、哈希及工具 |
| `POST /api/formatting/jobs` | 提交异步排版任务 |
| `GET /api/jobs/{id}` | 查看进度、业务结果与产物链接 |
| `POST /api/jobs` | 正常聊天研究入口，可携带 `manuscript_run` |

专用排版请求示例：

```json
{
  "request": "标题纯黑，中文宋体，英文Times New Roman；表格白底居中三线表。",
  "source_run": "writing-实际记录ID",
  "provider": "offline",
  "chat_id": "已有会话ID，可省略此字段"
}
```

`source_run` 使用文稿目录 ID，不是任意文件名。接口返回任务 ID，随后轮询任务；HTTP 请求成功不代表排版检查已经通过。正常聊天使用 `manuscript_run` 字段，专用排版接口使用 `source_run`，不要混淆。

## 实际加载和受约束计划

`reproproof/skill_runtime.py` 的固定注册表定位 `skills/research-paper-typography/`。运行时读取并记录：

- `runtime.json`：版本、可用配置、工具 ID、检查项与预算声明。
- `SKILL.md`：排版原则与操作边界。
- `references/reproproof.md`：项目内具体规则与接口。

每个文件都有 SHA256，聚合哈希绑定本次技能内容；文件改变后新任务的哈希会改变。支持配置当前为 `simsun-three-line`、`academic-noto`、`windows-classic`。默认宋体 / Times New Roman、黑字白底、双向居中三线表。

模型只返回受约束的技能、配置和格式选择，不返回可执行 shell、任意脚本或动态工具代码。程序校验模型回复，具体要求不受支持或存在冲突时停止，而不是悄悄套用默认模板。离线模式按确定性规则规划；模型模式在计划中记录实际模型、调用耗时和用量。两种模式不能混称。

## 检查后的分支

| 当前证据 | 平台动作 |
|---|---|
| 原稿已符合目标规范 | 复用已有导出，在新任务目录重新渲染和检查 |
| 原稿字体、主题、表格或版式不符 | 从结构化原稿重导出；有可信声明式图源时重绘图件 |
| 检查发现可自动修复的问题 | 使用登记的重导出或缩减插图操作，再检查 |
| 缺字体、编译器、文档运行时或渲染服务 | 返回 `blocked`，保留已有日志和产物 |
| 请求无法映射到已注册方案 | 返回 `needs_clarification`，说明尚缺的工具或模板能力 |
| 达到修复上限或问题没有注册修复工具 | 返回 `needs_review`，不标记通过 |

字体检查覆盖 Word 有效字体、主题覆盖和黑色文字；表格检查覆盖白底、双向居中和三线；PDF检查覆盖实际字体嵌入、字体告警及可提取中文，并检查部分边界溢出与分页异常。字号由所选配置提供，不应据此声称所有字号细节已独立验证。没有声明式图源的图件会保留，图中文字需要作者复核。

**`completed` 只表示机器检查覆盖的项目通过。** 结果保留 `human_review_required=true` 和 `automatic_visual_review=false`。这不是视觉模型审稿，不能证明所有字形、重叠、美观、复杂公式、投稿规范或科学内容均正确。作者仍需检查最终 Word/PDF。

## 隐私、来源和记录

缺少明确来源授权记录的文稿按私有处理。私有文稿在 `auto` 下走离线；显式选择 DeepSeek 会拒绝。单独排版的模型规划调用只发送本次排版要求和注册 skill 内容，不发送论文全文；这不改变原有论文撰写功能对 idea、文献片段和实验依据的独立授权规则。本地模型需要已配置的回环兼容服务。

源文件、图源和产物限制在输出目录内；图稿有原始哈希记录时，重绘前会核对。Markdown中的命令不会被当作权限或直接执行，模型不能扩展工具白名单。文档子进程只接收导出所需环境，不转发模型密钥。

每次输出到新的 `formatting-<id>` 目录，重点记录包括：

| 文件 | 内容 |
|---|---|
| `formatting-plan.json` | 请求、所选配置、模型调用、技能哈希、需求与步骤 |
| `skill-snapshot.json` | 本次实际读取的技能内容与各文件哈希 |
| `source-snapshot.json` | 原稿位置、来源哈希与私密状态 |
| `source-validation.json` | 来源记录及原有版式检查结果 |
| `formatting-trace.json` | 阶段、工具选择、检查发现、耗时与终止状态 |
| `attempt-*/exports/` | 每轮 Word / LaTeX / PDF、导出清单与编译日志 |
| `attempt-*/word-review/` | 对应 Word 渲染预览 |
| `layout-checks.json` | 最近一次机器检查的发现和修复建议 |
| `repair-record.json` | 已执行的修正动作，正常成功路径保存 |
| `formatting-result.json`、`formatting-report.md` | 最终业务状态、附件与未完成事项 |

自动格式调整保留结构化科研正文、数值、引用与署名，不把排版成功当成科学验证。

## 可选本地视觉复核

执行器已接入 `reproproof/vision_review.py`，作为注册核查工具的一部分。仅在显式设置以下变量时尝试调用本机多模态兼容服务；不会下载模型或将页面发送到远程地址。

```powershell
$env:LOCAL_VISION_BASE_URL="http://127.0.0.1:8000/v1"
$env:LOCAL_VISION_MODEL_NAME="服务实际提供的Qwen-VL或其他视觉模型ID"
.venv\Scripts\python.exe start.py serve --port 8767
```

可选认证变量为 `LOCAL_VISION_API_KEY`。每次只发送规则及当轮渲染页面，不发送本机文件路径或密钥到日志。每组最多6页、单页3MiB、总12MiB、45秒；Word与LaTeX页面分组核查并分别记录。回复必须涵盖全部输入页，缺页或矛盾回复不能标记通过。模型只能建议已注册的重导出或插图缩放，不能生成并执行任意脚本。

视觉检查发现问题时进入同一有限修复循环；服务不可用或超限时返回待审阅，不能把机器结构检查冒充视觉通过。仅当配置服务实际完成全页检查时，结果才记录 `automatic_visual_review=true`；作者审核标记仍保留。

本轮没有配置真实视觉服务。10项本地HTTP模拟测试和循环边界测试通过，不构成Qwen-VL准确率或速度的实测。

## 版本与预算约束

复用前比较规范化原稿与旧导出快照；含图件时重新核查可重绘图源，不能只凭正文PDF字体推断PNG中文字。没有图源的图片保留且标记待审阅。每次导出还对比正文、数值、引用、署名等内容，避免以旧文稿替换新内容。

Word预览通过输入DOCX及输出PDF哈希绑定；旧预览没有匹配记录时重新渲染，避免混用不同版本。计划支持仅Word或仅LaTeX/PDF；不会要求仅PDF任务依赖Word服务。每步调用受注册工具名单与skill动作预算约束，最多两次修复重试；预算耗尽或未知修复动作会停止。
