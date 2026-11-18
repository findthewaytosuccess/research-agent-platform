# Qwen3.8 27B 本地模型下载记录

2026-11-11，已在远程 GPU 服务器完成下载及完整性校验。

| 项目 | 实际结果 |
|---|---|
| 模型仓库 | `unsloth/Qwen3.8-27B-unsloth-bnb-4bit` |
| 用途 | 后续 QLoRA 微调与本地模型实验的预量化底座 |
| 服务器模型目录 | `/data/researchagent/models/Qwen3.8-27B-unsloth-bnb-4bit` |
| 官方固定版本 | `8aa5f05d26b7205477066e1449e0af13f762a299` |
| 仓库文件 | 9 个，合计 22,364,848,128 字节，约 22.36GB / 20.83GiB |
| 权重文件 | `model.safetensors`，22,344,833,801 字节 |
| 权重 SHA256 | `d5ced71fee428687bca87ed1b62a1518e936e8698b180fbba35431ebd31e1a25` |
| 张量数量 | 2,944，safetensors 库只读结构检查通过 |
| 清理后数据盘可用 | 约 148.74GiB，共享盘时点值 |

原始元数据和校验值来自 Hugging Face 官方 API。服务器不能直连该主域，因此配置文件经 hf-mirror 下载；主权重从 ModelScope 的相同内容镜像下载，固定 revision 为 `efd33fc8cf0d2973542650259250be0bf17fd3ed`。两个来源的文件大小与 SHA256 匹配。LFS 文件逐字节计算 SHA256，小文件计算 Git blob SHA1，全部对照官方记录验证通过。

使用 6 路分块续传完成主权重传输。完整校验通过后，已删除本次切换下载源留下的约 1.24GB 未完成缓存；模型目录中没有剩余 `.incomplete` 文件。没有修改其他人的文件或既有 Python 环境。

已验证：

- 本地文件模式下 `AutoConfig`、`AutoTokenizer` 加载成功，`trust_remote_code=False`。
- 中文输入及非 thinking 聊天模板编码正常。
- `model_type=qwen3_5`、架构 `Qwen3_5ForConditionalGeneration` 符合 Qwen3.8 的架构定义。
- 量化为 bitsandbytes NF4 和 double quant；部分模块保留非 4-bit 精度。
- PyTorch 可见 4 张 RTX 3090，CUDA 小矩阵计算通过，支持 BF16。

验证边界：没有把完整模型加载到 GPU，没有执行模型生成、反向传播或微调。现有 `/data/sgflora_exp/venv` 仅用于下载和只读检查；后续训练应建立独立环境，安装并固定所需 bitsandbytes、TRL、Unsloth 等兼容依赖。

服务器记录位置：

- `/data/researchagent/models/Qwen3.8-27B-unsloth-bnb-4bit/DOWNLOAD_VERIFICATION.json`
- `/data/researchagent/logs/official_manifest.json`
- `/data/researchagent/logs/modelscope_manifest.json`
- `/data/researchagent/logs/model_download.log`
- `/data/researchagent/logs/tokenizer_check.json`
- `/data/researchagent/logs/gpu_environment_check.json`
- `/data/researchagent/logs/download_cleanup.json`

本地校验记录备份：`runs/model-download-20261111/`。可复用下载脚本：`scripts/download_local_model.py`，服务器副本位于 `/data/researchagent/scripts/download_local_model.py`。该脚本要求单进程执行，不应同时启动多个下载任务；若已有文件校验不匹配，会停止而不会将其标记为成功。

后续程序使用的路径变量：

```bash
export MODEL_DIR=/data/researchagent/models/Qwen3.8-27B-unsloth-bnb-4bit
```

后续实验设计见项目中的 `docs/LOCAL_MODEL_EXPERIMENT_PLAN.md`。

2026-11-12 更新：已完成双卡真实 GPU 推理及 JSON 输出测试，详见 `docs/GPU_INFERENCE_SMOKE.md`；上文“未加载完整模型”的边界描述对应 2026-11-11 下载验收时点。
