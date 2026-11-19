# 本地科研工作流 Runtime V1

P1 的 `plan-task` 仍只保存提案。要实际执行，本地操作者依次登记精确版本、提交执行绑定、显式启动。运行时面向单用户、本地文件系统，依赖项目已有 Python、Matplotlib、NumPy、pypdf、Pillow，Windows 另需已安装的 pywin32。完整示例使用 DejaVu Sans，合成输入和全新的输出根。

```powershell
.\.venv\Scripts\python.exe scripts/demo_research_workflow.py --out runs/my-runtime-demo
```

打开该目录的 `D1/report-view.md`。相邻文件有正式 report.md、claims.json、evidence_index.json、summary.json、PNG/SVG/PDF 和 manifest.json。D1 用 2/4/6 对照预设值 4，D2 对照 5，D3 使用新登记的 2/4/12。demo.json 列出本次生成的真实 ID、版本引用及导出文件。

## 输入与执行授权

所有命令使用公共参数 `--registry PATH --project-id ID`。以下仅展示额外参数。帮助可以离线查看。新库一次建立所有表。仓库中没有旧 P2-A 登记库实现，故无 workflow-init 迁移入口。旧 research、RAG、LangGraph 数据库继续使用各自原有格式。

| 命令 | 额外参数和结果 |
|---|---|
| artifact-init | 初始化全新登记目录，同一目录只属于一个项目 |
| artifact-register-plan | --plan FILE，导入完整 P1 plan.json |
| artifact-register | --key KEY --file FILE，可带 --plan-ref REF 和重复的 --depends-on REF |
| artifact-show / artifact-check | --ref REF，分别展示元数据或核查自身及直接引用 |
| artifact-list | 可选 --key KEY，按 key 和数值版本排序 |
| evidence-register | --spec FILE，登记精确文本片段或 JSON Pointer |
| evidence-show / evidence-check | --evidence-id UUID，取得不可变记录或复核当下定位 |
| evidence-import-rag | --rag-db PATH --store-key KEY --document-id ID --version-id ID --chunk-id ID |
| workflow-create | --binding FILE --request-key KEY，只创建 queued 运行 |
| workflow-start | --run-id UUID，记录 CLI 授权并前台执行 |
| workflow-status / workflow-resume / workflow-cancel | --run-id UUID，查账本、按原冻结范围恢复或请求取消 |
| workflow-events | --run-id UUID，可选 --after-seq N 和 --limit N，事件升序 |
| workflow-list | 可选 --before-seq N 和 --limit N，运行创建序号降序 |
| artifact-lineage | --ref REF，可选 --max-depth 1..20 和 --limit 1..500，truncated 表示遍历截断 |
| workflow-export | --run-id UUID --out NEW_PATH，可导出当前已接受部分 |

完整可编辑 binding 示例由 Demo 实际生成在 `inputs/D1.json`。可将其中 project_id、plan_ref、artifact_ref 换成自己的登记返回值，并按自己的 P1 节点改写全部 bindings。任务 ID 无须叫 T1–T5。对于其他节点类别，需要新计划或未来受审核 handler。澄清计划不能创建运行。question_resolutions 必须逐索引回答全部 open_questions。

| handler | P1 kind | 输入端口 → 正式输出 |
|---|---|---|
| text_excerpt.v1 | evidence_review | text → excerpts |
| table_mean.v1 | experiment_execution | table → bundle、observation、native_verification、receipt |
| replay_table.v1 | independent_verification | bundle → verification |
| plot_table.v1 | scientific_plotting | table、verification → figure |
| render_report.v1 | report_writing | excerpts、observation、verification、figure → report、claims、evidence_index、summary |

例如下面是 plot 节点的 binding 示意，实际表格 ref 必须与运行计算、重放引用的版本完全相同。T3 必须是此节点的直接前驱。

```json
{"task_id":"T4","handler":"plot_table.v1",
 "inputs":{"table":{"artifact_ref":"00000000-0000-4000-8000-000000000002@1"},
           "verification":{"task_id":"T3","slot":"verification"}},
 "parameters":{"x_column":"sample","y_column":"value","x_unit":"index","y_unit":"dimensionless",
               "title":"TEST FIXTURE measurements","data_kind":"test_fixture"}}
```

输入规格使用严格 UTF-8 JSON。重复键、非有限数值及超深结构会被拒绝。CSV 可含 UTF-8 BOM，最大 8 MiB、10 万条记录、64 列。数值须有限，绘图横轴不可重复。H2 使用原生平均值适配器，H3 从集合快照重建原包并独立重放。协议容差同绘图的零转换容差分别记录。观测值与 Decimal 复算不一致时阻断；一致但偏离预设值时保留 mismatch，技术流程可成功。图稿须为已发布 completed，并复核输入身份、绘图数表、候选清单和文件格式。

