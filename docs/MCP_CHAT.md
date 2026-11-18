# MCP 接入与对话工作台

## 使用界面

```powershell
cd D:\ResearchAgent\ReproProof-Local-Codex
.venv\Scripts\python.exe start.py serve
```

打开 http://127.0.0.1:8765 。界面采用熟悉的聊天布局：左侧研究记录，中央对话，底部输入框，模型选择和资料、MCP、证据抽屉。Enter发送，Shift+Enter换行；支持窄屏侧栏。显示的是实际图节点进度，模型完成后展示回答，没有模拟逐字流式生成。

聊天记录保存在 `runs/chat-history.sqlite`，刷新或正常重启可恢复。最多六条、12000字符历史用于理解追问；历史作为数据，不转为系统指令。上下文改写不能成为数值协议的“用户原文Q”，缺失实验参数仍须原问题或授权资料提供。切换远程模型时不自动发送已有本地模型会话历史。重启中断的任务不会自动重复执行；已生成证据保留。

## MCP 客户端能力

使用官方 `mcp` Python SDK 1.30.0，以兼容现有 Python 3.10 环境。实际联调协商协议版本为 `2025-11-25`，不是宣称实现所有未来规范或可选能力。

已实跑：

- stdio：客户端启动本地服务器，通过标准输入输出交换MCP消息。
- Streamable HTTP：连接配置的远端或回环MCP端点。
- 旧 SSE：兼容旧版SSE传输。
- 初始化、能力协商、分页发现工具/资源/提示模板。
- 工具JSON Schema校验、`tools/call`，保留content、structuredContent与isError。
- 资源读取与提示模板获取；取回模板不会自动执行其中指令。
- 单轮模型工具循环维持同一会话与stdio进程，适合需要跨调用状态的工具。

每次操作有超时和响应大小上限；单会话总时长也有上限。当前不实现OAuth交互登录、服务端sampling请求或任意自定义传输。远端鉴权可通过引用环境变量的headers配置。外部真实私有服务器还需其地址、凭据和权限；本轮联调服务器均在本机。

## 启用示范服务器

网页打开“工具与连接”，点击“启用本地示例”，再“查看能力”。也可用CLI：

```powershell
.venv\Scripts\python.exe start.py mcp-setup-demo
.venv\Scripts\python.exe start.py mcp-inspect --server research-demo
.venv\Scripts\python.exe start.py mcp-call --server research-demo --tool mean --arguments '{"values":[2,2.2,2.4]}'
.venv\Scripts\python.exe start.py mcp-read --server research-demo --uri research://protocol
.venv\Scripts\python.exe start.py mcp-prompt --server research-demo --name compare_evidence --arguments '{"topic":"thermal conductivity"}'
```

默认配置为 `runs/mcp.servers.json`；模板为项目根目录 `mcp.servers.example.json`。`mcp-setup-demo` 保留已有同名配置，不覆盖用户服务器。

让模型实际选择工具：

```powershell
.venv\Scripts\python.exe start.py ask --provider deepseek --no-network --embedding lexical --mcp-server research-demo --question "请用MCP mean工具计算2、2.2、2.4的均值，并说明工具结果的限制。"
```

网页勾选“用于本次研究”相当于本轮选择服务器。模型只能从该服务器 `auto_tools` 明确允许的工具中选择，默认最多三次调用。自动选择和执行结果保存到 `mcp-results.json`，模型摘要保存到 `mcp-summary.json`，图轨迹仍为 `graph-trace.json`。

## 配置自己的服务器

配置文件是本客户端格式；MCP规范本身并不规定各应用的配置文件字段。可在网页编辑器保存完整配置：

```json
{
  "version": 1,
  "servers": {
    "my-server": {
      "transport": "streamable_http",
      "url": "https://your-server.example/mcp",
      "enabled": true,
      "headers": {"Authorization": "MY_MCP_AUTH_HEADER"},
      "allowed_tools": ["search"],
      "auto_tools": ["search"],
      "timeout_seconds": 20
    }
  }
}
```

将 `MY_MCP_AUTH_HEADER` 配置为服务需要的完整请求头值（例如Bearer凭据），不要把值写进JSON、聊天或报告。`env` 与 `headers` 的值均为环境变量名称引用。stdio的 `{python}` 指当前项目解释器、`{root}` 指项目目录；`args` 是参数数组，不执行拼接shell字符串。stdio服务器以当前用户权限运行，并非容器隔离，需使用可信服务器代码。不要把凭据写入命令参数。

`allowed_tools` 控制手动调用，`auto_tools` 必须是其子集。程序不会因为服务端标注readOnlyHint就自动授予权限。子进程默认只获得必要运行环境，不继承DeepSeek/Jev密钥；确有需要的变量须逐项显式引用。远程端点要求HTTPS，回环测试可HTTP，不跟随重定向。

## 工具结果与科学证据

MCP规范统一了连接与调用，不会自动证明工具计算正确。示范mean返回 `mean=2.2,count=3`，标注 `tool_observation_only`；MCP结果的 `verification_recomputed=false`。现有CSV/ODE等受审核适配器的独立重放仍保留。报告和界面不会把MCP的isError=false解释为科学结论已证实。

已测试失败：未授权工具、无效参数、超时、服务端isError、模型未调用工具却声称完成、预算耗尽及清理过程中的异常。失败决定与参数保留在轨迹，不伪造回执。

参考：[官方Python SDK](https://github.com/modelcontextprotocol/python-sdk/tree/v1.x)、[MCP 2025-11-25规范](https://modelcontextprotocol.io/specification/2025-11-25)、[工具定义](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)。
