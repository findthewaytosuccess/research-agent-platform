"""Live workbench study using an external capability package and a scoped literature task."""

import argparse
import csv
import json
import statistics
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.web import WorkbenchServer
from reproproof.harness.catalog import Catalog
from reproproof.library import LiteratureLibrary
from reproproof.analyst.model import save


def main(out, source, select_skill=False):
    out.mkdir(parents=True, exist_ok=False)
    cat = Catalog(out)
    pkg = cat.install(ROOT / "examples/harness/annual-changes")
    key = cat.dataset(source, True)
    note = "年度变化研究方案：对相邻的两个完整年份取流量差的绝对值。对所有相邻年对算术平均，每个年对权重相同。年份有缺口时排除跨缺口的差。"
    path = out / "method.txt"
    path.write_text(note, encoding="utf8")
    paper = LiteratureLibrary(out / "library.sqlite").ingest(
        [
            dict(
                title="年度变化的研究方案",
                provider="user",
                authors=[],
                public=True,
                access_level="fulltext",
                text=note,
                local_text_path=str(path.resolve()),
            )
        ]
    )["paper_ids"][0]
    s = WorkbenchServer(ROOT, out, 0)
    chat = s.chat_store.create("年度变化审阅")["id"]
    try:
        opts = dict(
            chat_id=chat,
            provider="deepseek",
            mode="agent",
            sources=[],
            cases=[],
            network=False,
            dataset=key,
            paper_refs=["library:" + paper],
            request_id=uuid.uuid4().hex,
            question="请阅读所选的年度变化研究方案，从原文提取对年份缺口和权重的要求并给出引文，然后计算这份登记表的平均绝对年度变化，保存逐年对明细。",
        )
        if select_skill:
            from reproproof.conversation_binding import submit

            chosen = next(
                k
                for k, v in cat.entries().items()
                if v["kind"] == "skill" and k.startswith(pkg + "/")
            )
            r = submit(
                s.conversation,
                dict(
                    chat_id=chat,
                    request_id=opts["request_id"],
                    request=dict(
                        question=opts["question"],
                        mode="harness",
                        corpus_mode="provided",
                        model_profile="deepseek",
                        materials=opts["paper_refs"],
                        harness=dict(dataset=key, skills=[chosen]),
                    ),
                ),
            )
            r["job_id"] = r["id"]
        else:
            r = s.conversation.turn(opts)
        if not r.get("job_id"):
            raise ValueError("No study dispatched")
        for _ in range(480):
            jobs = s.conversation.mem.tasks(chat)
            if jobs[-1]["status"] not in ("queued", "running"):
                break
            time.sleep(0.5)
        t = jobs[-1]
        work = out / "deep-research" / t["sid"] / t["revision"]
        state = json.loads((work / "research_summary.json").read_bytes())
        records = state["harness"]["actions"]
        obs = [
            r
            for r in records
            if r.get("tool") == pkg + ".variation" and r["status"] == "observed"
        ]
        val = (
            json.loads(
                (
                    work / "experiment" / obs[-1]["folder"] / "observation.json"
                ).read_bytes()
            )
            if obs
            else {}
        )
        with source.open(encoding="utf-8-sig") as f:
            points = [(int(x["year"]), float(x["volume"])) for x in csv.DictReader(f)]
        expected = statistics.mean(
            abs(b[1] - a[1]) for a, b in zip(points, points[1:]) if b[0] - a[0] == 1
        )
        refs = [ref for r in records for ref in r.get("delegated_refs", [])]
        result = {
            "status": state["status"],
            "job": t,
            "report": str(work / "research_report.md"),
            "plugin_observed": bool(obs),
            "scientific_match": abs(
                val.get("mean_absolute_change", float("inf")) - expected
            )
            < 1e-10,
            "expected": expected,
            "pairs": val.get("pairs"),
            "delegated_refs": refs,
            "used_skills": list(state["harness"]["skills"]),
            "usage": state["usage"],
            "trace": s.conversation.mem.events(chat, t["id"], limit=100),
        }
        save(out / "demo-receipt.json", result)
        print(result["status"], result["scientific_match"], len(refs))
    finally:
        s.server_close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--select-skill", action="store_true")
    a = p.parse_args()
    main(a.out.resolve(), a.source.resolve(), a.select_skill)
