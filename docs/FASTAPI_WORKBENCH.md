# FastAPI 科研工作台

在项目根目录使用项目 Python 环境安装 `requirements.in`，或按已有 Windows 锁文件安装固定版本。默认启动命令为 `python start.py serve`，打开 http://127.0.0.1:8765/ 。已有用户指定原来的 `--out` 即可继续使用原工作区。工作台从该目录读取 SQLite 会话、文献库、私有附件、研究版本和实验登记库。

```powershell
.\.venv\Scripts\python.exe start.py serve --out runs --port 8765
```

也可以直接使用 ASGI 工厂。独立启动时，`REPROPROOF_WORKSPACE` 指定工作区，默认为当前目录下的 `runs`。同一个工作区使用一个服务进程；后台作业队列、并发控制与进度查询共用进程内状态。

```powershell
$env:REPROPROOF_WORKSPACE = 'runs'
.\.venv\Scripts\python.exe -m uvicorn reproproof.web:create_app --factory --host 127.0.0.1 --port 8765 --workers 1 --no-proxy-headers
```

### 接口与模块

打开同一地址的 `/docs` 可以查阅并试用接口，`/openapi.json` 提供机器可读契约。Swagger UI 的 JavaScript 和 CSS 从本机加载。所有写请求需要同源 Origin 和 JSON 内容类型，上传大小和私有资料访问规则由工作台继续检查。

| 路由模块 | 主要入口 |
|---|---|
| `reproproof/api/chat.py` | 会话、上传、条件、进度、记忆、聊天回合和普通作业 |
| `reproproof/api/research.py` | 深度研究、版本状态、原始实验工件、研究包和复现 |
| `reproproof/api/library.py` | 文献检索结果的保存、元数据更新、全文下载及 PDF 补录 |
| `reproproof/api/authoring.py` | idea、模板、写作、排版、绘图、取消和产物 |
| `reproproof/api/workspace_routes.py` | 首页、静态资源、目录、研究能力、MCP 和工件下载 |

`POST /api/turns` 默认返回完整 JSON。实时客户端发送 `Accept: application/x-ndjson`，按行读取 start、accepted、reset、delta 和 done 事件；error 表示本次连接未正常交付最终回执。断线重试应使用相同的 chat_id、request_id 和请求内容。长研究返回 job_id 后，仍可在同一会话继续聊天。

### 复演

```powershell
python -m unittest discover -s tests -p test_fastapi_workbench.py -v
python -m unittest discover -s tests -p test_chat_stream.py -v
python scripts/validate_clean.py --timeout 1500
```

嵌入式脚本仍可使用 `WorkbenchServer(root, out, 0)`、`serve_forever()`、`shutdown()` 和 `server_close()`。端口 0 由操作系统分配，可通过 `server_port` 或 `server_address` 读取。该入口与独立 Uvicorn 启动方式使用相同的 FastAPI 路由。
