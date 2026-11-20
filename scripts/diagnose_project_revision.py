"""Deliberately swap the aggregation in a delivered project; run real checks, revision and replay."""
import argparse,json,sys,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from reproproof.harness.catalog import Catalog
from reproproof.analyst.model import Meter,save
from reproproof.orchestration.tasks import delegate
from reproproof.orchestration.pi_rpc import compute
from reproproof.research_runtime.store import Registry
from reproproof.analyst.materials import resolve
from scripts.replay_research_project import check

def main(dev,dest):
    j=next(j for j in json.loads((dev/"freeze.json").read_bytes())["jobs"] if j["id"]=="D3")
    w=Path(j["workspace"]);cat=Catalog(w);cap=next(v for v in cat.entries().values() if v["kind"]=="project")
    meta=cat.datasets()[j["dataset"]];rows=cat.rows(meta);dest.mkdir(parents=True,exist_ok=False)
    sid=uuid.uuid4().hex;reg=Registry(dest/"deep-research"/sid/"registry","analyst-"+sid);reg.init()
    attempt=dest/"diagnostic";p=attempt/"handoff/v1";src=p/"source";src.mkdir(parents=True)
    code={"neighbor.js":"exports.nearest=(train,x)=>train.slice().sort((a,b)=>Math.abs(a[0]-x)-Math.abs(b[0]-x))[0][1];",
          "main.js":"const {nearest}=require('./neighbor');exports.predict=(train,x)=>{const v=x.map(q=>nearest(train,q));return {knn_1:v,knn_5:v};};"}
    for name,s in code.items():(src/name).write_text(s,encoding="utf8")
    probe={"train":[[i,i] for i in range(8)],"x":[6.8,2.3]}
    observed=compute(code,probe);save(p/"code.json",code);save(p/"pi-receipt.json",{"origin":"explicitly injected diagnostic, no Pi authorship for v1","events":[{"tool":"offline_compute","result":observed}]})
    meter=Meter("deepseek",dict(model_calls=40,total_tokens=175000,wall_time_seconds=420))
    result=delegate(cap,{"x_column":j["x"],"y_column":j["y"]},rows,meta,[resolve(j["paper"],w,"deepseek")],j["goal"],reg,attempt,meter,sid,True)
    v2=(attempt/"handoff/code-v2.json").exists()
    replay=check(attempt/"project.zip") if result["completion"]["goal_met"] else None
    save(dest/"diagnostic.json",dict(injected=True,first=observed,revision=v2,result=result,replay=replay))
    print(result["status"],v2,bool(replay))
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--dev",type=Path,required=True);p.add_argument("--out",type=Path,required=True);a=p.parse_args();main(a.dev.resolve(),a.out.resolve())
