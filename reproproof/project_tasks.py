"""Persistent, bounded research tasks. Each revision links to an immutable study record."""
from contextlib import closing
import csv
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3


def latest_project(out, project_id):
    if project_id is None:
        return {}
    if not isinstance(project_id, str) or not re.fullmatch(r"[\w-]{1,80}", project_id):
        raise ValueError("project_id 须为 1–80 个字母、数字、下划线或短横线。")
    out.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(out / "research-projects.sqlite", timeout=20)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS revisions(seq INTEGER PRIMARY KEY, project TEXT, run TEXT UNIQUE, record TEXT)")
        row = db.execute("SELECT record FROM revisions WHERE project=? ORDER BY seq DESC LIMIT 1", (project_id,)).fetchone()
    return json.loads(row[0]) if row else {}


def commit_project(out, project_id, record):
    if project_id:
        with closing(sqlite3.connect(out / "research-projects.sqlite", timeout=20)) as db, db:
            db.execute("INSERT INTO revisions(project,run,record) VALUES(?,?,?) ON CONFLICT(run) DO UPDATE SET record=excluded.record",
                       (project_id, record["run"], json.dumps(record, ensure_ascii=False)))


def continuity(question):
    return bool(re.search(r"沿用|继续|补充|补了|补上|上(?:轮|次|一轮)|前面|刚才|该文|这[些份张个篇]|第[一二三四五六七八1-8]篇|同一|这个失败|continue|previous|last turn|earlier|same baseline", question, re.I))


def can_compute(question):
    denial = r"(?:不要|无需|不需要|不能|不可|别|暂不|不)(?:再|去|进行|实际|直接|自动|立即|做)?(?:执行|运行|计算|验算|核算|核验|复算|实验)|只(?:读|看|需(?:要)?(?:方案|计划))|仅(?:计划|制定方案)|(?:do not|don't|no need to)\s+(?:run|execute|calculate|compute|verify)"
    return not re.search(denial, question, re.I)


def requests_compute(question):
    return can_compute(question) and bool(re.search(r"验算|核算|复算|测算|计算|运行实验|执行实验|核验|配对比较|calculate|compute|recalculate|verify.{0,18}(?:data|mean|result)", question, re.I))


def experiment_outcome(experiment, expected_count=1):
    claims = experiment.get("subclaims", [])
    stop = experiment.get("stop_reason", "")
    if any(term in stop for term in ("预算耗尽", "协议失败")) or experiment.get("execution_error"):
        return "partial"
    verified = [c for c in claims if c.get("verification_recomputed") and c.get("status") in ("supported", "mismatch")]
    if len(verified) < expected_count or len(verified) < len(claims):
        return "partial" if claims else "needs_evidence"
    return "completed"


def read_prior_documents(out, prior, question):
    if not prior:
        return []
    name = prior["run"]
    if not re.fullmatch(r"agent-[a-f0-9]{32}", name):
        raise ValueError("项目来源记录无效。")
    path = out / name / "documents.json"
    if not path.exists() and not prior.get("documents"):
        return []
    data = json.loads(path.read_text(encoding="utf8"))
    wanted = {r["id"]: r["sha256"] for r in prior["documents"]}
    docs = [d for d in data if d["id"] in wanted]
    for doc in docs:
        if hashlib.sha256(doc.get("text", "").encode()).hexdigest() != wanted[doc["id"]]:
            raise ValueError("项目文献快照已改变，请重新选择来源。")
    if len(docs) != len(wanted):
        raise ValueError("项目文献快照不完整，请重新选择来源。")
    ordinal = re.search(r"第([一二三四五六七八1-8])篇", question)
    if ordinal:
        n = ordinal[1]
        index = int(n) - 1 if n.isdigit() else "一二三四五六七八".index(n)
        if index >= len(docs):
            raise ValueError("所指论文序号超出上次研究的来源范围。")
        return [docs[index]]
    return docs


def documents_summary(documents):
    return [{"id": d["id"], "title": d["title"], "sha256": hashlib.sha256(d.get("text", "").encode()).hexdigest()}
            for d in documents]


