# 手机号用户服务

本模块使用 Java 17、Spring Boot 4.1.2、Spring Security、MyBatis 4.0 和 MySQL 8，提供中国大陆手机号与密码注册、登录、当前用户查询、修改密码及退出登录。完整需求见 [需求文档](../docs/PHONE_AUTH_REQUIREMENTS.md)。

## 代码分层

```text
src/main/java/com/reproproof/auth/
├── controller/AuthController.java       HTTP 路由与参数校验
├── service/AuthService.java             业务接口
├── service/impl/AuthServiceImpl.java    业务实现与事务
├── mapper/                             MyBatis 数据访问接口
├── entity/                             数据库用户记录
├── dto/                                请求和响应
├── security/                           Bearer token 解析与摘要
├── config/                             安全与配置
└── exception/                          统一业务错误响应
src/main/resources/mapper/              参数化 SQL
```

## 创建 MySQL 数据库

使用 MySQL 管理账号连接数据库，在 MySQL 客户端中依次执行。将示例密码替换为自己的数据库密码。

```sql
CREATE DATABASE reproproof_auth CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE reproproof_auth;
```

执行本模块 `src/main/resources/schema.sql` 建立两张表。该脚本使用 InnoDB、手机号唯一索引和会话外键，可在已初始化的库中重复执行。

创建应用专用数据库账号并授权。

```sql
CREATE USER 'reproproof_auth'@'localhost' IDENTIFIED BY 'replace-with-your-database-password';
GRANT SELECT, INSERT, UPDATE, DELETE ON reproproof_auth.* TO 'reproproof_auth'@'localhost';
```

跨主机或容器部署时，账号的 host 范围应匹配实际应用主机。所有 DATETIME 字段按 UTC 写入，接口时间使用 ISO 8601 UTC 格式。默认关闭启动时自动建表，普通应用账号只需要读写权限。

## 配置与启动

先安装 JDK 17 或更高版本，在本模块目录打开 PowerShell。Maven Wrapper 首次运行时会下载 Maven，无需预先配置 `mvn`。

```powershell
$env:JAVA_HOME = 'D:\develop\jdk17'  # 改为自己的 JDK 路径
$env:AUTH_DB_URL = 'jdbc:mysql://localhost:3307/reproproof_auth?connectionTimeZone=UTC&forceConnectionTimeZoneToSession=true'
$env:AUTH_DB_USERNAME = 'reproproof_auth'
$env:AUTH_DB_PASSWORD = Read-Host '请输入数据库密码' -MaskInput
.\mvnw.cmd spring-boot:run
```

`-MaskInput` 需要 PowerShell 7。在 IDEA 中也可以导入 `pom.xml`，通过运行配置提供相同环境变量并启动 `AuthApplication`。

本机可以在模块工作目录创建被 Git 忽略的 `application-local.yml`。应用会导入该文件，适合保存本机配置。新克隆默认从环境变量读取数据库密码，本机配置文件应单独保管。

默认监听端口 8080，可通过 `AUTH_PORT` 修改。`AUTH_TOKEN_TTL` 默认 `7d`，支持如 `12h`、`30m` 的时长，范围大于 0 且不超过 30 天。

打包与运行可执行 JAR。

```powershell
.\mvnw.cmd clean package
java -jar target/auth-server-0.1.0-SNAPSHOT.jar
```

## IDEA 导入

打开本模块 `pom.xml` 并选择作为 Maven 项目导入。项目 SDK 使用 JDK 17，Maven home 使用 Maven Wrapper。Wrapper 固定 Maven 3.9.11，与本机 IDEA 2026.1.1 自带的 Maven 版本一致。

如果之前使用 Maven 3.10.0 导入，IDEA 日志可能出现 `No implementation for ArtifactHandlerManager was bound`，导致依赖列表为空和源码标红。更新 Wrapper 后，在右侧 Maven 窗口执行 Reload All Maven Projects。若导入器仍保留旧版本进程，关闭并重新打开该项目后再加载。

## API

前端请求 JSON、响应样例、错误码、鉴权与 Fetch 调用示例见 [前端接口文档](../docs/PHONE_AUTH_API.md)。

