# GitHub 私有仓库与协作配置

目标：`research-agent-platform`，Private，默认 `main`，描述 `AI-powered Scientific Research Agent Platform`。远程地址必须由实际登录账号和仓库查询确认，不把占位 URL 当成已创建仓库。

## 安全授权

GitHub CLI 缺失时先征得用户同意。可以使用官方便携 ZIP，核对官方校验值后解压至用户工具目录，不改 Python 环境或系统权限；也可经明确许可使用 `winget install --id GitHub.cli --source winget`。

仅通过浏览器授权，不通过聊天、命令参数或源码传递密码/Token：

```powershell
gh auth status --hostname github.com
gh auth login --hostname github.com --git-protocol https --web
gh auth status --hostname github.com
gh api user --jq .login
```

如果上传工作流被 GitHub 拒绝且明确缺少 workflow 权限，再由用户通过浏览器批准 `gh auth refresh --hostname github.com --scopes workflow`。不自动扩大令牌权限。使用系统凭据存储，不选择 `--insecure-storage`。如果 CLI 提示将凭据退回明文配置，停止并改用可用的系统凭据存储；不要复制明文配置到仓库。不要运行 `gh auth token` 或 `gh auth status --show-token`。

官方说明：[浏览器登录与凭据存储](https://cli.github.com/manual/gh_auth_login)、[登录状态检查](https://cli.github.com/manual/gh_auth_status)、[Windows 官方安装方式](https://github.com/cli/cli/blob/trunk/docs/install_windows.md)。

## 首次上传顺序

本轮操作必须等待用户查看安全清单并明确确认后才执行。以下是操作规范，不表示已经执行：

1. 重新检查项目根目录和父目录的 Git 状态；已有历史、分支和远程时保留它们。
2. `gh api user` 确认账号；查询 `<登录账号>/research-agent-platform` 是否存在，检查可见性、提交和分支。已有仓库不重复创建，有历史时先协调同步方式。
3. 只有确认当前没有 Git 仓库，才使用 `git init -b main`。提交身份仅在本仓库配置，优先由用户确认的姓名与 GitHub noreply 邮箱；不修改全局身份。
4. 按已批准的逐文件清单暂存，不使用无审查的 `git add .`。运行 `repository_safety.py --staged --history`，核对实际暂存文件、大小、哈希和 diff。与批准范围有实质差异时重新确认。
5. 创建提交；只有远程不存在且目标已确认，才 `gh repo create <登录账号>/research-agent-platform --private --description "AI-powered Scientific Research Agent Platform" --source . --remote origin`。
6. `git push -u origin main`。若推送被拒绝，不改为 force；检查远程状态、凭据和冲突。
7. 用 `gh repo view` 核对 Private/URL/defaultBranchRef；`git ls-remote origin refs/heads/main` 与本地 `git rev-parse HEAD` 比较 SHA；检查 `git status --short --branch`。

若发现历史密钥：暂停上传，撤销/轮换密钥，评估使用受审核的历史清理工具。历史重写和任何强推均需另行明确授权。

## main 保护与 CI

建议主分支要求 PR、至少一位非作者批准、对话解决、CI `offline-checks` 成功，并禁止强推和删除。首次成功运行 CI 后再把实际出现的检查名设为必需。不要依赖尚未执行的工作流名称猜测状态。

当前仅准备协作文件，不假称已启用远程保护。私有仓库的强制分支保护/规则集通常需要 GitHub Pro（个人仓库）或 Team/Enterprise（组织仓库）；以该仓库实际账号计划及 API 响应为准。免费私有仓库没有相应能力时记录限制，仍遵守团队 PR 约定；不自动升级付费计划，也不为了启用保护而改成公开仓库。[官方分支保护范围](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)

CI 使用只读 `contents` 权限、不持久化 checkout 凭据、不给测试提供模型密钥，不使用 `pull_request_target` 执行 PR 代码。参考 [GitHub Actions 安全说明](https://docs.github.com/en/actions/reference/security/secure-use)。首次 push 会触发已提交的工作流并使用账号的 Actions 额度；云端成功状态必须实际查询后报告。

## 协作者

等待用户提供朋友的真实 GitHub 用户名，再展示目标仓库、人员和拟授予的权限并取得确认。通常开发者只需 Write，维护者另行确定；不默认授予 Admin。邀请是否已发送、是否已接受分别报告。分工、分支和 PR 操作见 [CONTRIBUTING.md](../CONTRIBUTING.md)。

## 提交范围

应提交核心源码、前端静态文件、测试、依赖与安全配置样例、文档、公开/合成实验输入、冻结回执及注册模板原件。`templates/` 中的 ZIP/DOCX/PPTX 是业务输入，不是一次性输出。保留模板来源与许可证。

排除本地虚拟环境、模型/嵌入权重、运行输出、私有上传、SQLite 数据库、日志缓存、系统路径配置、VPN/Cookie/凭据及外层资源包/整项目分享 ZIP。现有文件保留在磁盘，忽略不等于删除。逐文件候选/排除清单放在被忽略的 `runs/github-preflight/`，其中不记录匹配到的密钥原文。

`repository_safety.py` 在无 Git 时预览受控 `.gitignore` 规则；初始化后以 Git 实际暂存区和可达历史再检查。文本、PDF 提取和 Office/ZIP 内部成员均扫描；静态扫描不等于识别图像中所有敏感像素。经人工确认的测试哨兵及模板二进制可用文件哈希绑定的审阅记录登记，真实密钥匹配不能被此记录豁免。
