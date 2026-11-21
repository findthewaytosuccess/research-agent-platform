# 手机号账号服务前端接口文档

当前版本已接入统一登录、Agent 模型权限和用户工作区隔离，Windows 客户端与最新部署步骤见 [客户端与权限说明](WINDOWS_CLIENT_AND_AUTH.md)。

本文对应 `reproproof.auth` 当前路由、请求模型、Service 和鉴权依赖的实现。手机号、密码、用户 ID、时间及 token 示例均为演示数据，联调时使用实际接口返回值。

## 1. 请求约定

本地后端地址为 `http://localhost:8765`，接口统一前缀为 `/api/auth`。端口可以通过后端环境变量 `serve --port` 修改。MySQL 的 3307 端口用于后端连接数据库，前端调用 HTTP 接口使用 8765。

有请求体的接口发送 JSON，并设置以下请求头。

```http
Content-Type: application/json
Accept: application/json
```

已登录接口增加以下请求头。将 `<accessToken>` 替换为登录接口返回的完整字符串。

```http
Authorization: Bearer <accessToken>
```

注册、登录时省略 Authorization。当前过滤器也会检查这两个接口上主动携带的 Authorization，失效的旧 token 会使请求提前返回 401。

请求字段使用 camelCase，字段名称区分大小写。手机号和密码使用 JSON 字符串类型。手机号遵循 `^1[3-9][0-9]{9}$`，例如 `13800138000`。密码长度为 8–128，支持 Unicode，前后空格会参与密码校验，前端应保留原始输入。必填字符串需要包含非空白字符。

## 2. 接口总览

| 功能 | HTTP 方法 | 路径 | 登录要求 | 请求体 | 成功状态 |
| --- | --- | --- | --- | --- | --- |
| 注册 | POST | `/api/auth/register` | 公开 | JSON | 201 |
| 登录 | POST | `/api/auth/login` | 公开 | JSON | 200 |
| 当前用户 | GET | `/api/auth/me` | Bearer token | 留空 | 200 |
| 修改密码 | PUT | `/api/auth/password` | Bearer token | JSON | 204 |
| 退出登录 | POST | `/api/auth/logout` | Bearer token | 留空 | 204 |

成功时响应体直接返回相应对象，使用 `response.id` 或 `response.accessToken` 读取字段。修改密码与退出登录返回 204，响应体为空。

## 3. 注册

```http
POST http://localhost:8765/api/auth/register
Content-Type: application/json
```

前端发送以下 JSON。

```json
{
  "phone": "13800138000",
  "password": "TestPass123!",
  "confirmPassword": "TestPass123!"
}
```

| 字段 | 类型 | 必填 | 校验规则 |
| --- | --- | --- | --- |
| phone | string | 是 | 中国大陆 11 位手机号，同一手机号只能注册一次 |
| password | string | 是 | 8–128，包含非空白字符 |
| confirmPassword | string | 是 | 最长 128，包含非空白字符，须与 password 完全相同 |

成功返回 `201 Created`。

```json
{
  "id": 1,
  "phone": "13800138000",
  "createdAt": "2026-11-19T11:00:00Z"
}
```

注册成功后，前端提示注册成功并引导用户登录。注册响应提供用户信息，登录凭据由登录接口签发。

手机号已注册时返回 `409 Conflict`。

```json
{
  "code": "PHONE_ALREADY_REGISTERED",
  "message": "该手机号已注册"
}
```

确认密码不一致时返回 `400 Bad Request`。

```json
{
  "code": "PASSWORD_CONFIRMATION_MISMATCH",
  "message": "两次输入的密码不一致"
}
```

## 4. 登录

```http
POST http://localhost:8765/api/auth/login
Content-Type: application/json
```

前端发送以下 JSON。

```json
{
  "phone": "13800138000",
  "password": "TestPass123!"
}
```

| 字段 | 类型 | 必填 | 校验规则 |
| --- | --- | --- | --- |
| phone | string | 是 | 中国大陆 11 位手机号 |
| password | string | 是 | 8–128，包含非空白字符 |

成功返回 `200 OK`。

```json
{
  "accessToken": "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8",
  "tokenType": "Bearer",
  "expiresAt": "2026-11-26T11:05:00Z",
  "user": {
    "id": 1,
    "phone": "13800138000",
    "createdAt": "2026-11-19T11:00:00Z"
  }
}
```

