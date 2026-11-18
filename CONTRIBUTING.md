# 多人协作指南

仓库计划为私有 `research-agent-platform`。默认稳定分支使用 `main`；实际仓库所有者及 URL 以首次上传验收为准。没有用户确认，不改变可见性、邀请协作者或更改已有权限。

## 分支与提交

- 稳定分支：`main`。通过 Pull Request 合并，避免直接推送。
- 新功能：`feat/<module>-<short-description>`，例如 `feat/plotting-sem-bands`。
- 修复：`fix/<module>-<short-description>`；文档：`docs/<topic>`；维护：`chore/<topic>`。
- 一项明确任务一个分支、一个 PR。分支不要包含 API key、客户名或私有论文标题。
- 提交信息使用 `feat: ...`、`fix: ...`、`docs: ...` 等简洁说明，描述实际改变的行为。

首次确认远程已配置后，常规操作如下。工作区有未提交修改时先检查并保存到自己的分支，不运行覆盖性命令。

```bash
git status --short
git switch main
git pull --ff-only origin main
git switch -c feat/plotting-sem-bands
# 修改、检查、运行与变更相关的测试
git add <明确检查过的文件>
python scripts/repository_safety.py --staged --out runs/precommit-safety
git diff --cached --stat
git diff --cached --check
git commit -m "feat: add explicit SEM bands"
git push -u origin feat/plotting-sem-bands
gh pr create --base main
```

优先用 `git merge origin/main` 同步开发分支，保留已有提交。不对多人共用分支 rebase 后强推；不运行 `git reset --hard`、`git clean -fd` 或强制推送。发生冲突时逐文件解决，重跑相关核验；不丢弃别人的修改。

## 建议分工

| 模块 | 主要路径 | 协作边界 |
|---|---|---|
| 文献检索与 RAG | `reproproof/paper_input.py`、`rag.py`、`library.py`、`synthesis.py` | 来源范围、引用定位、全文/摘要区分、私有资料处理 |
| Agent 核心与实验核验 | `agent.py`、`graph_runtime.py`、`workflow.py`、`registry.py`、`adapters/` | 状态、工具注册、预算、协议与独立重放；接口变更先协商 |
| 科研绘图与方法图 | `paper_figures/`、`figures.py`、`scientific_diagrams.py`、`mcp_figure_server.py` | 原始数据一致性、误差口径、确定性图元、版本化产物 |
| 前端与 HTTP 入口 | `static/`、`web.py`、`chat_uploads.py`、`chat_store.py` | 请求字段兼容、会话附件范围、队列/取消/恢复、下载 |
| 论文写作、模板与排版 | `manuscript.py`、`template_*`、`formatting_agent.py`、`skills/` | 引文/实验事实、模板完整性、字体和真实编译 |

以上为职责建议，不是已分配的 GitHub 权限。提供真实用户名并确认后，才邀请成员、设置负责人或 CODEOWNERS。

## Pull Request 审核

1. 作者说明问题、最终行为、验证命令和已知限制，填写仓库 PR 模板。
2. CI 通过；复杂科研结论附最小公开/合成输入、独立核验结果。不要把 `runs/`、私有附件和本地数据库上传为证据。
3. 至少一名非作者成员审核。跨模块接口请同时邀请受影响模块负责人；核验器、隐私边界、工具执行及 CI 修改由维护者重点复查。
4. 审核者检查数值与统计定义、来源/隐私、错误路径、兼容性、依赖和许可。测试通过不等于科学结论正确。
5. 解决评论，新增提交后重跑相关检查；维护者合并。是否清理远程开发分支由团队决定，不自动删除他人分支。

## 必须保留的项目约束

- 论文绘图不使用图像生成/增强模型；单次数据不能伪造多种子误差。
- 私有附件在本地处理，密钥通过环境变量/凭据存储提供，不进入代码、聊天、截图或日志。
- `.gitignore` 不是凭据审计的替代。已追踪文件即使后来被忽略也仍需检查，提交前检查真实暂存区。
- 正常实验输入和声明性配置应提交：`examples/`、必要模板、schema、依赖清单。模型权重、运行数据库、私有材料、生成输出不提交。
- `verified_examples/`、`release_evidence/` 和模板注册文件含字节哈希；不要对冻结原件批量换行、格式化或重保存。`.gitattributes` 保留原始字节。
- 公开文献/模板保留原作者、来源与许可。私有仓库不改变第三方许可；尚未为本项目擅自授予新的开源许可证。

## 检查与 CI

```bash
python scripts/repository_safety.py --staged --history --out runs/precommit-safety
python -m unittest discover -s tests -v
python scripts/demo_research_project.py
python scripts/benchmark_transfer.py
```

CI 配置见 `.github/workflows/ci.yml`：仅运行公开/合成样例，无模型凭据、无模型下载、无远程部署或本机 Office 自动化。CI 使用仓库的 GitHub Actions 额度；云端首次执行结果与本机测试分别记录。主分支保护建议及账号计划限制见 [GitHub 接入说明](docs/GITHUB_COLLABORATION.md)。

发现可能泄露的密钥：停止提交/推送，不把完整值贴到 Issue/PR。通知仓库维护者，在服务端撤销并轮换；历史清理须另行审批和团队协调。不要用一次删除文件的提交声称已经清除了历史。