def table_case(question, sources, dest):
    """Compile an explicit, all-rows, single-column numeric check; ask about every missing condition."""
    if not re.search(r"均值|平均值|\bmean\b", question, re.I):
        return None
    tables = [p for p in sources if p.suffix.lower() == ".csv"]
    missing = []
    if len(tables) != 1:
        missing.append("请选择一张待验算的 CSV。")
    expected = re.search(r"(?:目标值|期望值|expected|均值(?:是否)?(?:为|是)|平均值(?:是否)?(?:为|是))\s*[=:：]?\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", question, re.I)
    tolerance = re.search(r"(?:绝对容差|容差|tolerance)\s*(?:为|是|[=:：])?\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", question, re.I)
    if not expected or not tolerance:
        missing.append("请声明目标值和绝对容差，例如“目标值 2.2，绝对容差 0.001”。")
    if not re.search(r"全部行|所有行|全表|all rows", question, re.I):
        missing.append("请明确是否使用全表所有行；需过滤时请提供含 where 的候选协议。")
    if re.search(r"筛选|过滤|其中|仅统计|仅选|where\b|filter\b",question,re.I):
        missing.append("筛选条件需在候选协议 where 中明确，不能自动按全表计算。")
    column = None
    if len(tables) == 1:
        with tables[0].open(encoding="utf-8-sig", newline="") as handle:
            fields = next(csv.reader(handle), [])
        named = [f for f in fields if f and (f"`{f}`" in question or f"{f} 列" in question or f"{f}列" in question or f"column {f}" in question)]
        if len(named) == 1:
            column = named[0]
        else:
            missing.append("请明确指定一个数值列。可用列：" + "、".join(fields[:30]))
    if missing:
        return {"status":"needs_evidence","missing":missing,"case_path":None}
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(tables[0], dest/"table.csv")
    (dest/"source.md").write_text(question, encoding="utf8")
    case = {"id":"user-table-mean","title":f"核验 {column} 列的全表均值","adapter":"table_summary","mode":"execute",
            "source":"source.md","inputs":{"table":"table.csv"},"parameters":{"operation":"mean","column":column},
            "claim":{"expected":float(expected[1]),"absolute_tolerance":float(tolerance[1])}}
    path=dest/"case.json"
    path.write_text(json.dumps(case,ensure_ascii=False,allow_nan=False),encoding="utf8")
    return {"status":"ready","case_path":str(path),"missing":[]}


def capture_tables(dest, sources):
    assets=[]
    for source in sources:
        if source.suffix.lower() != ".csv":
            continue
        data=source.read_bytes()
        if len(data)>12*1024*1024:
            raise ValueError("CSV 超过 12 MiB。")
        digest=hashlib.sha256(data).hexdigest()
        relative=Path("project-inputs")/digest/source.name
        path=dest/relative
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data)
        assets.append({"path":relative.as_posix(),"sha256":digest})
    return assets


def prior_tables(out, prior):
    rows=prior.get("tables",[])
    if not rows:
        return []
    folder=(out/prior["run"]).resolve()
    result=[]
    for row in rows:
        path=(folder/row["path"]).resolve()
        if not path.is_relative_to(folder/"project-inputs") or hashlib.sha256(path.read_bytes()).hexdigest()!=row["sha256"]:
            raise ValueError("项目输入 CSV 快照不匹配，请重新选择。")
        result.append(path)
    return result


def artifact_hashes(folder, names):
    return {name:hashlib.sha256((folder/name).read_bytes()).hexdigest() for name in names if (folder/name).is_file()}


def load_artifact(out, prior, name):
    path=out/prior["run"]/name
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=prior.get("artifact_hashes",{}).get(name):
        raise ValueError("项目的已引用产物发生变化："+name)
    return json.loads(raw)


def replay_prior(out, prior, dest):
    from .engine import replay
    previous=load_artifact(out,prior,"result.json")
    checks=[]
    for c in previous.get("subclaims",[]):
        rid=c.get("run_id","")
        if not re.fullmatch("[a-f0-9]{32}",rid) or not c.get("verification_recomputed"):
            continue
        folder=(out/prior["run"]).resolve()
        source=(folder/c["bundle_path"]).resolve() if c.get("bundle_path") else folder/"experiment"/"checks"/rid
        if not source.is_relative_to(folder) or source.name!=rid:
            raise ValueError("项目实验证据无效。")
        target=dest/"prior-checks"/rid
        if not target.exists():
            shutil.copytree(source,target)
        verified=replay(target)
        if not verified.get("verification_recomputed"):
            raise ValueError("既有实验证据无法独立重放："+rid)
        checks.append({**c,**verified,"run_id":rid,"bundle_path":target.relative_to(dest).as_posix()})
    return {"subclaims":checks,"stop_reason":"已从上一轮冻结产物独立重放。","reused":True}