| 响应字段 | 类型 | 前端用途 |
| --- | --- | --- |
| accessToken | string | 保存完整 token，用于后续 Authorization 头。示例 token 仅演示结构 |
| tokenType | string | 当前值为 Bearer |
| expiresAt | string | 本次 token 的到期时间，ISO 8601 UTC 格式 |
| user | object | 当前账号的 id、phone、createdAt |

前端保存 token 与用户状态，再进入应用主页。token 默认有效期为 7 天，实际到期时间以 expiresAt 为准。每次登录签发独立 token，多次登录可以同时有效。

手机号未注册或密码错误时，均返回 `401 Unauthorized`。

```json
{
  "code": "INVALID_CREDENTIALS",
  "message": "手机号或密码错误"
}
```

此时保持在登录页并提示用户修改输入。手机号格式或密码长度不合规时，先返回 400 参数校验错误。

## 5. 获取当前用户

```http
GET http://localhost:8765/api/auth/me
Authorization: Bearer <accessToken>
```

前端将 Body 留空，通过请求头提供 token。后端根据 token 确定用户身份。

成功返回 `200 OK`。

```json
{
  "id": 1,
  "phone": "13800138000",
  "createdAt": "2026-11-19T11:00:00Z"
}
```

应用启动或页面刷新后，前端可用已保存的 token 调用此接口。成功时恢复用户状态，收到 `UNAUTHENTICATED` 时清除本地登录状态并跳转登录页。

## 6. 修改密码

```http
PUT http://localhost:8765/api/auth/password
Authorization: Bearer <accessToken>
Content-Type: application/json
```

前端发送以下 JSON。

```json
{
  "oldPassword": "TestPass123!",
  "newPassword": "NewPass456!",
  "confirmPassword": "NewPass456!"
}
```

| 字段 | 类型 | 必填 | 校验规则 |
| --- | --- | --- | --- |
| oldPassword | string | 是 | 8–128，须为当前账号的正确密码 |
| newPassword | string | 是 | 8–128，须与旧密码不同 |
| confirmPassword | string | 是 | 最长 128，须与 newPassword 完全相同 |

三个字段均需要包含非空白字符。前端通过 token 标识当前用户，按上述结构提交密码字段即可。

成功返回 `204 No Content`。前端根据状态码判定成功，随后清除本地 token 与用户状态，提示“密码修改成功，请重新登录”，并跳转登录页。该账号先前签发的全部 token 同时失效，其他客户端再次请求受保护接口时会收到 401。

旧密码错误时返回 `400 Bad Request`。

```json
{
  "code": "OLD_PASSWORD_INCORRECT",
  "message": "旧密码错误"
}
```

新旧密码相同时返回 `400 Bad Request`。

```json
{
  "code": "PASSWORD_UNCHANGED",
  "message": "新密码应与旧密码不同"
}
```

确认密码不一致时返回 `PASSWORD_CONFIRMATION_MISMATCH`。以上改密失败场景保持当前登录状态，前端留在修改密码页面提示错误。

## 7. 退出登录

```http
POST http://localhost:8765/api/auth/logout
Authorization: Bearer <accessToken>
```

前端将 Body 留空，通过请求头发送当前 token。

成功返回 `204 No Content`。前端清除本地 token 与用户状态，进入登录页。后端撤销本次请求使用的 token，其他登录会话可以继续使用。

如果该 token 已过期或已经撤销，返回 `401 UNAUTHENTICATED`，前端同样清除本地登录状态。连接失败或 5xx 时，前端应提示退出请求尚未确认成功。

## 8. 错误码与前端处理

业务错误与请求参数校验错误使用以下结构。

```json
{
  "code": "UNAUTHENTICATED",
  "message": "请登录或重新登录"
}
```

| HTTP 状态 | code | 触发条件 | 前端处理 |
| --- | --- | --- | --- |
| 400 | VALIDATION_FAILED | 必填字段缺失、空白、手机号格式或密码长度不符合要求 | 展示 message，保留表单 |
| 400 | INVALID_JSON | 请求体 JSON 格式错误或字段类型无法解析 | 检查请求构造 |
| 400 | PASSWORD_CONFIRMATION_MISMATCH | 注册确认密码或改密确认密码不一致 | 提示重新确认密码 |
| 400 | OLD_PASSWORD_INCORRECT | 修改密码时旧密码错误 | 提示修改旧密码输入 |
| 400 | PASSWORD_UNCHANGED | 新旧密码相同 | 提示选择新密码 |
| 401 | INVALID_CREDENTIALS | 登录时手机号未注册或密码错误 | 保持在登录页 |
| 401 | UNAUTHENTICATED | 受保护接口缺少 token，或发送了格式错误、伪造、到期、已撤销的 token | 清除失效的登录状态并重新登录 |
| 409 | PHONE_ALREADY_REGISTERED | 手机号已被注册 | 提示登录或更换手机号 |