## 版本、证据与报告

新 registry.sqlite3 记录元数据；blob 路径按 SHA-256 寻址。普通 key 的版本固定在 `UUID@N`，幂等比较包含字节、计划和依赖。设置新上游版本后，旧运行仍读取原 ref。外部普通文件最多 32 MiB。登记及导出不能位于已有科研产物内部。稳定读取比较文件身份、mtime、size；它不提供文件系统级事务快照。不可变指运行时没有更新旧版本的业务接口。

例如文本定位 spec 为 `{"evidence_schema_version":1,"artifact_ref":"UUID@1","selector":{"type":"text_span","char_start":0,"char_end":12}}`。字符索引是 Python Unicode 的零基半开区间，保留 BOM/CRLF。JSON selector 可用 `{"type":"json_pointer","pointer":"/replay_result/metrics/checked_value"}`；空串代表整个值，~0/~1 转义，值摘要取规范 JSON UTF-8 字节。

RAG 导入按文献、版本和片段三者精确关联，重算原文 SHA 和字符范围。仅使用显式给定的 SQLite 文件和一个 mode=ro 读事务。WAL 模式的旧库若缺少已有的 -wal/-shm，返回 RAG_READONLY_UNAVAILABLE，避免在原资料目录创建侧文件。可在原文库正常打开且已有可读侧文件时导入。导入后的证据依赖新登记的全文字节，摘要保持 abstract。

工件 record 的 provenance_status=declared。Production 的 runtime_observed 记录交付给固定处理器的输入及父进程接受的输出。Evidence 的 located 说明引用定位成功，Claim 的 cites/derived_from 关联原文与计算字段。scientific_status=not_assessed。报告中的引用与导出清单可用来复核数值和出处。导出保留原生文件字节，其中可能包含原运行的本机路径；展示副本使用相对链接。导出包包含运行数据，请按项目资料权限使用。

## 并发、失败与恢复

每个登记根用独立 scheduler.lock.sqlite3 的写事务持有调度锁。主库保存冻结的绑定/工具指纹、run、task、attempt、event、production、claims 和 evidence。P1 原始节点次序决定同时就绪节点的选择，每次可启动 1～2 个 worker。父进程通过固定模块启动子进程，转交校验后的普通文件副本。worker 没有业务数据库连接。Windows 先挂起启动、绑定仅属于本次 worker 的 Job Object，再放行；POSIX 使用新 session/process group。这是本地可信固定程序的故障隔离机制。

每个 attempt 的预算为 5～300 秒，最多 1～3 次。每次发起前持久递增 attempt_count。超时、进程异常退出、明确暂时 I/O 与中断可在剩余预算内再试。输入损坏、校验失败和取消均不会通过重复运行改写。取消先写主库，协作通知 run_figure，再有界回收整个进程树。独立分支可继续；永久失败使后继 blocked。

按 `workflow-start → running → succeeded/failed/cancelled` 观察运行。Ctrl+C 有序收尾为 interrupted，返回 1；强杀可能保留 running。workflow-status 返回最近持久状态，liveness=not_probed。新调度器持锁后处理未接受 attempt，计数继续累计。resume 先验输入、绑定、工具指纹和已成功输出（含集合成员），确认完整后才复用。不按历史 PID 杀进程，也不从孤立 result.json 提升成功。已接受的任务不会再接受第二组输出。

结果文件先成为完整内容快照；经 generation/attempt/cancel 核对后，在同一事务提交工件引用、证据、陈述、production、任务成功和事件。计算有可能发生多次，正式接受每节点至多一次。中断时可能留下完整但无引用的 blob 和诊断目录，本版不自动回收。代码或依赖改变应新建运行。并发竞争返回 WORKFLOW_BUSY。

CLI 成功输出单一 JSON 并退出 0。检查发现损坏、前台运行得到失败/取消/中断时输出结构化状态并退出 1。无效输入、未知对象、指纹变化或无法完成操作退出 2，stdout 为空。查询时用返回的 next_after_seq/next_before_seq 翻页。项目归属检查面向单机操作者，未提供多用户认证。

## 离线验收

```powershell
python -m unittest discover -s tests -p 'test_runtime_*.py' -v
python scripts/demo_research_workflow.py --out runs/another-new-runtime-demo
python scripts/validate_clean.py
```

故障注入和延迟 renderer 只存在于测试驱动。恢复测试启动真实调度器进程，在提交前后强制退出，以新的 CLI 进程恢复并比较 accepted_attempt_id、输出 ref 与持久计数。其他平台结果应以该平台自己的实跑记录为准。
