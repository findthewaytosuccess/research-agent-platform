"""Readable standalone reproduction report, derived from verified artifacts."""
import html
import json
from pathlib import Path


def render_reproduction_report(dest, question, plan, execution, verification, status, gaps):
    dest=Path(dest).resolve()
    esc=lambda x:html.escape(str(x),quote=True)
    metrics=verification.get("metrics",{})
    methods=metrics.get("methods",metrics)
    rows=[]
    if isinstance(methods,dict):
        for method,value in methods.items():
            if isinstance(value,dict):
                name={"sgd":"SGD","adam":"Adam","amsgrad":"AMSGrad","amsgrad_without_max":"去最大值消融"}.get(method,method)
                cells="".join("<td>"+(f"{value[k]:.6f}" if type(value.get(k)) in (int,float) else "—")+"</td>" for k in ("endpoint","average_regret","cumulative_regret"))
                rows.append(f"<tr><th>{esc(name)}</th>{cells}</tr>")
    chart=""
    if execution:
        folder=Path(execution["run_dir"])
        if (folder/"curves.svg").is_file():
            source=(folder/"curves.svg").relative_to(dest).as_posix()
            chart=f'<figure><img src="{esc(source)}" alt="有限步数反例实验曲线"><figcaption>由本轮原始轨迹生成；不代表论文全部实证结果。</figcaption></figure>'
    source_rows="".join(f"<li>{esc(s.get('title'))} · {esc(s.get('access_level'))} · {esc(s.get('url') or s.get('arxiv_id') or '')}</li>" for s in plan.get("sources",[]))
    gap_rows="".join(f"<li>{esc(g)}</li>" for g in gaps) or "<li>受限子实验完成；全论文其他实验仍需单独计划与验证。</li>"
    continuation = '<p class="scope">初始请求仅制定方案；之后已收到“按冻结方案继续执行”的明确操作。本页记录后续执行结果。<a href="execution-authorization.json">查看执行转换记录</a></p>' if (dest/"execution-authorization.json").is_file() else ""
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>论文复现报告</title><style>
body{{margin:0;background:#f3f6f3;color:#24372f;font:15px/1.8 system-ui,"Microsoft YaHei",sans-serif}}main{{max-width:1040px;margin:32px auto;padding:45px 52px;background:white}}header{{letter-spacing:2px;font-size:12px;color:#6d8276}}h1{{font-size:32px}}h2{{font-size:20px;border-bottom:1px solid #dde6df;padding-bottom:8px;margin-top:32px}}.badge{{display:inline-block;padding:5px 12px;background:#e6f3eb;border-radius:6px}}.scope{{border-left:4px solid #568775;background:#f2f7f3;padding:14px 20px}}table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #dce5de;padding:12px;text-align:left;overflow-wrap:anywhere}}th{{background:#f4f7f3;min-width:130px}}img{{max-width:100%;height:auto}}figure{{margin:20px 0}}figcaption,footer{{font-size:12px;color:#6f8377}}pre{{white-space:pre-wrap;background:#f4f6f3;padding:16px;font:12px/1.7 Consolas,monospace}}a{{color:#246c57}}@media(max-width:700px){{main{{margin:0;padding:22px}}h1{{font-size:26px}}}}@media print{{main{{margin:0;padding:0}}body{{background:white}}h2{{break-after:avoid}}figure,table{{break-inside:avoid}}@page{{size:A4;margin:16mm}}}}
</style><main><header>REPROPROOF · EVIDENCE & REPRODUCTION</header><h1>论文实验复现报告</h1><p>{esc(question)}</p>{continuation}<p class="badge">{esc(status)}</p><div class="scope">{esc(plan.get('claim_boundary','尚待确定复现范围'))}</div><h2>方案与执行</h2><p>先冻结方案与来源，再按基线、目标方法、消融及核验流程执行。</p><p><a href="plan.html">查看完整排版方案</a> · <a href="reproduction-trace.json">阶段轨迹</a> · <a href="preflight.json">环境与冻结检查</a></p><h2>独立核验</h2><p>判定：<strong>{esc(verification.get('status','未执行'))}</strong>；独立重算：{esc(verification.get('verification_recomputed',False))}。</p><p>{esc(verification.get('reason',''))}</p><table><tr><th>方法</th><th>末点</th><th>平均遗憾</th><th>累计遗憾</th></tr>{''.join(rows)}</table>{chart}<details><summary>完整核验指标</summary><pre>{esc(json.dumps(metrics,ensure_ascii=False,indent=2))}</pre></details><h2>来源</h2><ul>{source_rows}</ul><h2>缺口与适用边界</h2><p>以下为规划时依据可见片段提出的待复核项，不等于原文不存在这些信息。已执行子实验采用冻结的审核配方，其余论文范围保持未完成。</p><ul>{gap_rows}</ul><p>有限步数数值核验不是无穷步定理的新证明，也不能外推到全部数据集。模型文字、退出码和文件哈希均不能单独证明科学正确性。</p><footer>方案与原始产物分别保存；报告指标来自独立核验结果。</footer></main></html>'''
