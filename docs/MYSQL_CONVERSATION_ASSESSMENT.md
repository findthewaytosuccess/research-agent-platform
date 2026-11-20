# 账号、聊天和上下文统一存储到 MySQL

当前 HTTP 应用已扩展为多用户隔离模式，使用 `tenant_*` 表与 principalId。本文的消息/上下文迁移规则仍适用，最新登录、Windows 客户端及部署步骤见 [客户端与权限说明](WINDOWS_CLIENT_AND_AUTH.md)。

本分支已更新到主线 `11c9dc5`（项目会话功能）。账号路由接入已有 `reproproof/api/app.py`，此前单独的 `reproproof/api.py` 入口已停用。统一运行 `start.py serve`；旧 `serve-auth` 命令只是兼容别名，也启动同一个完整工作台。

## 已实现的范围

| 数据 | MySQL 表 | 接入方式 |
| --- | --- | --- |
| 用户、登录令牌 | app_user、auth_session | 保留原表和账号 ID；兼容 Java PBKDF2 密码与 token 摘要 |
| 聊天、消息 | chats、messages、chat_settings | ChatStore API 保持不变，按配置选择 MySQL |
| 项目归属、回收站、隐私 | chat_placement、active_chats、chat_privacy | 保留项目 ID、回收站时间与私有输入标志 |
| 回合幂等、事件、版本 | cm_owner、cm_event、cm_head、cm_turn | 保留 request_id、消息 ID、请求签名与回执 |
| 条件与摘要 | cm_item、cm_summary | 保留版本、来源、撤销/替代关系与摘要游标 |
| 会话任务与观察 | cm_task、cm_observation | 保留 sid、revision、工件引用及历史顺序 |
| 预算和在途状态 | cm_usage、cm_charge、cm_reserve、cm_inflight_detail | 事务处理额度预留、记账和恢复信息 |

文献库/项目元数据、Idea、附件登记、RAG 索引和其他研究登记仍使用各自原有存储。它们不属于本次确认的迁移范围。项目 ID 与工件引用不会重写，启动时应继续使用原来的 `--out` 工作区，保留其中的 SQLite 文件和研究产物目录。

## 实现位置与事务

- `reproproof/mysql_chat_store.py`：InnoDB 建表、连接生命周期和会话 SQL 兼容层。
- `reproproof/web.py`：统一选择聊天后端；隐私标志通过同一个后端连接保存。
- `reproproof/migrate_chat_mysql.py`：SQLite 一致性快照、导入、核验与回滚。
- `tests/test_mysql_conversations.py`：隔离数据库中的集成验证。

会话业务继续复用原来的 ChatStore、Memory、Conversation、预算与恢复逻辑。底层转换参数占位符、冲突写入、JSON 标量和顺序字段，避免维护两套会话业务。

MySQL 通过用户工作区命名锁串行化短写事务，保持 SQLite 原有的单写者语义；事务失败回滚，连接关闭释放锁。模型调用在事务之外执行，不占用这个写锁。上下文仍使用版本条件更新，相同 request_id 的重试不会重复增加用户消息。

MySQL 为依赖 SQLite rowid 的 cm_item、cm_task 和 cm_observation 增加 `_storage_order`，导入时保留原 rowid；消息 sequence 与事件 seq 同样原样保留。JSON 布尔值、null 和 SUM 的数值类型做了兼容处理。

当前仍按主线的单工作区、单服务进程运行，建议 `--workers 1`。每个工作区使用单独的目标数据库；同一个数据库对应同一批聊天，不能用两个 `--out` 目录实现数据库隔离。

## 配置和启动

先安装统一依赖，并确保 MySQL3307 已启动。账号表沿用现有表；新环境先执行 `reproproof/auth/schema.sql`。聊天和上下文表会在首次 MySQL 模式启动或导入时创建。

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.in
$env:AUTH_DB_URL = 'jdbc:mysql://127.0.0.1:3307/reproproof_auth'
$env:AUTH_DB_USERNAME = 'reproproof_auth'
$env:AUTH_DB_PASSWORD = Read-Host '请输入 MySQL 密码' -MaskInput
$env:REPROPROOF_CHAT_BACKEND = 'mysql'
.venv\Scripts\python.exe start.py serve --out runs --port 8765
```

`-MaskInput` 适用于 PowerShell 7。`.env.example` 仅作为变量参考，程序不会自动加载它。受信任的 CLI 默认仍使用 SQLite；HTTP 用户工作区默认使用 MySQL，账号和会话共用 `AUTH_DB_URL` 指定的库。错误后端名或 MySQL 配置错误会阻止启动，不会自动回退而把新消息写到别处。

当前本机 `reproproof_auth` 账号只有 SELECT、INSERT、UPDATE、DELETE，连接 MySQL3307 正常。首次使用前，请由数据库管理员在 `reproproof_auth` 库中执行 `reproproof/mysql_chat_schema.sql`。该脚本创建会话表和视图，不删除账号或原有聊天。

表和视图齐全后，日常服务启动不会再执行建表或替换视图，继续使用现有增删改查账号即可。若使用具备建表权限的专用初始化账号，首次启动也可自动初始化。无需访问或清理 3306 的数据库。

启动后访问 `http://127.0.0.1:8765/docs`，注册登录与聊天接口在同一份交互文档中。账号 JSON 示例见 [前端接口说明](PHONE_AUTH_API.md)。科研 POST 请求仍要求 `Origin: http://127.0.0.1:8765`；账号接口允许 Postman 不携带 Origin，显式跨来源提交会被拒绝。

