# Qwen3.8 27B vLLM 部署与并发实测

更新：服务现已升级为四卡INT8双副本，当前配置、启停与完整对照见 [四卡INT8实验](FOUR_GPU_INT8_EXPERIMENT.md)。本文以下内容保留为原两卡AWQ部署记录。

2026-11-12，已在 wk2022 的两张 RTX 3090 上部署 vLLM 推理服务，完成流式、JSON、长输入、并发请求和现有科研工作流验收。服务保持运行；没有开始微调。

## 当前访问方式

| 项目 | 值 |
|---|---|
| 本机接口 | `http://127.0.0.1:18000/v1`，经已建立的 SSH 转发 |
| 服务器接口 | `http://127.0.0.1:8000/v1`，仅监听服务器回环地址 |
| 模型服务名 | `research-qwen27b` |
| 推理模型 | `cyankiwi/Qwen3.8-27B-AWQ-INT4` |
| 权重版本 | `e3a700906e6a73ba4290b1873dc2ba8198527ab5` |
| 服务器模型路径 | `/data/researchagent/models/Qwen3.8-27B-AWQ-INT4` |
| 训练用 NF4 底座 | 原路径保留，未修改 |
| GPU | 0、1，两卡张量并行；2、3 保持空闲 |
| 上下文配置上限 | 16,384 tokens，输入与生成合计 |
| 同时调度序列上限 | 8 |
| 输入范围 | 纯文本；本轮不提供图片/视频推理 |

SSH 转发依赖电脑到校园服务器的连通性。离开校园时仍需相应校园网/VPN 访问条件。转发中断后可重新运行：

```powershell
ssh -N -o ServerAliveInterval=30 -o ExitOnForwardFailure=yes -L 127.0.0.1:18000:127.0.0.1:8000 iid_cxy@202.117.43.4
```

在项目命令所在 PowerShell 中设置：

```powershell
$env:LOCAL_BASE_URL = "http://127.0.0.1:18000/v1"
$env:LOCAL_MODEL_NAME = "research-qwen27b"
python start.py research --provider local --question "材料 A 的均值是否为 2.2？" --source examples/open_question/field_note.md --source examples/open_question/review_note.md --case examples/table/mean.json
```

接口兼容现有 `planner.live_client('local')`。本次通过运行时环境变量完成 CLI 验收，没有改动工作台的核心业务代码，也没有将 Web 界面的默认 provider 自动改为 local。

## 实测性能

在服务器本机回环接口上测试，非 thinking、temperature=0，流式响应。每个并发等级重复两轮；每个性能请求生成 128 tokens，部分回答在该长度截断，这些请求用于吞吐测试而非完整回答质量评测。总吞吐按两轮输出 token 总和除以两轮墙钟总时间计算，含输入处理和 HTTP 调用开销。

| 同时请求数 | 请求总数 | 当前总吞吐 | 每轮平均耗时 | 同模型不开 CUDA Graph 时 |
|---|---:|---:|---:|---:|
| 1 | 2 | 56.84 token/s | 2.25 秒 | 8.38 token/s |
| 4 | 8 | 186.14 token/s | 2.75 秒 | 35.60 token/s |
| 8 | 16 | 326.73 token/s | 3.13 秒 | 68.36 token/s |

全部 26 个并发性能请求正常返回，另外 5 个预热/功能请求也成功。开启解码 CUDA Graph 后，同一 AWQ 模型、相同测试负载的单路吞吐提高约 6.78 倍，8 路总吞吐提高约 4.78 倍。

与之前 Transformers 测试相同的两条短问题：

| 问题 | 之前 Transformers＋NF4 | 当前 vLLM＋AWQ＋CUDA Graph |
|---|---|---|
| 中文解释独立核验 | 39 tokens / 12.22 秒，3.19 token/s | 35 tokens / 0.73 秒，48.02 token/s |
| JSON 工具选择 | 32 tokens / 7.23 秒，4.42 token/s | 32 tokens / 0.68 秒，47.23 token/s |

当前两条短问题首字延迟约 0.17 秒。整体方案的速度比此前短测约高 11～15 倍；此比较同时改变了量化格式、运行时及预热条件，不是“只更换 vLLM”的严格消融。上表的 eager/graphs 对照使用相同 AWQ 模型，能更直接反映 CUDA Graph 的作用。

另测试 3,074-token 的合成科研资料输入，生成 59 tokens，首字约 2.70 秒，总耗时 3.65 秒，正常结束。16K 是配置上限，尚未测试 8 路同时跑满 16K，也没有做长时间稳定性压测。

普通提示和 `response_format={"type":"json_object"}` 均返回了可直接解析且语义正确的工具动作：