def metric_summary(metrics):
    """Compact human-facing results. The frozen verification file retains every row."""
    from fractions import Fraction
    if not all(k in metrics for k in ("mean","best","changed_units","min_win_rate","units_paired")):
        return json.dumps(metrics,ensure_ascii=False)
    lines=[]
    for key,label in (("mean","基线重复均值"),("best","基线重复最好值")):
        row=metrics[key]; rate=row["win_rate"]
        fraction=Fraction(rate) if rate is not None else None
        judgement=("达到" if fraction>=Fraction(str(metrics["min_win_rate"])) else "未达到") if fraction is not None else "无法检验"
        lines.append(f"{label}：{row['win']} 胜、{row['tie']} 平、{row['loss']} 负；严格胜率 {rate or '未定义'}，{judgement}阈值 {metrics['min_win_rate']}。")
    different=metrics["changed_units"]
    lines.append(f"切换口径后 {len(different)} 个单位改变胜平负"+("，包括 "+"、".join(str(u) for u in different[:12]) if different else "")+"。")
    outcomes={'win':'胜','tie':'平','loss':'负'}
    direction='越低越好' if metrics.get('direction')=='lower' else '越高越好'
    changed=set(different[:12])
    for unit in metrics.get('per_unit',[]):
        if unit.get('unit') not in changed:continue
        mean,best=unit.get('mean',{}),unit.get('best',{})
        if not all('reference' in row and row.get('outcome') in outcomes for row in (mean,best)):continue
        lines.append(f"{unit['unit']}：{metrics.get('candidate','候选方法')} 为 {unit['candidate']}，基线均值参考为 {mean['reference']}、最好值参考为 {best['reference']}；指标{direction}，因此均值口径为{outcomes[mean['outcome']]}，最好值口径为{outcomes[best['outcome']]}。")
    if metrics.get("excluded"):
        lines.append(f"有 {len(metrics['excluded'])} 个单位未满足配对条件，明细见 verification.json。")
    return "\n".join(lines)


def missing_facets(question, hits):
    """Identify explicitly requested information not present in retrieved text."""
    text="\n".join(h.get("text","") for h in hits)
    facets=(
        (r"数据(?:集|划分)|训练集|dataset|test split",r"数据(?:集|划分)|训练集|dataset|training set|test split","dataset"),
        (r"基线|对照组|baseline|control group",r"基线|对照组|baseline|control group","baseline"),
        (r"超参数|学习率|hyperparameters?|learning rate",r"超参数|学习率|hyperparameters?|learning rate","hyperparameters"),
        (r"置信区间|confidence interval",r"置信区间|confidence interval|95% CI","confidence intervals"),
    )
    return [term for asked,found,term in facets if re.search(asked,question,re.I) and not re.search(found,text,re.I)]


def cross_document_comparison(question, selected_count):
    """A requested comparison across sources has a stronger completion criterion than extraction."""
    if re.search(r"第[一二三四五六七八1-8]篇|只(?:读|看|分析|用)(?:这|第).{0,3}篇|single (?:paper|study)",question,re.I):
        return False
    comparison=r"比较|对比|异同|分歧|差异|compare|contrast|differences?"
    if not re.search(comparison,question,re.I):
        return False
    document=r"文献|论文|资料|笔记|文章|研究报告|studies|papers|sources|documents|notes"
    plural=r"(?:两|二|三|多|各|这几|不同|[2-8])(?:篇|份|项|个)?(?:方法|科研)?(?:文献|论文|资料|笔记|文章)|(?:papers|studies|sources|documents|notes)\b"
    for clause in re.split(r"[；;。\n]|然后|随后|再用|then\b",question,flags=re.I):
        if not re.search(comparison,clause,re.I):
            continue
        if re.search(plural,clause,re.I):
            return True
        if selected_count>=2 and (re.search(document,clause,re.I) or re.search(r"比较(?:两者|方法)|compare (?:their|the) methods",clause,re.I)):
            return True
    return False


def review_outcome(synthesis, hits, requires_comparison):
    if not (synthesis.get("claims") or synthesis.get("comparisons")):
        return "needs_evidence"
    status = "partial" if synthesis.get("mode") == "partial_model_synthesis" else "completed"
    comparisons = synthesis.get("comparisons", [])
    if requires_comparison or any(c.get("methods") for c in comparisons):
        cited_docs = {h["chunk_id"]:h["document_id"] for h in hits}
        excerpt_pair = False
        for comparison in comparisons:
            documents = {cited_docs.get(ev.get("chunk_id")) for ev in comparison.get("evidence", [])}
            if len(documents - {None}) >= 2:
                if comparison.get("grounding", {}).get("status") != "method_excerpts_only":
                    return status
                excerpt_pair = True
        return "partial" if excerpt_pair else "needs_evidence"
    return status
