import math
from collections import defaultdict


def _finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _to_float(value, label):
    if value is None:
        raise ValueError("Missing value in column '%s'." % label)
    s = str(value).strip()
    if s == "":
        raise ValueError("Empty value in column '%s'." % label)
    try:
        f = float(s)
    except (TypeError, ValueError):
        raise ValueError("Non-numeric value %r in column '%s'." % (value, label))
    if not math.isfinite(f):
        raise ValueError("Non-finite value %r in column '%s'." % (value, label))
    return f


def _to_year(value, label):
    if value is None:
        raise ValueError("Missing value in column '%s'." % label)
    s = str(value).strip()
    if s == "":
        raise ValueError("Empty value in column '%s'." % label)
    try:
        f = float(s)
    except (TypeError, ValueError):
        raise ValueError("Non-numeric year %r in column '%s'." % (value, label))
    if not math.isfinite(f):
        raise ValueError("Non-finite year %r in column '%s'." % (value, label))
    if f != int(f):
        raise ValueError("Non-integer year %r in column '%s'." % (value, label))
    return int(f)


def _to_label(value, label):
    if value is None:
        raise ValueError("Missing value in column '%s'." % label)
    s = str(value).strip()
    if s == "":
        raise ValueError("Empty value in column '%s'." % label)
    return s


def _rank(values):
    # values: list of (key, value). Returns dict key -> rank with ties preserved (1-based, competition ranking).
    ordered = sorted(values, key=lambda kv: kv[1])
    ranks = {}
    prev_val = None
    prev_rank = 0
    for idx, (key, val) in enumerate(ordered, start=1):
        if prev_val is not None and val == prev_val:
            ranks[key] = prev_rank
        else:
            ranks[key] = idx
            prev_rank = idx
            prev_val = val
    return ranks


def _handler(arguments, rows):
    group_col = arguments.get("group_column")
    year_col = arguments.get("year_column")
    method_col = arguments.get("method_column")
    error_col = arguments.get("error_column")

    for name, col in (("group_column", group_col), ("year_column", year_col),
                      ("method_column", method_col), ("error_column", error_col)):
        if not isinstance(col, str) or not col.strip():
            raise ValueError("Argument '%s' must be a non-empty column name." % name)

    if not rows:
        raise ValueError("Input table has no data rows.")

    available = set(rows[0].keys())
    for col in (group_col, year_col, method_col, error_col):
        if col not in available:
            raise ValueError("Column '%s' not found in input table." % col)

    # Parse and validate
    parsed = []
    for i, row in enumerate(rows):
        g = _to_label(row.get(group_col), group_col)
        y = _to_year(row.get(year_col), year_col)
        m = _to_label(row.get(method_col), method_col)
        e = _to_float(row.get(error_col), error_col)
        if e < 0:
            raise ValueError("Negative absolute error %r at row %d in column '%s'." % (e, i + 1, error_col))
        parsed.append((g, y, m, e))

    # Check no repeated method per year per group
    seen = set()
    for g, y, m, e in parsed:
        key = (g, y, m)
        if key in seen:
            raise ValueError("Repeated method '%s' for year %d in group '%s'." % (m, y, g))
        seen.add(key)

    # Group structure
    group_years = defaultdict(set)
    group_methods = defaultdict(set)
    for g, y, m, e in parsed:
        group_years[g].add(y)
        group_methods[g].add(m)

    # Check same years and methods within each group
    for g in group_years:
        years = group_years[g]
        methods = group_methods[g]
        for y in years:
            present = set(m for (gg, yy, m, e) in parsed if gg == g and yy == y)
            if present != methods:
                missing = methods - present
                raise ValueError("Group '%s' year %d is missing methods: %s." % (g, y, ", ".join(sorted(missing))))

    # Aggregate per group/method
    agg = defaultdict(list)
    for g, y, m, e in parsed:
        agg[(g, m)].append(e)

    out_rows = []
    for (g, m), errs in sorted(agg.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        n = len(errs)
        mean_e = sum(errs) / n
        best_e = min(errs)
        if not _finite(mean_e) or not _finite(best_e):
            raise ValueError("Non-finite aggregate for group '%s' method '%s'." % (g, m))
        out_rows.append({
            "group": g,
            "method": m,
            "mean_error": mean_e,
            "best_error": best_e,
            "n": n,
        })

    # Rankings per group
    mean_rankings = []
    best_rankings = []
    by_group = defaultdict(list)
    for r in out_rows:
        by_group[r["group"]].append(r)

    for g in sorted(by_group.keys()):
        entries = by_group[g]
        mean_pairs = [(r["method"], r["mean_error"]) for r in entries]
        best_pairs = [(r["method"], r["best_error"]) for r in entries]
        mean_ranks = _rank(mean_pairs)
        best_ranks = _rank(best_pairs)
        mean_rankings.append({
            "group": g,
            "ranking": [
                {"method": m, "mean_error": v, "rank": mean_ranks[m]}
                for m, v in sorted(mean_pairs, key=lambda kv: (mean_ranks[kv[0]], kv[0]))
            ],
        })
        best_rankings.append({
            "group": g,
            "ranking": [
                {"method": m, "best_error": v, "rank": best_ranks[m]}
                for m, v in sorted(best_pairs, key=lambda kv: (best_ranks[kv[0]], kv[0]))
            ],
        })

    chart_rows = []
    for r in out_rows:
        chart_rows.append({
            "label": "%s | %s" % (r["group"], r["method"]),
            "mean_error": r["mean_error"],
        })

    return {
        "rows": out_rows,
        "chart": {"rows": chart_rows, "x": "label", "y": "mean_error"},
        "summary": {
            "n_groups": len(by_group),
            "n_methods": len(set(r["method"] for r in out_rows)),
            "n_observations": len(parsed),
        },
        "mean_rankings": mean_rankings,
        "best_rankings": best_rankings,
    }


def register(ctx):
    input_schema = {
        "type": "object",
        "properties": {
            "group_column": {"type": "string", "description": "Name of the column holding the period/group label."},
            "year_column": {"type": "string", "description": "Name of the column holding the annual observation year (integer)."},
            "method_column": {"type": "string", "description": "Name of the column holding the method name."},
            "error_column": {"type": "string", "description": "Name of the column holding the absolute error (non-negative numeric)."},
        },
        "required": ["group_column", "year_column", "method_column", "error_column"],
        "additionalProperties": False,
    }
    output_schema = {
        "type": "object",
        "properties": {
            "rows": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "group": {"type": "string"},
                        "method": {"type": "string"},
                        "mean_error": {"type": "number"},
                        "best_error": {"type": "number"},
                        "n": {"type": "integer"},
                    },
                    "required": ["group", "method", "mean_error", "best_error", "n"],
                },
            },
            "chart": {"type": "object"},
            "summary": {"type": "object"},
            "mean_rankings": {"type": "array"},
            "best_rankings": {"type": "array"},
        },
        "required": ["rows", "chart", "summary", "mean_rankings", "best_rankings"],
    }
    ctx.tool(
        "period_compare",
        "Compare methods over paired annual observations grouped by period. "
        "Input CSV must contain group, year, method and absolute error columns (names supplied as arguments). "
        "Validates that each group has the same years and methods and no repeated method per year per group. "
        "Outputs one row per group and method with mean_error, best_error (minimum error) and n, "
        "a chart of mean_error labeled by group and method, and compact group-wise rankings for mean and best error with ties preserved.",
        input_schema,
        output_schema,
        _handler,
        operation="table",
    )
