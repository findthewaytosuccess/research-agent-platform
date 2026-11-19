# Pi RPC 与科研计算环境

本机验证 Node v24.18.0、官方 @earendil-works/pi-coding-agent 1.5.2、quickjs-wasi 3.6.2 和 Python 3.10.11。提交中的 integrations/pi/package-lock.json 固定依赖版本与 npm 完整性值。运行 `python scripts/setup_project_executor.py --install` 在本项目 .tools 下准备可选工具；查看已装版本用 `python scripts/setup_project_executor.py`。业务服务使用原模型档案，公开样例实测模型 ID 为 deepseek-flash。可用 REPROPROOF_PI_HOME 指向另一套同版本安装。本机 local 模型的真实 RPC 联调待服务可用。

每个任务版本有自己的工作区和 Pi 会话 ID。适配器先启动输出读取，再发送带请求 ID 的 JSONL prompt。收到对应接受回执后仍等 agent_settled；handled 单独结束；agent_end 不充当最终完成。运行错误、已发生的文件改动、调用和用时有单独记录。Windows Job Object 归属任务自己的进程树，取消先发 abort 再有限等待。Linux 进程组路径尚未在本机验收。

Pi 使用 inspect_project、write_module、test_project 三个科研工具。源码可以由多个 CommonJS 模块构成，开发试跑与正式执行使用独立 QuickJS WebAssembly 实例。数据和源码通过 JSON 输入传递。Pi 工具与 Python 用户插件是两类接口。模型凭据仅在任务子进程环境传递，导出过滤本机 Pi 会话目录。默认关闭自动发现扩展、MCP、环境项目指令和系统 shell 工具。

共享账本在发请求前检查剩余能力，在收到 Pi 助手响应时登记供应商用量。Pi 自身的请求与 token 限额属于事件驱动的软限制，在途请求可超额或缺计量。科学报告分别给出已计量 token 和超额任务。开发、代码复查、修订和最终核验使用同一父账本。正式执行单线程 CPU，禁止使用 GPU；Windows 的新回执另记可取得的进程 CPU 时间。旧批次无逐阶段 CPU 时间。

接口依据见 [Pi 官方 RPC](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/rpc.md) 和 [QuickJS WASI](https://github.com/vercel-labs/quickjs-wasi)。
