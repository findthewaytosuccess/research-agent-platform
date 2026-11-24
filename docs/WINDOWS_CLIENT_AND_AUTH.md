# Windows 客户端、双登录与 Agent 权限

## 已实现的行为

默认 HTTP 应用要求登录。手机号＋密码使用平台部署的 Qwen，DeepSeek API Key 登录使用该用户提供的凭据。两种登录都签发应用会话，Agent、消息、研究、文献、附件和产物接口统一校验会话。

同一 Key 对应同一应用身份和工作区。数据库保存带服务端秘密的 HMAC 指纹，不保存原始 Key。Key 持有者可访问对应账号，不能将它理解为实名身份。更换 Key 不会自动合并账号，手机号绑定和账号合并不属于第一版。

原有主界面保留，新增 `/login`、手机号注册、密码修改、账号信息和退出。会话使用 HttpOnly、SameSite=Strict Cookie；API/测试也可以使用 `Authorization: Bearer <accessToken>`。原始 DeepSeek Key 只在登录请求中提交，日常请求不重复携带，不进入 localStorage、数据库或任务报告。

## 从本机启动

1. 在项目根目录安装 `.venv` 中的 Python 依赖。

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.in
```

2. 连接 **MySQL3307**，使用数据库管理员账号，选中 `reproproof_auth` 库，执行：

```text
scripts/init_application_mysql.sql
```

脚本包含账号、应用身份和会话、旧聊天兼容表、按用户隔离的聊天表。它不会删除旧账号和聊天。日常 `reproproof_auth` 账号继续只需 SELECT、INSERT、UPDATE、DELETE；表和视图齐全后启动不再执行 DDL。此步骤不涉及 3306。

3. 按本次运行需要选择启动方式。只使用 DeepSeek 时运行下列命令。登录页首先显示 API Key 登录，Key 账号使用自己的 DeepSeek 凭据，手机号账号进入离线工作台。账号与会话仍需要上一步配置的 MySQL。

```powershell
.\scripts\start_authenticated.ps1 -NoLocalModels
```

启用平台 Qwen 时填写实际服务地址和模型 ID。

```powershell
.\scripts\start_authenticated.ps1 `
  -QwenBaseUrl 'http://127.0.0.1:8000/v1' `
  -QwenModel '实际服务返回的模型ID'
```

脚本提示输入 MySQL 业务账号密码，启用 MySQL 聊天存储，并首次生成稳定的身份指纹秘密，保存在 `runs/private-config/identity.key`。该文件只允许当前 Windows 用户和 SYSTEM 读取，不进入任何用户可下载的工作区。请将它与账号数据库一起备份，后续启动继续使用同一个文件。API Key 账号身份依赖该秘密，不能每次启动重新生成。

Qwen 可以与 FastAPI 同机，也可以在内网 GPU 服务器。脚本根据管理员传入的地址配置 `LOCAL_ALLOWED_HOSTS`。若模型服务需要访问凭据，启动前通过服务端环境变量配置 `LOCAL_API_KEY`，客户端不会接收这个凭据。

4. 浏览器访问 `http://127.0.0.1:8765/login`，或启动下面的桌面客户端。

`.env.example` 是参考，不会自动加载。直接启动 `start.py serve` 或 Uvicorn 时，需要自行提供 AUTH_DB_*、稳定的 AUTH_IDENTITY_SECRET、LOCAL_BASE_URL、LOCAL_MODEL_NAME 等环境变量。新 HTTP 工作区默认使用 MySQL，受信任的离线 CLI/评测仍保留 SQLite。

## Windows 客户端

已提供 Electron 客户端，页面由同一个 FastAPI 服务提供。终端用户连接集中服务器时，只需安装客户端，不需要安装 Python、MySQL 或模型。

本次本机联调安装包位置：

```text
desktop/out/make/squirrel.windows/x64/ReproProof-Setup.exe
```

免安装运行文件位置：

```text
desktop/out/ReproProof-win32-x64/ReproProof.exe
```

这份默认包连接 `http://127.0.0.1:8765`，需要先启动本机后端。给其他电脑分发前，应使用实际 HTTPS 服务地址重新构建：

```powershell
cd desktop
npm.cmd ci
$env:REPROPROOF_SERVER_URL = 'https://你的工作台域名'
npm.cmd run make
```

打包环境需要 Node.js 22.12 或更新版本。开发运行使用 `npm.cmd start`。安装包和 node_modules 位于忽略目录中，源码及 package-lock.json 已保留。源码中固定了 Electron/Forge 版本。Windows 包尚未配置发布证书，正式分发需配置代码签名。

窗口禁用 Node 集成，启用 contextIsolation 和 sandbox，拒绝网页申请系统权限。仅允许工作台同源页面在应用内导航，外部论文链接交给系统浏览器。连接失败显示重试页，不会忽略 HTTPS 证书错误。