```json
{"action":"inspect_case","arguments":{"case_id":"C1"}}
```

## 科研工作流验收

通过本机 SSH 转发调用远程模型，真实运行了项目现有材料统计案例：

`read_lines → inspect_case → hypothesize → design_experiment → execute → verify → report`

7 次模型调用、7 个工具动作，工作流耗时约 43.52 秒，`plan.errors=[]`。独立核验器从冻结数据重算，确认指定三条记录的均值为 2.2，子主张为 supported、`verification_recomputed=true`。模型停止说明将结论限定为指定记录的算术均值，指出合成材料与测量条件缺失不能证明真实材料性能差异。

总研究问题仍为 `pending_verification`，这与子统计主张核验通过并不矛盾。本次只是一个真实流程案例，不代表科研能力评测已经完成。

工作流产物：`runs/vllm-20261112/workflow/study-751a632e46c040e88b41aeba1a02c7df/`。

## 已验证的运行配置

- vLLM `0.21.0+cu129` 官方 CUDA 12.9 构建，PyTorch `2.11.0+cu129`、Transformers `5.16.1`。
- 专用完整环境 `/data/researchagent/venv-vllm`；没有升级旧训练或 Transformers 推理环境，没有升级服务器驱动。
- 压缩格式为 compressed-tensors，AWQ INT4、group size 32，FP16 计算；vLLM 日志确认选择 MarlinLinearKernel、FlashAttention 2、Triton/FLA GDN prefill kernel。
- 张量并行 TP=2，`max_num_seqs=8`、`max_num_batched_tokens=2048`、`gpu_memory_utilization=0.88`。
- 编译配置 `{"mode":0,"cudagraph_mode":"FULL_DECODE_ONLY"}`：解码使用完整 CUDA Graph，未启用 Torch Inductor 编译。实际图捕获成功，每卡图内存约 0.10GiB。
- 默认关闭 thinking，关闭前缀缓存；因此上述吞吐不依赖重复提示的前缀缓存命中。
- 禁用自定义 all-reduce，使用 NCCL，`NCCL_P2P_DISABLE=1`。当前两卡无 NVLink。
- 已补齐服务进程 PATH 和 CUDA_HOME，使其能找到专用环境中的 ninja 与系统现有 CUDA 12.9 nvcc。首次采样内核编译耗时数分钟，完成后会复用缓存。

每卡模型加载部分约 9.27GiB。服务运行时 nvidia-smi 每卡约占 21.3GiB，包含 KV/状态缓存与工作区预留；不能把它当成权重本身的大小。开始占用全部四卡的训练前，应停止此服务。

现有 Unsloth NF4 在此 vLLM 版本的融合层加载阶段触发形状断言，因此没有强行修改其权重。新增 AWQ 版本声明基于相同原始 `Qwen/Qwen3.8-27B`，但属于另一量化版本，不能据速度测试推断与 NF4 完全等质。18 个仓库文件已按 Hugging Face 固定版本的 LFS SHA256/Git blob SHA1 校验，权重镜像的哈希也已核对。

## 启停和复跑

在服务器上执行：

```bash
/usr/bin/python3 /data/researchagent/scripts/manage_vllm.py status
/usr/bin/python3 /data/researchagent/scripts/manage_vllm.py stop
/usr/bin/python3 /data/researchagent/scripts/manage_vllm.py start
```

管理脚本只停止与本项目解释器和模型服务名匹配的进程组，遇到端口被其他服务占用会拒绝替换。服务是后台进程，断开当前 SSH 会话后仍可运行；服务器重启后需手动启动，未配置开机自启。

复跑测速时应避开其他模型请求，并使用新的输出文件：

```bash
/usr/bin/python3 /data/researchagent/scripts/benchmark_local_server.py \
  --base-url http://127.0.0.1:8000/v1 --model research-qwen27b \
  --out /data/researchagent/logs/vllm-benchmark-new.json
```

本地脚本：`scripts/manage_vllm.py`、`scripts/benchmark_local_server.py`、`scripts/install_vllm.sh`。安装脚本固定官方 cu129 wheel；默认 PyPI v0.21 二进制依赖 CUDA 13，不适合直接配本机现有驱动。安装包来源和 SHA256 已保存在 `runs/vllm-20261112/vllm-wheel.json`。

服务器日志及配置：`/data/researchagent/logs/vllm-20261112/`。本地证据：`runs/vllm-20261112/benchmark-eager.json`、`benchmark-graphs.json`、`summary.json`、`requirements.freeze.txt`、`AWQ_DOWNLOAD_VERIFICATION.json` 和工作流目录。
