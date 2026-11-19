"""Conservative label and source-location checks for the fixed reading tasks."""

import argparse
import csv
import json
import re

from pathlib import Path


def read(path):
    return json.loads(path.read_bytes())


def mentions(text, number):
    text = re.sub(
        r"[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}|\[P\d+:L\d+\]", "", text, flags=re.I
    )
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    parts = re.findall(r"(?<![A-Za-z0-9_.])-?\d+(?:\.\d+)?(?:e[-+]?\d+)?(?!\d|\.\d)", text, re.I)
    return any(abs(float(v) - number) < 1e-9 for v in parts)


def evaluate(folder, papers):
    labels = read(folder / "judge-only.json")
    questions = read(folder / "questions.json")
    rows = []
    for q in questions:
        for arm in ("V1", "Harness"):
            rec = read(folder / arm / (q["id"] + ".json"))
            facts = labels[q["id"]]
            anchors = []
            values = []
            found = []
            full = []
            for fact in facts:
                ar = fact["arxiv"]
                value = fact["value"]
                loc = fact["locator"]
                text = (papers / (ar + ".txt")).read_text(encoding="utf8")
                line = next(
                    l for l in text.splitlines() if l.startswith("[" + loc + "]")
                )
                accepted = False
                for f in rec.get("evidence", []):
                    quote = f["quote"]
                    if (
                        f.get("arxiv") != ar
                        or not quote
                        or quote not in text
                        or not mentions(quote, value)
                    ):
                        continue
                    # Count only a quotation that actually overlaps the predeclared answer line at the numeric value.
                    start = text.index(quote)
                    line_start = text.index(line)
                    overlap = text[
                        max(start, line_start) : min(
                            start + len(quote), line_start + len(line)
                        )
                    ]
                    if mentions(overlap, value):
                        accepted = True
                        break
                values.append(mentions(rec.get("answer", ""), value))
                anchors.append(accepted)
                found.append(ar in rec.get("coverage", {}))
                full.append(rec.get("coverage", {}).get(ar) == "fulltext")
            u = rec.get("usage", {})
            rows.append(
                dict(
                    id=q["id"],
                    track=q["track"],
                    arm=arm,
                    status=rec["status"],
                    found=all(found),
                    full=all(full),
                    located=all(anchors),
                    values_present=all(values),
                    strict=rec["status"] == "completed"
                    and all(values)
                    and all(anchors),
                    model_calls=u.get("model_calls"),
                    tokens=u.get("charged_tokens"),
                    seconds=u.get("seconds"),
                    errors=" / ".join(rec.get("errors", [])),
                )
            )
    with (folder / "paired-evidence.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summaries = {}
    for track in ("T1", "T2"):
        for arm in ("V1", "Harness"):
            selected = [r for r in rows if r["arm"] == arm and r["track"] == track]
            summary = {
                k: sum(r[k] for r in selected)
                for k in ("found", "full", "located", "values_present", "strict")
            }
            summary.update(
                denominator=len(selected),
                completed=sum(r["status"] == "completed" for r in selected),
                tokens=sum(r["tokens"] or 0 for r in selected),
                calls=sum(r["model_calls"] or 0 for r in selected),
                elapsed_sum=round(sum(r["seconds"] or 0 for r in selected), 2),
                missing_telemetry=sum(r["tokens"] is None for r in selected),
            )
            summaries[track + "_" + arm] = summary
    (folder / "score-summary.json").write_text(
        json.dumps(summaries, indent=2), encoding="utf8"
    )
    return summaries


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--results", type=Path, required=True)
    p.add_argument("--papers", type=Path, required=True)
    a = p.parse_args()
    print(json.dumps(evaluate(a.results, a.papers), indent=2))
