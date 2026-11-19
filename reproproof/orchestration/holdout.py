"""Trusted score-side labels. Only an immutable input reference, never labels, crosses into Pi."""

import json


def split_inputs(rows, args, meta, root):
    column = args["y_column"]
    cut = int(0.8 * len(rows))
    if not 8 <= len(rows) <= 5000:
        raise ValueError("Require 8–5000 ordered rows")
    data = {
        "train": [[float(r[args["x_column"]]), float(r[column])] for r in rows[:cut]],
        "x": [float(r[args["x_column"]]) for r in rows[cut:]],
    }
    sealed = root / "private-scoring" / (meta["sha256"] + ".json")
    if sealed.exists():
        values = json.loads(sealed.read_bytes())
        if (
            values.get("column") != column
            or len(values["labels"]) != len(data["x"])
            or any(r[column].strip() for r in rows[cut:])
        ):
            raise ValueError("Scoring-side data does not match released feature rows")
        labels = values["labels"]
    else:
        labels = [float(r[column]) for r in rows[cut:]]
    return data, labels
