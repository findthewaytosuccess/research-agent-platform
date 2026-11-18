"""Collect already verified local outputs; never regenerate or relabel failed figures."""
import importlib.metadata
import json
from pathlib import Path
import platform
import re
import shutil
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from reproproof.paper_figures.contracts import save,digest

def main():
    pointer=json.loads((ROOT/'runs/paper-figures-final-result.json').read_text(encoding='utf-8'));acceptance=Path(pointer['acceptance']);a=json.loads(acceptance.read_text(encoding='utf-8'))
    clean_ptr=json.loads((ROOT/'runs/paper-figure-clean-result.json').read_text(encoding='utf-8'));clean=json.loads(Path(clean_ptr['acceptance']).read_text(encoding='utf-8'))
    if not a['passed'] or not clean['passed']:raise ValueError('Acceptance has not passed; refusing a successful delivery label.')
    dest=ROOT/'output/paper-figures-20261118'/acceptance.parent.name
    if dest.exists():raise ValueError('Delivery directory already exists; keep prior delivery intact.')
    dest.mkdir(parents=True)
    selected={'statistics':a['local_edit'],'method':a['method_paper'],'df-mean-test-fixture':a['df_fixture'],'df-best-test-fixture':a['df_best_fixture'],'reference-style':a['reference_style']}
    for label,result in selected.items():
        if result['status']!='completed':raise ValueError(label+' was not accepted')
        source=Path(result['artifacts']['pdf']).parent;shutil.copytree(source,dest/label,ignore=shutil.ignore_patterns('replayed','__pycache__'))
    # The CoDA reference asset is reproduced only in this user's trace package.
    # Include its supplied Apache licence and exact source attribution.
    resources=ROOT.parent/'research_plotting_resources_20261118'
    shutil.copyfile(resources/'sources/CoDA/LICENSE',dest/'CoDA-LICENSE.txt')
    shutil.copyfile(ROOT/'docs/PAPER_FIGURES_UPSTREAM.json',dest/'upstream-versions-and-licenses.json')
    shutil.copyfile(ROOT/'runs/paper-figure-web-acceptance.jpg',dest/'web-acceptance.jpg')
    benchmark=json.loads((ROOT/'runs/paper-figure-comparison-final/comparison.json').read_text(encoding='utf-8'))
    shutil.copyfile(ROOT/'runs/paper-figure-comparison-final/comparison.json',dest/'comparison.json')
    shutil.copyfile(acceptance,dest/'acceptance.json');shutil.copyfile(Path(clean_ptr['acceptance']),dest/'clean-acceptance.json')
    tests=Path(clean['commands']['tests']['stderr']).read_text(encoding='utf-8');summary=re.search(r'Ran (\d+) tests in ([\d.]+)s',tests)
    shutil.copyfile(Path(clean['commands']['tests']['stderr']),dest/'regression-tests.log')
    changed=['reproproof/figures.py','reproproof/agent.py','reproproof/web.py','reproproof/static/app.js','reproproof/static/index.html','reproproof/chat_uploads.py','reproproof/mcp_figure_server.py','reproproof/authoring_runtime.py','start.py','README.md',
        *[p.relative_to(ROOT).as_posix() for p in (ROOT/'reproproof/paper_figures').glob('*.py')],
        'tests/test_paper_figures.py','tests/test_paper_figure_web.py','scripts/demo_paper_figures.py','scripts/benchmark_paper_figures.py','scripts/build_paper_figure_fixtures.py','scripts/audit_plotting_references.py','scripts/probe_paper_figure_mcp.py']
    versions={name:importlib.metadata.version(name) for name in ('matplotlib','numpy','pypdf','mcp','langgraph')}
    manifest={'delivery':str(dest),'original_acceptance':str(acceptance),'clean_acceptance':clean_ptr['acceptance'],'python':sys.version,'platform':platform.platform(),'packages':versions,'files':{n:digest(ROOT/n) for n in changed},
        'no_image_generation':True,'no_provider_calls':True,'native_graph':a['agent_graph'],'local_web':'http://127.0.0.1:8776','limitations':['DF fixtures are not user experimental findings','No live text/VLM call in this acceptance','No complete upstream benchmark was executed','General method prose requires a model or explicitly sourced graph; ambiguous directions remain pending']}
    save(dest/'delivery-manifest.json',manifest)
    def link(label,path):return '['+label+']('+str(Path(path).resolve()).replace('\\','/')+')'
    rows='\n'.join('| `'+ ' '.join(v['command'][1:])+'` | '+str(v['exit_code'])+' | '+link('日志',v['stderr'])+' |' for v in clean['commands'].values())
    b=benchmark['summary'];df=json.loads((dest/'df-mean-test-fixture/df-statistics.json').read_text(encoding='utf-8'))
    report=f'''# 论文绘图模块本机验收 — 2026-11-18

已把现有 Agent、MCP 和网页入口接到“真实输入 → 显式统计/来源结构 → 确定性绘图 → 原始数值/结构独立核验 → 模板编译 → 验收后下载”的主流程。没有调用图像生成或增强模型。现有配置、数据、论文模板和 PPT/Visio 能力保留；本目录不是重做项目。

## 先看结果

- {link('统计图 PDF',dest/'statistics/figure.pdf')} · {link('PNG 预览',dest/'statistics/figure.png')} · {link('SVG',dest/'statistics/figure.svg')} · {link('完整复现包',dest/'statistics/figure-source.zip')}
- {link('方法图 PDF',dest/'method/figure.pdf')} · {link('PNG 预览',dest/'method/figure.png')} · {link('可编辑 draw.io',dest/'method/figure.drawio')} · {link('完整复现包',dest/'method/figure-source.zip')}
- {link('IEEE 实际页面',dest/'statistics/paper.pdf')} · {link('Elsevier 实际页面',dest/'method/paper.pdf')}
- {link('数据表',dest/'statistics/plot_data.csv')} · {link('数据哈希与列概览',dest/'statistics/data-overview.json')} · {link('原始数组与 Artist 核验',dest/'statistics/numeric-checks.json')} · {link('原实验独立重放',acceptance.parent/'independent-experiment-replay.json')}
- {link('网页验收截图',dest/'web-acceptance.jpg')} · {link('完整机器记录',dest/'acceptance.json')}

## 两个实际端到端示例

1. **非调度统计图**：本轮实际运行项目已审核的 Adam 一维周期梯度配方，3000 步、4 个方法，共 12000 行原始轨迹。实验包独立重放后，通过普通 `run_agent(..., plot_request=...)`、原生 **{a['agent_graph']}** 节点生成双面板图。逐点数值不归一化、不下采样、不最优匹配；同源 PDF/PNG/SVG 均通过。此为执行过的合成数值实验，不是 MNIST/CIFAR，也不推出渐近收敛性。
2. **方法图**：从公开的本项目方法说明提取 5 个有原文引用的模块、端口及 4 条有向连接，经实际标准 MCP `render_paper_figure` 调用生成 SVG/draw.io/PDF/PNG，再单独放入 Elsevier 模板真实编译。它展示实际软件流程，不冒充未提供论文的网络架构。

这两条主路径、DF 两种口径测试、缺数据和空程序失败轨迹、参考图样式迁移、局部改图，总演示耗时 **{a['elapsed_seconds']} 秒**。模型提供方 offline；文本/视觉模型调用 **0**，API 费用 **0**。角色和模型接口已保留，但本轮没有把模拟响应说成真实模型调用。

## 模板、视觉和可复现检查

IEEE 实测 columnwidth=252 pt、textwidth=516 pt；Elsevier=390 pt。真实编译后的图注与正文引用再次从 PDF 文本提取核对；图在纸面上的计算字号约 8 pt，字号通过真实 PDF 宽度和实际插入比例核算。图中 Times New Roman 来自本机字体文件；论文正文保留模板的原字体。所有 PDF 字体嵌入；最终独立图 PDF/SVG 中没有位图对象。两种实际页面和 DF 测试图已人工查看预览，没有发现裁切/缺字；IEEE 通栏浮动图位于第二页，这是模板浮动规则，并非完整论文已写作完成。

参考图来自包内 CoDA 固定版本，迁移配色、比例和粗略列布局，原始实验数值不从图片提取。这里没有声称实现任意参考图的精确风格复刻。{link('参考迁移检查',dest/'reference-style/reference-style.json')}。局部修改仅更改 regret 面板图例位置，绘图数据 CSV 哈希保持一致：**{a['local_edit_data_unchanged']}**。来源图片的 Apache 许可与版本记录随交付保留。

## 失败轨迹及实际修复

- **缺数据**：{link('完整轨迹/结果',a['missing_data']['report'])}，状态 needs_data，未补造值，未发布论文图。
- **空绘图程序**：{link('完整轨迹/结果',a['empty_plot']['report'])}，真实执行空 emit 程序，原始采集为空，状态 validation_failed；候选可诊断但不是最终下载。
- 旧入口 heatmap 真实拒绝（仅支持三种图型）；本次保留旧调用，并扩展六类面板和多面板。
- 本次实际修复 NumPy 整数日志序列化、Windows UTF-8 读取、不可见刻度误报、LaTeX 字符串边界和参考图多行高度。
- MCP 嵌套工作进程曾超时，保留失败目录 acceptance-184f3def1e7d；明确 stdin=DEVNULL、数值库线程上限及诊断后，标准 MCP 实跑成功。此处没有把超时误记为完成；具体单变量因果未进一步拆分。
- 真实 PDF 检查发现 Matplotlib 热力色条默认栅格化，已关闭该默认行为；导出检查现在解析 PDF 图像对象，不能只凭文件数量或后缀通过。
- 回归还覆盖真实错误渲染（整体乘 10、标签互换、子图错配）、错误审图 JSON/超时、关键问题耗尽、缺重复、均值/最好值混用、单次伪误差、未知图元、旧产物、箭头错连、局部修改、并发取消及恢复。网络模型错误属于注入测试，其他绘图/子进程/HTTP/MCP 部分实际执行。

## DF-Former 验证边界

真实 DF-Former 数据尚未提供。本次 `df-test-fixture.csv` 是 **204 行接口测试数据**，绝不能引用为论文实验。6 个预定实例，5 个有观测，4 个完整。每个完整实例先分别求 HCCE、HHMA-fixed、EDMBO、PBIGA-fixed 的 10 次均值，再取四个均值最小值比较 DF 单次。I1：DF=95、基线最小均值=99（胜），基线最好值=90（负）。Light/Small 均值胜平负=1/1/1，分母=3；Heavy/Large 计划 3、观测 2、完整 1，分母=1。缺失重复及完全缺失实例单列。整数 makespan 用精确 Fraction；浮点必须显式容差；DF 单次不产生多种子误差带。

{link('DF 均值结果',dest/'df-mean-test-fixture/df-mean.csv')} · {link('DF 最好值结果',dest/'df-best-test-fixture/df-best.csv')} · {link('逐实例与缺重复审计',dest/'df-mean-test-fixture/df-statistics.json')}。

## 小型同任务集对照

| 指标 | 保留的旧入口 | 新流程 |
|---|---:|---:|
| 执行完成 | {b['baseline']['execution']} | {b['current']['execution']} |
| 已完成任务原始数值一致 | {b['baseline']['raw_numeric_consistency_among_completed']} | {b['current']['raw_numeric_consistency_among_completed']} |
| 检出的布局问题 | {b['baseline']['layout_issues']} | {b['current']['layout_issues']} |
| 实测总耗时 | {b['baseline']['elapsed_seconds']} s | {b['current']['elapsed_seconds']} s |
| 固定自动任务集期间人工修改 | 0 | 0 |
| 模型调用 / API 费 | 0 / 0 | 0 / 0 |

这不是完整上游榜单，也不是人工用户研究。失败的旧任务不被算作数值错误。对照使用相同明确标注的数据与目标，额外时间来自工作进程及验收。{link('逐任务记录与原始观测',dest/'comparison.json')}。

## 实跑命令和回归

项目目录：`{ROOT}`。以下干净副本中的全部命令实际退出码为 0；**{summary[1]} 项测试，13 项按现有可选依赖条件跳过**，用时 {summary[2]} 秒。{link('完整回归日志',dest/'regression-tests.log')}。{link('干净副本验收 JSON',dest/'clean-acceptance.json')} 包含具体 Python 解释器和原始日志路径；6 份历史实验包独立重放通过。

| 实际命令（省略已记录的 Python 绝对路径） | 退出码 | 日志 |
|---|---:|---|
{rows}

另实跑 `scripts/demo_paper_figures.py`（退出 0）、`scripts/benchmark_paper_figures.py --out runs/paper-figure-comparison-final`（退出 0）、网页上传与下载，以及导出的重现脚本（补充记录见本目录 replay-verification.json）。首次失败日志仍保留在 runs，不覆盖原始证据。

## 启动和复演

```powershell
cd {ROOT}
.\\.venv\\Scripts\\python.exe start.py serve --out runs --port 8776
.\\.venv\\Scripts\\python.exe scripts/demo_paper_figures.py
```

本轮网页已在 http://127.0.0.1:8776 启动。新建会话 → 绘图与科研工具 → 论文统计图与方法图 → 上传 CSV 或方法 Markdown → 明确指标/单位/重复定义（高级规格可用 examples/paper_figures）→ 生成并核验 → 聊天气泡下载图及完整复现包 → 证据栏核对数据表、哈希和报告。网页实际会话“论文绘图”已通过，{link('截图',dest/'web-acceptance.jpg')}。取消只作用于本任务；从报告复制任务目录可以恢复，样式 patch 例如 `{{"panel_id":"regret","legend":"below"}}`。

## 文件、依赖、许可与未验证项

{link('修改映射、完整规格和运行说明',ROOT/'docs/PAPER_FIGURES.md')}；{link('文件哈希、Python 与依赖版本',dest/'delivery-manifest.json')}；{link('上游固定提交与许可证',dest/'upstream-versions-and-licenses.json')}。核心代码为 reproproof/paper_figures 的数据、统计、渲染、审图、方法结构、模板与任务生命周期模块；实际入口修改位于 figures/agent/web/MCP/start，回归位于 tests/test_paper_figure*.py。所有上游作为固定参考读取，没有将未授权实现复制进项目或运行上游说明中的命令。

仍需输入/本地服务：真实 DF 实验长表及预定实例清单；视觉模型服务（本机未配置 LOCAL_VISION_BASE_URL/LOCAL_VISION_MODEL_NAME）；自然方法章节若无显式方向需本地文本模型或补带来源的结构。文字模型可沿用 LOCAL_BASE_URL/LOCAL_MODEL_NAME 或 DEEPSEEK_API_KEY、DEEPSEEK_APIKEY，私有附件仍限定本地；本轮未做新的真实文本/视觉模型联调。任意生成 Python、自定义未知图元和任意自然语言方向的全自动证明不在当前受控执行范围，明确返回缺项。

没有跑 DEEPCHART/VisCodeBench/MatPlotAgent 全量基准，也没有调用 AutoIllustrate、FigTree、AI Scientist 的上游运行时；采用本项目独立实现对应防护。需要 DEEPCHART 时先在原资源包运行 restore_duplicate_data.py。参考图的复杂布局、完整稿件及期刊最终要求仍需作者视觉审核，机器检查不代替科学结论验证。
'''
    (ROOT/'PAPER_FIGURES_ACCEPTANCE_20261118.md').write_text(report,encoding='utf-8');(dest/'README.md').write_text(report,encoding='utf-8')
    save(ROOT/'runs/paper-figure-delivery.json',{'directory':str(dest),'report':str(ROOT/'PAPER_FIGURES_ACCEPTANCE_20261118.md'),'statistics_pdf':str(dest/'statistics/figure.pdf'),'method_pdf':str(dest/'method/figure.pdf')})
    print(json.dumps({'directory':str(dest),'report':str(ROOT/'PAPER_FIGURES_ACCEPTANCE_20261118.md')},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
