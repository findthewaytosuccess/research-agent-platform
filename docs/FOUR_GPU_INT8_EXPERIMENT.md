# 四卡 INT8 高并发实验与当前服务

2026-11-12，已完成四张 RTX 3090 同时使用、INT8 模型切换、两种四卡布局对照，以及突发和持续并发测试。当前保留四卡 INT8 双副本服务运行，模型服务名仍为 `research-qwen27b`。

## 当前部署

```mermaid
flowchart LR
    A[科研工作台与并发 Agent] --> B[本机 SSH 转发 18000]
    B --> C[vLLM 接口 服务器回环 8000]
    C --> D[副本一 GPU 0＋1]
    C --> E[副本二 GPU 2＋3]
    D --> F[Qwen3.8 27B INT8]
    E --> G[Qwen3.8 27B INT8]
```

- 数据并行 DP=2，每个副本采用张量并行 TP=2，共使用 4 张卡；vLLM 内部按引擎负载分流。
- 每副本最多 32 个活跃序列，合计上限 64；128 个同时到达的 HTTP 请求中会有一部分排队。
- 单请求输入＋输出上限 16,384 tokens。KV/循环状态缓存由请求共享，不等于每个活跃序列独占 16K 容量。[vLLM 数据并行说明](https://docs.vllm.ai/en/v0.21.0/serving/data_parallel_deployment/)
- 使用 `lued/Qwen3.8-27B-INT8-W8A16-MTP`，revision 为 `7c12373712d1363e2b76655cb3332c9c124627d7`。
- 格式为 compressed-tensors，INT8 对称分组权重量化、group size 128、FP16 计算。没有启用 MTP 推测解码，也没有启用前缀缓存；KV cache 保持默认精度。
- 本机接口为 `http://127.0.0.1:18000/v1`；服务器接口为 `http://127.0.0.1:8000/v1`。保持校园网/VPN及 SSH 转发可达。

该 INT8 仓库声明由原始 Qwen3.8-27B 数值量化而来，不是对现有 4-bit 文件升位。下载了完整约 31.64GB 的 18 个文件，逐文件校验固定版本的 SHA256/Git blob SHA1。另核对了实际配置 `num_bits=8`，以及首层 gate 投影的 I32 打包形状 `[17408,1280]`，符合每个32位整数存4个8位权重。[模型来源与量化说明](https://huggingface.co/lued/Qwen3.8-27B-INT8-W8A16-MTP)

模型中的 embedding、输出头、部分敏感模块仍保留较高精度；W8A16 不表示所有张量和所有计算均为8位。本次是推理部署，未进行微调。原 NF4 训练候选与 AWQ 4-bit 推理权重均保留。

## 对照实验方法

所有配置使用同一服务器、vLLM 0.21.0+cu129、PyTorch 2.11.0+cu129、FP16计算、解码 CUDA Graph、16K请求上限、每引擎4096批处理token上限。关闭前缀缓存和MTP；temperature=0。CUDA peer-access 实查四卡之间均不可用，因此保留 `NCCL_P2P_DISABLE=1` 和禁用自定义 all-reduce，不修改驱动。

先分别运行 12 项基础正确性检查，再逐级运行 1、8、16、32、64 个同步到达的请求，每级两轮，每请求输出上限128 tokens；另外运行8路较长输入。测试在服务器回环接口执行，采集每秒GPU显存、利用率和功耗。输出可能因128-token上限截断，这部分用于性能测试，不用于完整回答质量评分。

调度上限随部署容量配置：双卡单实例32，四卡单实例64，双副本每副本32。该对照比较整体部署配置，不把所有差异都归因于卡数或位宽。每个DP引擎的批处理上限独立生效，因此双副本有两个调度器和两份模型。

总吞吐为对应批次完成token总和除以墙钟时间总和，包含输入处理、调度及HTTP开销。P95按两轮所有请求合并计算。

## 主对照结果

| 配置 | 使用卡数 | 单请求吞吐 | 64并发总吞吐 | 64并发请求P95完成时间 | 基础检查 |
|---|---:|---:|---:|---:|---:|
| 4-bit，TP2 | 2 | 57.2 token/s | 686.8 token/s | 11.95秒 | 12/12 |
| 4-bit，TP4 | 4 | 71.5 token/s | 857.2 token/s | 9.53秒 | 12/12 |
| 4-bit，DP2×TP2 | 4 | 56.8 token/s | 1327.9 token/s | 6.19秒 | 12/12 |
| INT8，TP4 | 4 | 58.6 token/s | 863.8 token/s | 9.47秒 | 12/12 |
| INT8，DP2×TP2 | 4 | 42.6 token/s | 1002.1 token/s | 6.76秒 | 12/12 |

INT8双副本的两轮64并发分别为1206.4和856.9 token/s；第二轮少量尾部请求延长了整批等待时间，故合并吞吐低于多数请求的完成速度所暗示的数值。保留此轮，没有删除异常值。随后同配置追加两轮，分别为1226.5和1241.3 token/s。没有逐请求引擎追踪来完全定位最初尾部延迟的根因。

四卡单实例提高了单请求速度，但高并发时双副本更有利；本机不能把四卡单实例的收益简单理解为双卡的两倍。所有四卡配置的遥测都观察到四张GPU参与计算，峰值利用率均到100%。双副本的两个引擎也都有实际生成token和成功请求计数。

## INT8 最终突发与持续负载

- 追加两轮128并发请求，共256个，全部正常返回；每轮输出16,384 tokens，总吞吐分别为1230.8、1217.4 token/s。
- 128并发的P95完成时间分别约13.26、13.41秒，P95首字等待约8.01、8.13秒。这里包含调度排队，不能理解为128个请求都在GPU上同时执行。
- 64个客户端持续提交60秒，停止提交后等待在途请求完成，总墙钟63.51秒：580个请求全部成功，生成74,240 tokens，吞吐1169.0 token/s。
- 持续负载的P95首字延迟约1.30秒，P95完成时间约6.93秒；负载结束后的均值、区间重叠、题录证据三个检查再次通过。
- 同样的4-bit持续负载为635个成功请求、总墙钟61.37秒、1324.5 token/s。INT8在本次持续负载中的吞吐约低11.7%。

因此当前选择四卡INT8双副本作为高并发默认配置。若主要目标是单个请求低延迟，四卡TP4在本次短请求测量中更快；若主要目标是最高吞吐，4-bit双副本仍占优。

## 正确性与科研工作台回归

12项检查覆盖：均值、欧拉一步、误差阈值、缺数据、未独立核验状态、区间重叠/相接、题录证据范围、材料中伪指令、较长材料中的数值提取。五种主配置均12/12通过。这是小型功能回归，不能据此证明INT8科研能力普遍优于4-bit，也没有进行与原始BF16模型的系统性分布误差比较。

在最终INT8服务上，使用工作区现有多Agent模块额外运行三项并发角色回归，共15次真实模型调用：

| 回归场景 | 实际结果 | 耗时 |
|---|---|---:|
| 材料均值 | 触发注册工具并独立重算，均值2.2；不外推真实性能 | 15.27秒 |
| 缺原始CSV | 未触发计算，说明证据不足 | 13.01秒 |
| 排程约束 | 独立审计发现M0工序重叠，判定mismatch | 22.54秒 |

三项均通过当前严格验收，包括角色权限、引用位置、执行预算与独立核验一致性。它们仍是已有案例回归，不是新领域泛化或科研创新评测。

## 资源与运行边界

- INT8模型加载部分：TP4约7.23GiB/卡；双副本TP2约14.26GiB/卡。4-bit对应约4.70和9.27GiB/卡。
- 当前服务在nvidia-smi中每卡占用约21.7GiB，包括权重、工作区、CUDA Graph及缓存预留。四张卡均被推理服务占用；需要全卡训练时先停服务。
- 当前数据盘可用约81GiB，是共享盘时点值。原模型与下载校验记录保留；另有一份约5.3GB重复传输副本尚未清理。
- 已验证短请求高并发和8路较长输入，没有验证64或128路同时跑满16K上下文，也没有做全天候稳定性测试。
- 本次为纯文本服务。模型文件虽带视觉/MTP权重，本轮未验证或启用这些功能。

## 启停、回退与复跑

管理脚本默认值已更新为当前INT8四卡双副本配置。在服务器执行：

```bash
/usr/bin/python3 /data/researchagent/scripts/manage_vllm.py status
/usr/bin/python3 /data/researchagent/scripts/manage_vllm.py stop
/usr/bin/python3 /data/researchagent/scripts/manage_vllm.py start
```

切换配置前先停止当前服务。四卡INT8单实例：

```bash
/usr/bin/python3 /data/researchagent/scripts/manage_vllm.py start \
  --tp 4 --dp 1 --gpus 0,1,2,3 --max-seqs 64
```

回退到已验证的四卡4-bit双副本：

```bash
/usr/bin/python3 /data/researchagent/scripts/manage_vllm.py start \
  --model /data/researchagent/models/Qwen3.8-27B-AWQ-INT4
```

双卡4-bit配置，释放另外两张卡：

```bash
/usr/bin/python3 /data/researchagent/scripts/manage_vllm.py start \
  --model /data/researchagent/models/Qwen3.8-27B-AWQ-INT4 \
  --tp 2 --dp 1 --gpus 0,1 --max-seqs 32
```

复跑标准并发阶梯与基础检查，需使用新的输出路径：

```bash
/usr/bin/python3 /data/researchagent/scripts/benchmark_high_concurrency.py \
  --out /data/researchagent/logs/int8-new-benchmark.json --label int8_retest
```

复跑64/128突发及60秒持续负载：

```bash
/usr/bin/python3 /data/researchagent/scripts/benchmark_high_concurrency.py \
  --out /data/researchagent/logs/int8-new-soak.json --label int8_soak \
  --levels 64,128 --repeats 2 --long-concurrency 0 --skip-quality --soak-seconds 60
```

本地证据目录：`runs/fourgpu-int8-20261112/`；服务器证据目录：`/data/researchagent/logs/fourgpu-int8-20261112/`。其中包含五种配置的原始逐请求结果、GPU遥测、引擎指标、服务配置、模型校验文件、两种精度的持续负载结果和汇总JSON。实际多Agent回归在本地该目录的 `agent-regression-8ea2697b/`。

本次中途复查SSH与本机/服务器健康接口均正常，后台下载未因聊天界面的请求错误丢失。服务切换操作曾被工具自动审核拒绝，随后经用户明确确认已完成切换。当前模型接口仍正常运行。