## 导入旧 SQLite 聊天

迁移实现已经完成；不会在启动时自动导入或删除本地历史文件。先停止该工作区的服务与研究任务，备份整个工作区，然后检查实际需要迁移的文件路径。

先检查 SQLite，不连接或修改 MySQL：

```powershell
.venv\Scripts\python.exe -m reproproof.migrate_chat_mysql --source runs/chat-history.sqlite --dry-run
```

配置上述 AUTH_DB_* 变量后，执行导入：

```powershell
.venv\Scripts\python.exe -m reproproof.migrate_chat_mysql --source runs/chat-history.sqlite --owner-id 目标账号的principalId
```

工具只读打开源文件，通过 SQLite backup API 制作一致性快照，校验数据库完整性与版本。目标聊天/上下文表必须为空，已有账号和登录令牌不会被修改。导入使用一个事务，逐表比对行数和 SHA-256 内容摘要，并检查主要会话引用；出现错误全部回滚。成功后重复导入会因目标非空而拒绝，避免覆盖新消息。

输出报告包含每表行数和摘要，不包含密码或聊天原文。确认导入成功后，用 `REPROPROOF_CHAT_BACKEND=mysql` 启动原工作区，检查旧聊天、追问、摘要、项目与回收站。

MySQL 切换之后的新消息不会自动写回原 SQLite。需要回退时先停服，保留 MySQL 数据，明确新消息的处理方式；直接切回 sqlite 只能看到旧快照。

## 用户归属与隔离

账号与 Agent 权限现已接通。登录身份由后端决定，聊天和上下文 SQL 在连接边界约束为当前 principalId，其他资料与产物使用独立用户目录。`cm_turn.user_id` 仍然是用户消息 ID，不是账号 ID。

首次启用时由管理员执行 `scripts/init_application_mysql.sql`，同时准备统一账号身份表和用户隔离聊天表。旧聊天不会自动分配给任意账号；使用迁移工具时必须通过 `--owner-id` 指定已经建立的 principalId，目标账号聊天表需为空。

## 验证方式

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p test_fastapi_auth.py -v
.venv\Scripts\python.exe -m unittest discover -s tests -p test_mysql_conversations.py -v
```

第二条默认跳过真实数据库验证。启用时设置 CHAT_TEST_DB_URL、CHAT_TEST_DB_USERNAME、CHAT_TEST_DB_PASSWORD，目标数据库名必须以 `reproproof_chat_test_` 开头。测试会清理这个专用库中的聊天/上下文表，请使用隔离的测试库，不要指向实际数据。

测试覆盖同应用账号注册/登录、聊天重启读取、项目/回收站、并发回合重试、版本 CAS、额度预留、JSON 隐私布尔值、SQLite 导入核验和失败回滚。

离线对照评测脚本使用每个场景独立的 SQLite 快照；运行这些脚本时设置 `REPROPROOF_CHAT_BACKEND=sqlite`，不要让多个评测场景共享在线 MySQL 工作区。

## 本次本地验证记录（2026-11-20）

- MySQL3307 账号验证：12 项通过，包含 Java 密码兼容及登录/改密并发。
- 工作台、SQLite 会话、项目、流式回复和账号请求格式回归：31 项通过；其中真实数据库的 5 项默认跳过，已在上一组单独执行并通过。
- 隔离 MySQL 专项验证：6 项通过，覆盖统一应用中注册登录和聊天、迁移、回滚与重启。
- 将原 ChatStore/Memory 契约切换到 MySQL：12 项通过；1 项直接建 SQLite 测试表的用例不适用，对应额度逻辑由 MySQL 专项测试覆盖。
- 独立创建仅具增删改查权限的测试账号，验证已初始化数据库下的启动、写入与读取通过。

当前 MySQL3307 的账号服务已经可用。聊天库首次初始化仍需要管理员执行本文指定 SQL；实际工作区历史数据尚未导入。测试使用的 13307 隔离实例会在验证后关闭，MySQL3307 保持运行。

回归时同时修复了 Catalog SQLite 连接未及时关闭的问题，避免 Windows 在流式回复和研究任务测试清理工作区时因文件占用失败。
