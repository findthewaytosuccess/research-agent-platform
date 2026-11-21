# 用户管理迁移至 FastAPI

当前版本已接入统一登录、Agent 模型权限和用户工作区隔离，Windows 客户端与最新部署步骤见 [客户端与权限说明](WINDOWS_CLIENT_AND_AUTH.md)。

## 代码评估与接入决定

本分支 `feat/fastapi-user-auth` 已在保留用户模块改动后更新至 `origin/main` 的 `11c9dc5`。最新主线已将工作台 HTTP 接口迁入 `reproproof/api/`，统一应用工厂位于 `reproproof/api/app.py`。

账号业务通过 `reproproof/auth/integration.py` 挂载到该应用，与聊天、研究、文献库、写作及项目路由共用应用、端口、Swagger 和响应策略。此前独立的 `reproproof/api.py` 工厂已整合。`python start.py serve` 是统一启动入口，`serve-auth` 为兼容别名，也启动同一工作台。

账号连接在第一次使用时初始化。数据库凭据尚未配置时账号请求返回 503 AUTH_NOT_CONFIGURED，登录页仍可打开，科研工作台需要有效登录后访问。账号 POST/PUT 接口继续限制请求大小，显式跨来源请求被拒绝。Postman 等未携带 Origin 的账号请求可以使用；原科研 POST 接口继续校验同源 Origin。

## 模块与分层

| 位置 | 职责 |
| --- | --- |
| `reproproof/api/app.py` | 主线统一应用工厂、路由挂载和工作台请求策略 |
| `reproproof/auth/router.py` | HTTP 路由和 Bearer 鉴权依赖 |
| `reproproof/auth/models.py` | 请求校验与响应模型 |
| `reproproof/auth/service.py` | 账号业务、密码校验、事务和会话撤销 |
| `reproproof/auth/mapper.py` | 参数化 MySQL SQL |
| `reproproof/auth/database.py` | 连接生命周期、提交与回滚 |
| `reproproof/auth/security.py` | PBKDF2 和 token 摘要 |
| `reproproof/auth/schema.sql` | 新环境建表脚本 |

## 迁移兼容

- 沿用 `app_user`、`auth_session` 两张表及列名，已有数据库可以直接使用。
- 密码沿用 Spring Security `defaultsForSpringSecurity_v5_8` 的格式，16 字节盐、310000 次 PBKDF2-HMAC-SHA256、32 字节结果，以盐和结果拼接后的 96 位十六进制字符串保存。已有 Java 账号可以登录，Python 新密码也能由同配置 Java 编码器校验。
- token 沿用 32 字节随机值的 Base64URL 字符串，数据库保存 SHA-256 摘要。数据库中未过期、未撤销的 Java 会话可继续访问 FastAPI。
- 保留 `/api/auth/register`、`login`、`me`、`password`、`logout` 的方法、camelCase 字段、成功状态及业务错误码。FastAPI 参数校验转换为 400，数据库故障返回 503 DATABASE_UNAVAILABLE。
- 继续采用手机号唯一约束、用户记录行锁和事务，协调重复注册、并发登录和改密。改密时事务内重新核验当前会话并撤销该账号全部会话。
- 时间按 UTC 保存，响应使用 ISO 8601。密码长度沿用 Java UTF-16 计数规则，包含中文、emoji 与首尾空格的兼容性已纳入验证。

原 Java 编码器参数见 [Spring Security 官方说明](https://docs.spring.io/spring-security/reference/api/java/org/springframework/security/crypto/password/Pbkdf2PasswordEncoder.html)。

## 安装与启动

在仓库根目录执行，使用 Python 3.10 或以上版本。

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.in
$env:AUTH_DB_URL = 'jdbc:mysql://127.0.0.1:3307/reproproof_auth'
$env:AUTH_DB_USERNAME = 'reproproof_auth'
$env:AUTH_DB_PASSWORD = Read-Host '请输入数据库密码' -MaskInput
.venv\Scripts\python.exe start.py serve --out runs --port 8765
```

已有 `.venv` 时复用该环境。`-MaskInput` 使用 PowerShell 7。密码由环境变量提供，旧 Java 模块的 `application-local.yml` 由用户单独保管。

也可以直接使用标准 ASGI 工厂入口。

```powershell
.venv\Scripts\python.exe -m uvicorn reproproof.web:create_app --factory --host 127.0.0.1 --port 8765 --workers 1 --no-proxy-headers
```

启动后访问 `http://127.0.0.1:8765/docs` 查看交互文档，`/openapi.json` 提供接口定义。`AUTH_TOKEN_TTL` 默认 `7d`，支持正整数加 `s/m/h/d`，最长 30 天。统一端口使用 `serve --port` 设置，默认 8765。

`AUTH_DB_URL` 支持 `mysql://` 或原 JDBC `jdbc:mysql://` 前缀，读取主机、端口和数据库。驱动统一使用 utf8mb4，应用以 UTC 写入 DATETIME；JDBC 专用查询参数由新驱动配置替代。

新数据库先由管理员执行 `scripts/init_application_mysql.sql`，应用账号需要 SELECT、INSERT、UPDATE、DELETE 权限。数据库密码和本机运行数据使用 Git 忽略规则排除。

## 验证

默认测试验证请求格式、鉴权、OpenAPI、环境配置及 Java 密码哈希兼容性。

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p test_fastapi_auth.py -v
```

可选 MySQL 测试通过以下环境变量启用。测试使用随机手机号创建单独账号，结束后按该手机号清理账号及其关联会话。

```powershell
$env:AUTH_TEST_DB_URL = 'jdbc:mysql://127.0.0.1:3307/reproproof_auth'
$env:AUTH_TEST_DB_USERNAME = 'reproproof_auth'
$env:AUTH_TEST_DB_PASSWORD = Read-Host '请输入测试数据库密码' -MaskInput
.venv\Scripts\python.exe -m unittest discover -s tests -p test_fastapi_auth.py -v
```

测试覆盖账号和科研路由共存、Origin 策略、请求体大小、数据库缺配响应、Java 旧密码登录与改密、既有 token 格式、到期和撤销、重复注册、并发登录与改密、完整账号流程。前端请求样例见 [前端接口文档](PHONE_AUTH_API.md)。

## 当前接入边界

账号路由和科研业务已接入统一鉴权。聊天与上下文通过用户范围限制访问，文献、附件与产物使用独立用户工作区。浏览器前端可使用同源代理联调，CORS 放行应按实际前端来源配置。手机号所有权、短信重置、令牌续期等功能沿用原账号模块的后续接入范围。

## 聊天与上下文的 MySQL 接入

已实现可配置的 MySQL 会话后端和历史数据迁移工具。设置 `REPROPROOF_CHAT_BACKEND=mysql` 后，聊天、上下文、摘要与会话任务使用账号所在 MySQL 数据库。旧 SQLite 文件不会自动导入。完整范围、导入步骤和权限边界见 [MySQL 迁移说明](MYSQL_CONVERSATION_ASSESSMENT.md)。
