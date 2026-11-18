# Qwen3.8 27B GPU 推理实测

2026-11-12，在服务器 wk2022 上完成了真实 GPU 文本生成。模型为已经校验的 `unsloth/Qwen3.8-27B-unsloth-bnb-4bit`，revision `8aa5f05d26b7205477066e1449e0af13f762a299`。

## 结果

- 使用 GPU 0、1 两张 RTX 3090，全部模型参数位于 `cuda:0` 或 `cuda:1`，没有 CPU/disk 参数卸载。
- 实际加载了 352 个 bitsandbytes Linear4bit 模块。
- 本次模型加载耗时 17.77 秒；此数值包含本次环境的文件缓存条件，不代表所有冷启动。
- 中文生成与 JSON 工具选择两个短输入测试均通过，没有命中输出长度上限。
- 测试进程已结束，四张卡均恢复至约 15MiB 已用显存、0% GPU 利用率；未留下常驻推理服务。

| 测试 | 输入 token | 生成 token | 生成耗时 | 含输入处理的平均速度 |
|---|---:|---:|---:|---:|
| 中文解释 | 39 | 39 | 12.22 秒 | 3.19 token/s |
| JSON 工具选择 | 104 | 32 | 7.23 秒 | 4.42 token/s |

上述 token 数包含生成序列中的终止 token。速度包含输入处理和首次运行开销，并非专门测量的稳态解码吞吐。

两次生成中的最高 PyTorch allocated 显存：GPU 0 为 7.26GiB，GPU 1 为 14.08GiB；最高 reserved 显存分别为 7.34GiB、14.27GiB。这些数字不含所有 CUDA 上下文开销，不等同于 nvidia-smi 的进程总占用。

中文测试提问：请用一句话解释科研结论为什么需要独立核验。模型原始回答：

> 独立核验通过排除单一研究中的系统性偏差、数据错误及偶然性，确保科研结论的客观性、可重复性与可靠性，从而为科学知识的累积提供坚实可信的基础。

这条回答用于确认中文生成正常，不构成科学正确性评审；其中“确保”等表述仍需要更严格的内容评测。

工具测试提供“已阅读资料、数据存在、候选 C1 尚未预检”的状态，以及 inspect_case/report 两种可用动作。模型实际输出被直接按 JSON 解析，未做 Markdown 清理或内容修复：

```json
{
  "action": "inspect_case",
  "arguments": {
    "case_id": "C1"
  }
}
```

## 运行配置

| 项目 | 值 |
|---|---|
| 专用环境 | `/data/researchagent/venv-infer` |
| PyTorch | `2.6.0+cu124` |
| Transformers | `5.16.1` |
| bitsandbytes | `0.48.2` |
| Accelerate | `1.15.0` |
| tokenizers | `0.23.2` |
| 模型类 | `Qwen3_5ForConditionalGeneration` |
| 加载方式 | `device_map=balanced`，每卡规划上限 20GiB |
| 精度与注意力 | 文件自带 NF4 双重量化，FP16 计算，SDPA |
| 生成方式 | 非 thinking、贪心生成、启用 KV cache |
| 网络与自定义代码 | `local_files_only=True`，`trust_remote_code=False`，离线模式 |

推理环境通过 `researchagent_shared_runtime.pth` 只读复用 `/data/sgflora_exp/venv/lib/python3.10/site-packages` 中的既有依赖，并将 bitsandbytes 单独安装到新环境。没有升级原环境。它不是一份完全独立复制的依赖集合；原共享环境发生变化后应重新验证。

最初的清华 PyPI 镜像下载停滞，已停止该任务。随后从官方 PyPI 获取 wheel，下载及传输后分别校验 SHA256，再使用 `--no-deps --no-index` 离线安装。wheel SHA256：`cd289562cb7308ee2a707e6884fecca9bbbcfc9ec33a86df2a45e0779692c1a3`。

## 复跑与证据

服务器运行命令如下。每次使用新的输出目录，保留原测试记录：

```bash
CUDA_VISIBLE_DEVICES=0,1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
TOKENIZERS_PARALLELISM=false HF_HOME=/data/researchagent/cache/huggingface \
/data/researchagent/venv-infer/bin/python -u \
  /data/researchagent/scripts/gpu_inference_smoke.py \
  --model /data/researchagent/models/Qwen3.8-27B-unsloth-bnb-4bit \
  --out "/data/researchagent/logs/gpu-smoke-$(date +%Y%m%d-%H%M%S)"
```

服务器证据目录：`/data/researchagent/logs/gpu-smoke-20261112/`，包含 `result.json` 和 `run.log`。本地备份：`runs/gpu-inference-20261112/`，另有 `gpu_after.txt` 和安装包来源/哈希记录。可复用脚本为 `scripts/gpu_inference_smoke.py`。

本次证明双卡短输入 GPU 推理可以运行，并能输出一个正确的结构化动作。尚未验证完整科研智能体流程、长上下文、单卡推理、常驻 HTTP 服务或微调反向传播；推理显存不能直接作为训练显存结论。
