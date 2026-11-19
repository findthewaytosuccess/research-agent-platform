"""Three model-driven studies. --materials names public library identities or local materials."""

import argparse
import json
from pathlib import Path
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.analyst.service import start_research, continue_research
from reproproof.analyst.model import save

QUESTIONS = {
    "A": "有限推理预算下，多查询扩展和问题相关重排能否改善科研文献检索？比较方法，提出可证伪假设。选取推断无需训练的检索假设：以 BM25 原查询、两条扩展的 RRF、同候选重排三组，在给定标注查询上真实试验，并据结果修订判断。",
    "B": "标签稀缺、算力有限时如何选择工业时序异常检测方法？解释不同评价协议下结果差异，提出两个可证伪方向并设计最小判别实验。",
    "C": "比较学习辅助组合优化方法时，如何区分搜索预算、平均值和最好值口径以及解的可行性验证？形成比较并设计公平消融。",
}
IDS = {
    "A": ["2212.10496", "2303.07678"],
    "B": ["2110.02642", "2201.07284"],
    "C": ["1803.08475", "2010.16011"],
}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model-profile", required=True, choices=["local", "deepseek"])
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--library-root", type=Path, required=True)
    p.add_argument("--materials", type=Path, required=True)
    p.add_argument("--dataset", type=Path, required=True)
    p.add_argument("--case", choices=["A", "B", "C", "all"], default="all")
    a = p.parse_args()
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    refs = json.loads(a.materials.read_bytes())

    def one(k):
        req = dict(
            question=QUESTIONS[k],
            model_profile=a.model_profile,
            materials=[refs[i] for i in IDS[k]],
            corpus_mode="provided",
            mode="research_and_pilot" if k == "A" else "research",
            constraints={"compute": "CPU and configured model; no training for the retrieval pilot"},
            budget=dict(
                total_tokens=200000,
                model_calls=80,
                papers_to_read=8,
                wall_time_seconds=1200,
                pilot_queries=20,
            ),
        )
        if k == "A":
            req["pilot_dataset"] = str(a.dataset.resolve())
        r = start_research(req, a.library_root, progress=lambda ev: print(k, ev["action"], flush=True))
        result = {
            "id": r["session_id"],
            "status": r["status"],
            "errors": r["errors"],
            "report": r["report"],
            "usage": r["usage"],
            "pilot": r["pilot"],
        }
        save(out / (k + ".json"), result)
        if k == "B":
            follow = continue_research(
                a.library_root,
                r["session_id"],
                "新增评价协议分析论文，条件变为单张3090，优先公平阈值控制实验。",
                [refs["2109.05257"]],
                scope={"domains": ["industrial anomaly detection"]},
            )
            save(
                out / "B-followup.json",
                dict(
                    status=follow["status"],
                    report=follow["report"],
                    changes=follow["changes"],
                    usage=follow["usage"],
                ),
            )
        return result

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(one, list(IDS) if a.case == "all" else [a.case]))
    print(
        json.dumps(
            [{"id": r["id"], "status": r["status"], "report": r["report"]} for r in results],
            ensure_ascii=False,
        )
    )
    return int(any(r["status"] != "completed" for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