| 方法与路径 | 请求 JSON | 成功状态 |
| --- | --- | --- |
| POST `/api/auth/register` | phone、password、confirmPassword | 201，用户信息 |
| POST `/api/auth/login` | phone、password | 200，accessToken、tokenType、expiresAt、user |
| GET `/api/auth/me` | Authorization Bearer 头 | 200，用户信息 |
| PUT `/api/auth/password` | oldPassword、newPassword、confirmPassword | 204 |
| POST `/api/auth/logout` | Authorization Bearer 头 | 204 |

后三个接口需要 `Authorization: Bearer <accessToken>`。密码长度为 8–128，前后空格保留。注册成功后调用登录接口取得 token。修改密码成功会撤销该账号所有 token，随后用新密码登录。退出仅撤销当前 token。token 使用随机 256 位值，数据库只保存 SHA-256 摘要。密码使用带随机盐的 PBKDF2 编码。

下面的手机号与密码为接口示例。

```powershell
$base = 'http://localhost:8080/api/auth'
$registration = @{ phone = '13800138000'; password = 'example-pass-123'; confirmPassword = 'example-pass-123' } | ConvertTo-Json
Invoke-RestMethod "$base/register" -Method Post -ContentType 'application/json' -Body $registration
$credentials = @{ phone = '13800138000'; password = 'example-pass-123' } | ConvertTo-Json
$login = Invoke-RestMethod "$base/login" -Method Post -ContentType 'application/json' -Body $credentials
$headers = @{ Authorization = "Bearer $($login.accessToken)" }
Invoke-RestMethod "$base/me" -Headers $headers
$change = @{ oldPassword = 'example-pass-123'; newPassword = 'updated-pass-456'; confirmPassword = 'updated-pass-456' } | ConvertTo-Json
Invoke-RestMethod "$base/password" -Method Put -Headers $headers -ContentType 'application/json' -Body $change
```

业务错误统一返回 `{ "code": "错误标识", "message": "说明" }`。常见状态为 400 参数或旧密码错误，401 凭据或 token 无效，409 手机号已注册。用户响应只包含 id、phone、createdAt。

## 验证

```powershell
.\mvnw.cmd test
```

默认使用内存 H2 的 MySQL 兼容模式，测试启动真实 HTTP 服务并执行 Controller → Service → MyBatis → 数据库完整链路，覆盖并发注册、密码哈希、令牌摘要、错误凭据、输入校验、过期与撤销、修改密码和账号隔离。

如需在真实 MySQL 上运行同一组测试，先准备专用空测试库，再通过测试环境变量覆盖配置。测试会删除这两张表中的所有账号与会话，仅使用可丢弃的测试库。

```powershell
$env:AUTH_TEST_DB_URL = 'jdbc:mysql://127.0.0.1:3306/reproproof_auth_test?connectionTimeZone=UTC&forceConnectionTimeZoneToSession=true'
$env:AUTH_TEST_DB_DRIVER = 'com.mysql.cj.jdbc.Driver'
$env:AUTH_TEST_DB_USERNAME = 'reproproof_auth_test'
$env:AUTH_TEST_DB_PASSWORD = Read-Host '请输入测试数据库密码' -MaskInput
.\mvnw.cmd test
```

测试密码通过环境变量 `AUTH_TEST_DB_PASSWORD` 提供。测试环境会自动运行 `schema.sql`，测试账号需要该测试库的建表权限。

## 客户端与科研服务接入

客户端先调用注册与登录接口，后续账号请求携带 Bearer token。桌面客户端应使用系统凭据存储保管 token。对外部署通过 HTTPS 访问，部署入口应配置登录尝试限速。浏览器跨来源访问需要按实际客户端来源配置 CORS。

当前交付为独立账号服务，手机号所有权未经过短信验证。Python 科研服务仍使用原有访问方式，后续需要由业务入口验证 token，并将用户 ID 贯通至会话、附件、研究任务和产物的归属校验。

## 参考

- [Spring Boot 运行要求](https://docs.spring.io/spring-boot/system-requirements.html)
- [MyBatis Spring Boot 兼容版本](https://mybatis.org/spring-boot-starter/mybatis-spring-boot-autoconfigure/)
- [Spring Security 密码存储](https://docs.spring.io/spring-security/reference/features/authentication/password-storage.html)
