"""Render the delivered project metrics next to this source."""

import csv
from pathlib import Path
from matplotlib.figure import Figure

if __name__ == "__main__":
    folder = Path(__file__).resolve().parent
    with (folder / "plot-data.csv").open(encoding="utf8") as f:
        rows = list(csv.DictReader(f))
    fig = Figure(figsize=(5, 3), layout="constrained")
    ax = fig.subplots()
    ax.bar(
        [r["method"] for r in rows], [float(r["MAE"]) for r in rows], color="#247467"
    )
    ax.set_ylabel("MAE")
    for ext in ("png", "pdf", "svg"):
        fig.savefig(folder / ("replayed-comparison." + ext), dpi=130)