打包工具对中文输出路径存在兼容问题，`npm run make` 会在独立英文临时目录构建，复制成品回 `desktop/out`，再校验并清理自己创建的临时目录。若下载 Electron 失败，可以提供已按官方校验值验证的 ZIP 所在目录：

```powershell
$env:ELECTRON_ZIP_DIR = '已验证的Electron ZIP目录'
npm.cmd run make
```

## 服务器部署

将 FastAPI、MySQL 和模型部署在服务端。客户端与 API 使用同一个 HTTPS 来源：

```text
Windows 客户端 → HTTPS 工作台 → FastAPI
                            ├─ MySQL
                            ├─ 内网 Qwen
                            └─ 用户自己的 DeepSeek Key → DeepSeek
```

配置 `REPROPROOF_PUBLIC_ORIGIN=https://实际工作台域名`，由反向代理保留原 Host，向本机 Uvicorn 转发，并关闭 NDJSON 接口的响应缓冲。仅将 HTTPS 入口对外提供；Qwen 和 MySQL 不向客户端直接开放。

在仅信任本机反向代理的部署中，可以使用以下入口，让客户端来源和 HTTPS 协议正确传递：

```powershell
.venv\Scripts\python.exe -m uvicorn reproproof.web:create_app --factory --host 127.0.0.1 --port 8765 --workers 1 --proxy-headers --forwarded-allow-ips '127.0.0.1,::1'
```

反向代理应覆盖 Host、X-Forwarded-Proto 和 X-Forwarded-For，不信任外部客户端自行提供的转发头。应用登录限流按已确认的客户端地址计数。

使用一个应用进程：API Key 凭据仓库在进程内，重启会清空。当前不支持多 Uvicorn worker 共享 Key 凭据；生产若需要多实例，需先迁移到集中凭据仓库。Cookie 在 HTTPS 配置下使用 Secure 属性，写请求校验同源 Origin。

`AUTH_ADMIN_PRINCIPALS` 通过服务端配置已经建立的 principalId，用逗号分隔。不能用未验证手机号自动授予管理员。普通用户无法修改 MCP 配置或安装研究能力。

## 后端分层与代码位置

| 位置 | 职责 |
| --- | --- |
| `auth/router.py`、`models.py` | 登录、注册、改密、退出的 HTTP 契约 |
| `auth/service.py`、`mapper.py` | 原手机号业务、密码校验与 MySQL SQL |
| `auth/sessions.py` | 两种登录的统一身份、会话和加密临时凭据 |
| `auth/http.py` | API、页面、文件的统一鉴权与 Cookie 来源校验 |
| `auth/access.py` | 不可变授权上下文和线程任务传递 |
| `auth/workspaces.py` | 用户独立工作区、共享研究执行池 |
| `auth/model_gateway.py` | 模型权限、用户凭据、服务端 Qwen 配置和并发槽位 |
| `mysql_chat_store.py` | MySQL 会话与上下文的用户范围约束 |
| `static/login.*`、`static/session.js` | 登录页、账号控制、会话失效处理 |
| `desktop/` | Electron 窗口、打包和服务地址校验 |

HTTP 部署入口默认开启鉴权。`auth_required=False` 仅供受信任的离线测试和原有评测代码显式使用，没有提供匿名启动的 CLI 开关。

## API 示例

手机号登录沿用：

```http
POST /api/auth/login
Content-Type: application/json
```

```json
{"phone":"13800138000","password":"示例密码请替换"}
```

Key 登录新增：

```http
POST /api/auth/api-key/login
Content-Type: application/json
```

```json
{"provider":"deepseek","apiKey":"此处填写用户自己的有效Key"}
```

可选 `model` 字段必须属于后端验证得到的可用模型。没有指定时使用已配置的默认 DeepSeek 型号，或可用列表中的第一项。验证访问固定的 DeepSeek 官方地址，不接受客户端提供的 base URL。模型列表验证成功不代表账户一定有足够的调用余额；实际调用仍会处理平台错误。

登录响应包含 accessToken、tokenType、expiresAt、user，并设置 Cookie。`user.principalId` 是统一用户标识，`loginType` 为 `phone` 或 `api_key`；Key 账号的 phone 为空，id 可以为字符串。`GET /api/auth/me` 返回当前身份，`GET /api/models` 返回当前会话允许的模型。`PUT /api/auth/password` 仅适用于手机号账号。

发送消息继续使用 `/api/turns`，保留 chat_id 和 request_id。跨账号访问返回 404 或输入错误；修改 provider/model_profile 绕过权限会返回 403 MODEL_FORBIDDEN。客户端不提交 principalId 来选择数据范围。