`VALIDATION_FAILED` 的 message 由具体字段校验结果生成，每次返回一条错误。例如 `phone 请输入中国大陆11位手机号`。前端使用 code 和 HTTP 状态进行分支判断，并展示服务端返回的 message。

改密事务中检测到登录状态已经失效，也可能返回以下响应，处理方式与其他 UNAUTHENTICATED 一致。

```json
{
  "code": "UNAUTHENTICATED",
  "message": "登录状态已失效，请重新登录"
}
```

数据库未配置返回 503 AUTH_NOT_CONFIGURED，数据库不可用返回 503 DATABASE_UNAVAILABLE。框架层错误和网关故障可能产生其他响应结构。前端应保留状态码，并为无 JSON 错误体的情况提供通用失败提示。

## 9. 前端 Fetch 调用示例

以下示例假设前端已将 `/api` 同源代理至账号后端。调用函数返回解析后的响应对象，204 时返回 null。调用失败时异常携带 status 和 code，便于页面统一处理。

```javascript
const AUTH_BASE = '/api/auth';

async function authRequest(path, { method = 'GET', body, token } = {}) {
  const headers = { Accept: 'application/json' };
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const response = await fetch(`${AUTH_BASE}${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body)
  });

  if (response.status === 204) {
    return null;
  }

  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const error = new Error(payload?.message || `请求失败，HTTP ${response.status}`);
    error.status = response.status;
    error.code = payload?.code;
    throw error;
  }
  return payload;
}

async function exampleFlow(phone, password, newPassword) {
  // 注册通常对应独立页面，这里顺序展示完整调用格式。
  const registeredUser = await authRequest('/register', {
    method: 'POST',
    body: { phone, password, confirmPassword: password }
  });

  const login = await authRequest('/login', {
    method: 'POST',
    body: { phone, password }
  });
  const token = login.accessToken;

  const currentUser = await authRequest('/me', { token });

  await authRequest('/password', {
    method: 'PUT',
    token,
    body: {
      oldPassword: password,
      newPassword,
      confirmPassword: newPassword
    }
  });
  // 改密成功后清理实际应用的登录状态，再通过登录页重新登录。

  const nextLogin = await authRequest('/login', {
    method: 'POST',
    body: { phone, password: newPassword }
  });

  await authRequest('/logout', {
    method: 'POST',
    token: nextLogin.accessToken
  });
  // 退出成功后清理实际应用的登录状态。
  return { registeredUser, currentUser };
}
```

页面调用时捕获异常并按错误码处理。手机号或密码错误使用 INVALID_CREDENTIALS，失效 token 使用 UNAUTHENTICATED，两个场景分别对应登录表单提示和已有登录状态失效。

## 10. 联调说明

在 Postman 中，有 JSON 请求体的接口选择 Body → raw → JSON。GET me 和 POST logout 的 Body 留空，授权类型选择 Bearer Token，并粘贴登录响应中的 accessToken。

账号接口已挂载到科研工作台同一 FastAPI 应用与端口。当前后端没有配置浏览器跨域 CORS 放行。浏览器前端可通过同源反向代理或开发服务器代理，将 `/api/auth` 转发到 `http://localhost:8765/api/auth` 并保留路径；代理需要把 Host 和 Origin 一并设置为后端同源地址，否则请求会被来源策略拒绝。若前端直接从其他来源调用后端，需根据实际前端来源另行配置 CORS。Postman 的调用结果用于验证接口本身，浏览器联调还需要满足来源配置。

本期账号流程采用手机号和密码注册、登录。密码修改通过已登录状态和旧密码校验完成。短信验证码、忘记密码重置和 token 自动续期均留待后续业务接入，token 到期后通过登录接口重新获取。

该文档主要描述手机号账号接口。科研路由现已校验应用会话和资源范围，Key 登录及客户端流程见本文开头的最新说明。