Key 会话最长 8 小时，退出即撤销当前会话并清理临时 Key。服务重启或凭据到期返回 MODEL_CREDENTIAL_EXPIRED，需要重新登录。手机号改密会撤销该账号所有旧登录。

## 数据隔离和历史接管

- 聊天与上下文使用 `tenant_*` MySQL 表，连接按照后端身份限制所有读写，包括 Memory、事件、摘要和任务记录。
- 消息 sequence、事件 seq 和内部排序键按账号约束，可以保留导入历史的原顺序。
- 文献、项目、附件、RAG 和研究产物保存在 `runs/users/<principalId>/`，未在本次扩展迁移为 MySQL；不同用户使用独立的这些存储。
- 浏览器草稿、当前会话和项目选择也按 principalId 分开保存，退出后切换账号不会读到上一账号的草稿。
- 旧 `runs/chat-history.sqlite` 和旧 MySQL 聊天表不会自动暴露给新账号。

管理员停服并备份后，可将历史聊天接管给明确的账号：

```powershell
.venv\Scripts\python.exe -m reproproof.migrate_chat_mysql --source runs/chat-history.sqlite --dry-run
.venv\Scripts\python.exe -m reproproof.migrate_chat_mysql --source runs/chat-history.sqlite --owner-id 目标账号的principalId
```

目标账号必须先建立，目标账号聊天表必须为空。源文件只读，一致性快照导入后核验行数和摘要，失败回滚。相同历史 UUID 不会被复制给多个账号。

若旧聊天关联文献和文件，需要同时将该账号所属的 library.sqlite、ideas.sqlite、private-uploads、knowledge、deep-research 和报告产物按原相对路径迁入对应用户目录。迁入前确认目标没有新资料，不能覆盖已有用户数据；不要复制 private-config 或服务器凭据。此操作不自动执行，防止误判历史所有者。

## 任务与模型限制

研究工作区共用两个后台执行线程；普通请求和流式响应继续独立处理。同一聊天的顺序和 request_id 幂等保持不变。

模型调用使用当前会话的凭据，意图判断、摘要、研究、写作和 Pi 子任务统一走模型入口。排队任务保存原授权引用，执行时重新验证；退出、改密或凭据过期后，不能改用新登录或服务器共享 Key 接着运行。Pi 运行期间也定期检查原授权。HTTP 服务运行时，若第三方工作线程丢失了授权上下文，模型入口会拒绝调用，不会回退到全局服务端 Key。

Qwen 模型并发默认 2，可配置 QWEN_MAX_CONCURRENT；DeepSeek 默认 8，可配置 DEEPSEEK_MAX_CONCURRENT。模型繁忙时有限等待后提示重试，不在数据库写事务中等待模型。

第一版不为登录用户隐式启用独立 Jev 分类或另一个视觉模型。意图使用当前研究模型，未授权的视觉审阅保留人工确认状态。私有资料向 DeepSeek 发送仍受原有授权限制，不会因为输入 Key 自动解除。

## 验证和实际部署条件

真实数据库测试使用专用 `reproproof_chat_test_*` 库，不应指向业务数据库。测试覆盖双登录、Key 并发身份、两用户资源隔离、真实 HTTP 流式调用的凭据、任务恢复/撤销、历史数据接管、Cookie 来源及旧功能。

浏览器和 Electron 已验证登录、主界面、手机号注册、修改密码、退出，安装包已构建。模型调用测试使用受控响应检查请求所带的模型和凭据，没有使用用户真实 DeepSeek Key；Qwen 地址与实际模型 ID、业务数据库初始化仍需部署环境提供后进行真实联调。

## 2026-11-20 本地验证记录

| 验证范围 | 结果 |
| --- | --- |
| 账号、用户权限、消息/上下文、项目、流式回复和真实 MySQL 迁移 | 54 项通过 |
| 模型适配、意图识别与 Agent 回归 | 26 项通过 |
| 原 ChatStore/Memory 契约运行于用户隔离 MySQL | 12 项通过，1 项仅适用 SQLite 建表的测试不适用 |
| 初始化 SQL + 仅有增删改查权限的账号登录和聊天 | 通过 |
| Windows 客户端服务地址约束 | 2 项通过 |
| 浏览器手机号注册、改密、Key 登录和退出 | 通过 |
| Electron 开发窗口与构建出的 Windows EXE 登录/退出 | 通过 |
| DeepSeek 官方接口连通性 | 无凭据请求返回 401，未调用推理接口 |

业务 MySQL3307 连接正常，新增应用表仍需管理员初始化。本机默认模型地址未发现可用 Qwen 服务，需要提供实际接口和模型 ID。真实用户 Key 的推理与真实 Qwen 结果未在本次验证中执行。
